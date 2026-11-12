#!/usr/bin/env python3
"""A small tool-using agent that journals every step to an event log.

Task: follow a chain of 8 "vaults". Each `open_vault(key)` call returns that
vault's coin count and the key of the next vault, so the lookups cannot be
skipped or run in parallel. Then `submit_total(total)`, then a one-line answer.
Designed path: 10 model calls, 9 tool calls.

A "step" is one model call plus the tool call it asked for. After every model
response, every tool result and every completed step, one JSON line is appended
to the log and fsync-ed.

  fresh run     : agent.py --log run.jsonl [--model claude-opus-5-5] [--cache on]
  stop at step N: agent.py --log run.jsonl --stop-after-step 6   (hard exit, code 75)
  resume        : agent.py --log run.jsonl --resume              (replay log, continue)

--cache on adds a top-level cache_control field to every request (automatic
prompt caching, 5-minute lifetime). --run-id appends "Run id: <id>." to the
system prompt, which gives a run its own cache entries: prompt caching matches
on the exact prompt prefix, so two runs with the same id can share entries and
two runs with different ids cannot. The model, cache setting and system prompt
are written to the log, and a resumed run takes them from there.

The API key is read from ANTHROPIC_API_KEY and is never written anywhere.
"""
import argparse
import hashlib
import json
import os
import sys
import time

import requests

T_IMPORTED = time.time()

DEFAULT_MODEL = "claude-opus-4-6"
# claude-opus-4-6 is run at temperature 0. claude-opus-5-5 rejects the parameter
# ("`temperature` is deprecated for this model"), so it is left out there.
TEMPERATURE = {"claude-opus-4-6": 0}
API = "https://api.anthropic.com/v1/messages"
MAX_TOKENS = 400
MAX_STEPS = 16                    # safety stop; the designed path is 10
CHAIN_LENGTH = 8
START_KEY = "0-5eed"
PBKDF2_ITERATIONS = 1_000_000     # makes each vault lookup real, measurable work
SALT = b"durable-execution-demo"

SYSTEM = ("You are an auditor working through a chain of storage vaults. Use the tools. "
          "Make exactly one tool call per turn and never guess a key.")
USER = (f"Audit the vault chain that starts at key {START_KEY}. Call open_vault with that key. "
        "Each result gives the coins in that vault and next_key, the key of the next vault. "
        "Keep opening vaults until next_key is null. Then call submit_total once with the sum of "
        "all coins. After it is accepted, reply with one short sentence stating the total.")
TOOLS = [
    {"name": "open_vault",
     "description": "Open one vault. Returns its coin count and the key of the next vault (null at the end of the chain).",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
    {"name": "submit_total",
     "description": "Submit the total number of coins across the whole chain. Call once, at the end.",
     "input_schema": {"type": "object", "properties": {"total": {"type": "integer"}}, "required": ["total"]}},
]


def open_vault(key):
    try:
        idx = int(key.split("-", 1)[0])
    except Exception:
        return {"error": "unknown key"}
    if not 0 <= idx < CHAIN_LENGTH:
        return {"error": "unknown key"}
    d = hashlib.pbkdf2_hmac("sha256", key.encode(), SALT, PBKDF2_ITERATIONS)
    coins = 100 + int.from_bytes(d[:2], "big") % 900
    nxt = f"{idx + 1}-{d[2:4].hex()}" if idx + 1 < CHAIN_LENGTH else None
    return {"coins": coins, "next_key": nxt}


def expected_total():
    key, total = START_KEY, 0
    while key:
        r = open_vault(key)
        total, key = total + r["coins"], r["next_key"]
    return total


def run_tool(name, args):
    if name == "open_vault":
        return open_vault(str(args.get("key", "")))
    if name == "submit_total":
        return {"accepted": True, "received": args.get("total")}
    return {"error": f"unknown tool {name}"}


def state_hash(messages):
    return hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Log:
    def __init__(self, path):
        self.f = open(path, "a", encoding="utf-8")
        self.n = 0

    def write(self, event):
        event = dict(event, t=time.time(), pid=os.getpid())
        self.f.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())
        self.n += 1


def call_model(messages, key, cfg):
    body = {"model": cfg["model"], "max_tokens": MAX_TOKENS, "system": cfg["system"], "tools": TOOLS,
            "tool_choice": {"type": "auto", "disable_parallel_tool_use": True}, "messages": messages}
    if cfg.get("temperature") is not None:
        body["temperature"] = cfg["temperature"]
    if cfg.get("cache") == "on":
        body["cache_control"] = {"type": "ephemeral"}
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    t0, attempts = time.time(), 0
    while True:
        attempts += 1
        r = requests.post(API, headers=headers, json=body, timeout=120)
        if r.status_code == 200:
            return r.json(), t0, time.time(), attempts, r.headers.get("request-id")
        if r.status_code in (429, 500, 502, 503, 504, 529) and attempts < 5:
            time.sleep(2 * attempts)
            continue
        raise RuntimeError(f"API error {r.status_code}: {r.text[:300]}")


def replay(path):
    """Rebuild the conversation from the log.
    Returns (messages, last complete step, pending tool calls, n events, last hash, run config)."""
    messages, step, n, last_hash, cfg = None, 0, 0, None, None
    answered = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            n += 1
            if e["type"] == "run_started":
                messages = e["messages"]
                cfg = {"model": e["model"], "temperature": e.get("temperature"), "cache": e.get("cache", "off"),
                       "system": e["system"], "run_id": e.get("run_id")}
            elif e["type"] == "model_call_completed":
                messages.append({"role": "assistant", "content": e["content"]})
            elif e["type"] == "tool_call_completed":
                block = {"type": "tool_result", "tool_use_id": e["tool_use_id"], "content": json.dumps(e["result"])}
                if messages[-1]["role"] == "user" and isinstance(messages[-1]["content"], list):
                    messages[-1]["content"].append(block)
                else:
                    messages.append({"role": "user", "content": [block]})
                answered.add(e["tool_use_id"])
            elif e["type"] == "step_completed":
                step, last_hash = e["step"], e["state_sha256"]
    pending = []
    for m in messages:
        if m["role"] == "assistant":
            pending += [b for b in m["content"] if b.get("type") == "tool_use" and b["id"] not in answered]
    return messages, step, pending, n, last_hash, cfg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--stop-after-step", type=int, default=0)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--cache", choices=["off", "on"], default="off")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--t0", type=float, default=T_IMPORTED, help="epoch seconds when the parent spawned this process")
    a = ap.parse_args()
    key = os.environ["ANTHROPIC_API_KEY"]

    if a.resume:
        r0 = time.time()
        messages, step, pending, n_events, last_hash, cfg = replay(a.log)
        ok = (state_hash(messages) == last_hash) and not pending
        r1 = time.time()
        replayed_bytes = os.path.getsize(a.log)
        log = Log(a.log)
        log.write({"type": "process_started", "mode": "resume", "t_spawn": a.t0, "t_ready": T_IMPORTED})
        log.write({"type": "resumed", "t_start": r0, "t_end": r1, "replay_s": r1 - r0, "events_replayed": n_events,
                   "bytes_replayed": replayed_bytes, "resumed_after_step": step, "state_hash_matches": ok})
        if not ok:
            sys.exit("replayed state does not match the last logged step")
    else:
        if os.path.exists(a.log):
            sys.exit("log exists; use --resume")
        log = Log(a.log)
        log.write({"type": "process_started", "mode": "fresh", "t_spawn": a.t0, "t_ready": T_IMPORTED})
        messages, step = [{"role": "user", "content": USER}], 0
        cfg = {"model": a.model, "temperature": TEMPERATURE.get(a.model), "cache": a.cache, "run_id": a.run_id,
               "system": SYSTEM + (f" Run id: {a.run_id}." if a.run_id else "")}
        log.write({"type": "run_started", "model": cfg["model"], "system": cfg["system"], "tools": TOOLS,
                   "max_tokens": MAX_TOKENS, "temperature": cfg["temperature"], "cache": cfg["cache"],
                   "run_id": cfg["run_id"], "messages": messages})

    while step < MAX_STEPS:
        step += 1
        resp, t0, t1, attempts, req_id = call_model(messages, key, cfg)
        content = resp["content"]
        messages.append({"role": "assistant", "content": content})
        log.write({"type": "model_call_completed", "step": step, "t_start": t0, "t_end": t1, "attempts": attempts,
                   "request_id": req_id, "message_id": resp.get("id"), "model": resp.get("model"),
                   "stop_reason": resp.get("stop_reason"), "usage": resp.get("usage"), "content": content})
        calls = [b for b in content if b.get("type") == "tool_use"]
        if calls:
            results = []
            for b in calls:
                t0 = time.time()
                result = run_tool(b["name"], b.get("input") or {})
                t1 = time.time()
                log.write({"type": "tool_call_completed", "step": step, "t_start": t0, "t_end": t1,
                           "tool_use_id": b["id"], "name": b["name"], "input": b.get("input"), "result": result})
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": json.dumps(result)})
            messages.append({"role": "user", "content": results})
        log.write({"type": "step_completed", "step": step, "state_sha256": state_hash(messages)})
        if not calls:
            text = " ".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
            log.write({"type": "run_completed", "steps": step, "final_text": text})
            return
        if a.stop_after_step and step == a.stop_after_step:
            os._exit(75)          # die here: no clean-up, nothing else is written
    sys.exit("step limit reached without finishing")


if __name__ == "__main__":
    main()
