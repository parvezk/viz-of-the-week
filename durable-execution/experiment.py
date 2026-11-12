#!/usr/bin/env python3
"""Live resume-vs-restart experiment against the Claude API.

For each trial of a configuration (model, prompt caching off or on) there are
two pairs, and each pair has its own freshly killed run and its own run id:
  resume pair  : run A starts fresh and dies after step 6; a new process
                 replays A's event log and finishes the task;
  restart pair : run B starts fresh and dies after step 6; a new process with
                 the same run id and no log does the whole task again.
Separate killed runs and run ids keep the two recoveries from reading each
other's prompt-cache entries. The restart shares its run id with the run it
replaces, as a resubmitted job would, so with caching on it can read what that
run cached. The two pairs alternate order from trial to trial. When several
cache settings are given they are interleaved (off 1, on 1, off 2, ...).

The claude-opus-4-6 rows were collected with an earlier protocol: one killed
run per trial, recovered both ways, no run id. Without caching that is equivalent.

Everything is read back from the event logs the agent wrote, so every time and
token count is observed. Cost is computed: observed tokens x list price.

Usage:
  ANTHROPIC_API_KEY=... python experiment.py run <output dir> <model> <off|on|off,on> [trials]
  python experiment.py analyse <output dir>      # rebuild the CSVs from all logs, no API calls

Layout: experiment_logs/<config>/trialN_*.jsonl plus
processes.json (exit code and wall time of each process, timed by this script).
Outputs: experiment.csv (one row per process), experiment_steps.csv (one row per step).
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import uuid

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent  # noqa: E402  (constants and expected_total only)

STOP_AFTER = 6
DESIGNED_CALLS = {"original_stopped": STOP_AFTER, "restart_from_scratch": 10, "resume_from_log": 10 - STOP_AFTER}

# List prices, US dollars per million tokens: input, output, 5-minute cache write, cache read.
# Source: https://platform.claude.com/docs/en/about-claude/pricing (read 2026-11-12).
PRICE_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES = {
    "claude-opus-4-6": dict(input=5.00, output=25.00, cache_write=6.25, cache_read=0.50),
    "claude-opus-5-5": dict(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
}


def config_name(model, cache):
    return f"{model.replace('claude-', '')}_cache-{cache}"


def tokens(u):
    """(uncached input, cache write, cache read, output) from an API usage block."""
    return (u["input_tokens"], u.get("cache_creation_input_tokens") or 0,
            u.get("cache_read_input_tokens") or 0, u["output_tokens"])


def cost(u, model):
    p = PRICES[model]
    if (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens"):
        raise RuntimeError("1-hour cache write seen; the price table does not cover it")
    unc, cw, cr, out = tokens(u)
    return (unc * p["input"] + cw * p["cache_write"] + cr * p["cache_read"] + out * p["output"]) / 1e6


def spawn(log, *extra):
    t0, p0 = time.time(), time.perf_counter()
    r = subprocess.run([sys.executable, os.path.join(HERE, "agent.py"), "--log", log, "--t0", repr(t0), *extra],
                       capture_output=True, text=True)
    return r.returncode, time.perf_counter() - p0, r.stderr.strip()[-300:]


# ---------------------------------------------------------------- run

def run(out_dir, model, caches, trials):
    logs = os.path.join(out_dir, "experiment_logs")
    dirs, procs = {}, {}
    for c in caches:
        d = os.path.join(logs, config_name(model, c))
        if os.path.exists(d):
            shutil.rmtree(d)
        os.makedirs(d)
        dirs[c], procs[c] = d, []
    for trial in range(1, trials + 1):
        for c in caches:
            d = dirs[c]
            pairs = ["resume_from_log", "restart_from_scratch"]
            if trial % 2 == 0:
                pairs.reverse()
            for order, kind in enumerate(pairs, 1):
                short = "resume" if kind == "resume_from_log" else "restart"
                run_id = uuid.uuid4().hex[:8]
                orig = os.path.join(d, f"trial{trial}_original_for_{short}.jsonl")
                code, wall, err = spawn(orig, "--model", model, "--cache", c, "--run-id", run_id,
                                        "--stop-after-step", str(STOP_AFTER))
                if code != 75:
                    raise RuntimeError(f"{c} trial {trial}: original run exited {code}: {err}")
                procs[c].append(dict(trial=trial, run="original_stopped", original_for=kind, order_in_trial=order,
                                     run_id=run_id, exit_code=code, wall_s=round(wall, 3), log=os.path.basename(orig)))
                log = os.path.join(d, f"trial{trial}_{short}.jsonl")
                if kind == "resume_from_log":
                    shutil.copy(orig, log)
                    extra = ("--resume",)
                else:
                    extra = ("--model", model, "--cache", c, "--run-id", run_id)
                code, wall, err = spawn(log, *extra)
                if code != 0:
                    raise RuntimeError(f"{c} trial {trial}: {kind} exited {code}: {err}")
                procs[c].append(dict(trial=trial, run=kind, original_for=None, order_in_trial=order, run_id=run_id,
                                     exit_code=code, wall_s=round(wall, 3), log=os.path.basename(log),
                                     original_log=os.path.basename(orig)))
                print(f"{model} cache-{c} trial {trial} {kind:22s} wall {wall:6.2f}s", flush=True)
            with open(os.path.join(d, "processes.json"), "w") as f:
                json.dump(procs[c], f, indent=1)


# ---------------------------------------------------------------- analyse

def analyse_process(cfg_dir, p, expected, out_dir):
    log = os.path.join(cfg_dir, p["log"])
    events = [json.loads(line) for line in open(log, encoding="utf-8")]
    pid = events[-1]["pid"]                       # a resumed log holds two processes; the last is the recovery
    mine = [e for e in events if e["pid"] == pid]
    started = next(e for e in events if e["type"] == "run_started")
    model, caching = started["model"], started.get("cache", "off")
    start = next(e for e in mine if e["type"] == "process_started")
    t0 = start["t_spawn"]
    kind, trial = p["run"], p["trial"]
    rows = [dict(type="other", name="process start-up", step=None, start_s=0.0, end_s=start["t_ready"] - t0)]
    resumed = next((e for e in mine if e["type"] == "resumed"), None)
    if resumed:
        rows.append(dict(type="replay", name="log replay", step=None,
                         start_s=resumed["t_start"] - t0, end_s=resumed["t_end"] - t0))
    step_done = {}
    for e in mine:
        if e["type"] == "model_call_completed":
            unc, cw, cr, out = tokens(e["usage"])
            asked = [b["name"] for b in e["content"] if b.get("type") == "tool_use"]
            text = " ".join(b.get("text", "") for b in e["content"] if b.get("type") == "text").strip()
            rows.append(dict(type="model_call", name=None, step=e["step"], start_s=e["t_start"] - t0, end_s=e["t_end"] - t0,
                             input_tokens=unc + cw + cr, uncached_input_tokens=unc, cache_write_tokens=cw,
                             cache_read_tokens=cr, output_tokens=out, cost_usd=cost(e["usage"], model),
                             status="ok", attempts=e["attempts"], tools_requested="|".join(asked),
                             stop_reason=e["stop_reason"], detail=" ".join(text.split())[:160]))
        elif e["type"] == "tool_call_completed":
            rows.append(dict(type="tool_call", name=e["name"], step=e["step"], start_s=e["t_start"] - t0, end_s=e["t_end"] - t0,
                             status="error" if "error" in e["result"] else "ok",
                             detail=json.dumps(e["input"]) + " -> " + json.dumps(e["result"])))
        elif e["type"] == "step_completed":
            step_done[e["step"]] = e["t"] - t0
    for r in rows:
        r.update(model=model, caching=caching, trial=trial, run=kind,
                 original_for=p.get("original_for") or ("both" if kind == "original_stopped" else None))
    m = [r for r in rows if r["type"] == "model_call"]
    tl = [r for r in rows if r["type"] == "tool_call"]
    redo = [r for r in m if kind == "restart_from_scratch" and r["step"] <= STOP_AFTER]
    new = [r for r in m if r["step"] > STOP_AFTER]
    done = next((e for e in mine if e["type"] == "run_completed"), None)
    submitted = [e["input"].get("total") for e in events if e["type"] == "tool_call_completed" and e["name"] == "submit_total"]
    back = resumed["t_end"] - t0 if resumed else step_done.get(STOP_AFTER)
    tot = lambda rs, k: sum(r[k] for r in rs)  # noqa: E731
    summary = dict(
        model=model, caching=caching, trial=trial, run=kind,
        original_for=p.get("original_for") or ("both" if kind == "original_stopped" else None),
        run_id=p.get("run_id"), order_in_trial=p["order_in_trial"],
        exit_code=p["exit_code"], wall_s=p["wall_s"],
        startup_s=round(start["t_ready"] - t0, 3),
        replay_s=round(resumed["replay_s"], 6) if resumed else None,
        time_to_stop_point_s=round(back, 3) if back is not None else None,
        time_to_done_s=round(done["t"] - t0, 3) if done else None,
        model_calls=len(m), tool_calls=len(tl), api_retries=sum(r["attempts"] - 1 for r in m),
        input_tokens=tot(m, "input_tokens"), uncached_input_tokens=tot(m, "uncached_input_tokens"),
        cache_write_tokens=tot(m, "cache_write_tokens"), cache_read_tokens=tot(m, "cache_read_tokens"),
        output_tokens=tot(m, "output_tokens"), cost_usd=round(tot(m, "cost_usd"), 6),
        redone_model_calls=len(redo),
        redone_tool_calls=len([r for r in tl if kind == "restart_from_scratch" and r["step"] <= STOP_AFTER]),
        redone_input_tokens=tot(redo, "input_tokens"), redone_output_tokens=tot(redo, "output_tokens"),
        redone_cost_usd=round(tot(redo, "cost_usd"), 6),
        new_input_tokens=tot(new, "input_tokens"), new_output_tokens=tot(new, "output_tokens"),
        new_cost_usd=round(tot(new, "cost_usd"), 6),
        model_time_s=round(sum(r["end_s"] - r["start_s"] for r in m), 3),
        tool_time_s=round(sum(r["end_s"] - r["start_s"] for r in tl), 3),
        log_events_replayed=resumed["events_replayed"] if resumed else None,
        log_bytes_replayed=os.path.getsize(os.path.join(cfg_dir, p.get("original_log") or p["log"].replace("_resume", "_original"))) if resumed else None,
        replayed_state_matches=resumed["state_hash_matches"] if resumed else None,
        finished=done is not None,
        submitted_total=submitted[-1] if submitted else None,
        answer_correct=(submitted == [expected]) if done else None,
        path_as_designed=(len(m) == DESIGNED_CALLS[kind]),
        log_file=os.path.relpath(log, out_dir),
    )
    return summary, rows


def analyse(out_dir):
    expected = agent.expected_total()
    summaries, step_rows = [], []
    for pj in sorted(glob.glob(os.path.join(out_dir, "experiment_logs", "*", "processes.json"))):
        for p in json.load(open(pj)):
            s, r = analyse_process(os.path.dirname(pj), p, expected, out_dir)
            summaries.append(s)
            step_rows += r
    df = pd.DataFrame(summaries)
    for c in ["log_events_replayed", "log_bytes_replayed", "submitted_total"]:
        df[c] = df[c].astype("Int64")
    df.to_csv(os.path.join(out_dir, "experiment.csv"), index=False)
    cols = ["model", "caching", "trial", "run", "original_for", "step", "type", "name", "start_s", "end_s", "input_tokens",
            "uncached_input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens", "cost_usd",
            "status", "attempts", "tools_requested", "stop_reason", "detail"]
    st = pd.DataFrame(step_rows).reindex(columns=cols)
    st["duration_s"] = (st.end_s - st.start_s).round(4)
    st[["start_s", "end_s"]] = st[["start_s", "end_s"]].round(4)
    for c in ["step", "input_tokens", "uncached_input_tokens", "cache_write_tokens", "cache_read_tokens",
              "output_tokens", "attempts"]:
        st[c] = st[c].astype("Int64")
    st["cost_usd"] = st["cost_usd"].round(6)
    st.to_csv(os.path.join(out_dir, "experiment_steps.csv"), index=False)
    pd.set_option("display.width", 250, "display.max_columns", 40)
    print(df.groupby(["model", "caching", "run", "original_for"], dropna=False)[["wall_s", "time_to_done_s", "input_tokens", "cache_write_tokens",
                                                  "cache_read_tokens", "output_tokens", "cost_usd"]].median().to_string())
    print("rows", len(df), "| step rows", len(st), "| expected total", expected, "| spend $", round(df.cost_usd.sum(), 4))
    return df, st


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "run":
        run(sys.argv[2], sys.argv[3], sys.argv[4].split(","), int(sys.argv[5]) if len(sys.argv) > 5 else 5)
        analyse(sys.argv[2])
    elif cmd == "analyse":
        analyse(sys.argv[2])
    else:
        sys.exit(__doc__)
