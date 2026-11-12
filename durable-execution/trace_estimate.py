#!/usr/bin/env python3
"""Trace-based estimate of resume vs restart for the recorded WildClaw runs.

This is NOT the live experiment (that is experiment.py, which calls the Claude
API). Nobody recorded a recovery of the WildClaw runs, so this script estimates
one from the trace and measures locally the one part that needs no model, the
log replay.

For each failed run it
  1. rebuilds the event log a durable harness would have written, one event per
     completed step, from the recorded requests and responses, appending and
     fsync-ing after every event (write time: observed on this machine);
  2. "resumes" five times: reads the log from disk, rebuilds the conversation
     and checks that it equals, message for message, the request the agent was
     sending when it died (replay time: observed on this machine);
  3. writes one "restart" row whose time, tokens and cost are the totals of the
     original run up to the failure point (estimate: assumes a rerun repeats the
     same steps at the same speed and price).

Usage: python trace_estimate.py <dataset dir> <output dir>
"""
import copy
import gc
import json
import os
import platform
import statistics
import sys
import tempfile
import time

import numpy as np
import pandas as pd

RAW = sys.argv[1] if len(sys.argv) > 1 else "data/raw"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
TRIALS = 5
CHAT = "/v1/chat/completions"


def load_chat(run):
    recs = [json.loads(line) for line in open(os.path.join(RAW, run + "_trace.jsonl"))]
    reqs = sorted((r for r in recs if r["type"] == "request" and r.get("path") == CHAT),
                  key=lambda r: r["timestamp_rel_s"])
    resp = {r["request_id"]: r for r in recs if r["type"] == "response"}
    return reqs, resp


def build_events(reqs, resp):
    """One event per completed step, in the order the harness saw them."""
    first = reqs[0]["body"]
    events = [{"type": "run_started",
               "params": {k: v for k, v in first.items() if k not in ("messages", "tools")},
               "tools": first["tools"], "messages": first["messages"]}]
    for i in range(len(reqs) - 1):
        a, b = reqs[i]["body"]["messages"], reqs[i + 1]["body"]["messages"]
        usage = resp[reqs[i]["request_id"]]["body"].get("usage", {})
        # the harness sometimes rewrites old tool output to save context; a
        # journal has to record that decision or the replayed state would differ
        for j in range(len(a)):
            if a[j] != b[j]:
                events.append({"type": "context_compacted", "before_call": i + 2,
                               "message_index": j, "message": b[j]})
        for m in b[len(a):]:
            if m["role"] == "assistant":
                events.append({"type": "model_call_completed", "call_index": i + 1,
                               "message": m, "usage": usage})
            else:
                events.append({"type": "tool_call_completed", "call_index": i + 1, "message": m})
    for seq, e in enumerate(events):
        e["seq"] = seq
    return events


def write_log(events, path):
    """Append one event at a time and fsync, as a durable harness would."""
    t0 = time.perf_counter()
    with open(path, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return time.perf_counter() - t0


def replay(path):
    """Resume: read the log and rebuild the state for the next model call."""
    t0 = time.perf_counter()
    messages, tools, n = None, None, 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            n += 1
            if e["type"] == "run_started":
                messages, tools = e["messages"], e["tools"]
            elif e["type"] == "context_compacted":
                messages[e["message_index"]] = e["message"]
            else:
                messages.append(e["message"])
    return time.perf_counter() - t0, messages, tools, n


def main():
    steps = pd.read_csv(os.path.join(OUT, "steps.csv"))
    summ = pd.read_csv(os.path.join(OUT, "runs_summary.csv"))
    rows = []
    tmp = tempfile.mkdtemp(prefix="eventlog_")
    for s in summ.to_dict("records"):
        run = s["run"]
        reqs, resp = load_chat(run)
        events = build_events(reqs, resp)
        failed = reqs[-1]["body"]
        m = steps[(steps.run == run) & (steps.type == "model_call")]
        ok = m[m.status == "ok"]
        t = steps[(steps.run == run) & (steps.type == "tool_call")]

        # ---- price per token, computed from the 200 responses of this run
        A = np.c_[ok.input_tokens.astype(float), ok.output_tokens.astype(float)]
        price_in, price_out = np.linalg.lstsq(A, ok.cost_usd.astype(float), rcond=None)[0]
        price_resid = float(np.abs(A @ [price_in, price_out] - ok.cost_usd).max())

        # ---- estimate the prompt size of the call that failed (no usage recorded)
        # prompt(k) ~ prompt(k-1) + tokens_per_char * (request_chars(k) - request_chars(k-1)),
        # tokens_per_char = slope of prompt tokens on request characters over this run's
        # 200 responses. Backtested on calls 6..n of the same run (walk-forward).
        x, y = ok.request_chars.to_numpy(float), ok.input_tokens.to_numpy(float)
        tok_per_char = np.polyfit(x, y, 1)[0]
        errs = []
        for k in range(5, len(ok)):
            bk = np.polyfit(x[:k], y[:k], 1)[0]
            errs.append(abs(y[k - 1] + bk * (x[k] - x[k - 1]) - y[k]))
        backtest_mae, backtest_max = float(np.mean(errs)), float(np.max(errs))
        next_in = float(y[-1] + tok_per_char * (s["failed_request_chars"] - x[-1]))
        next_cost = next_in * price_in

        # ---- restart: everything before the failed request is done again
        restart_time = float(m.start_s.iloc[-1] - m.start_s.iloc[0])
        common = dict(run=run, task_id=s["task_id"], failure_kind=s["failure_kind"],
                      failed_call_index=s["failed_call_index"],
                      next_call_input_tokens_est=round(next_in),
                      next_call_input_cost_usd_est=round(next_cost, 4),
                      next_call_est_backtest_mae_tokens=round(backtest_mae),
                      next_call_est_backtest_max_err_tokens=round(backtest_max),
                      price_in_usd_per_mtok=round(price_in * 1e6, 4),
                      price_out_usd_per_mtok=round(price_out * 1e6, 4))

        for trial in range(1, TRIALS + 1):
            path = os.path.join(tmp, f"{s['task_id']}_trial{trial}.jsonl")
            w = write_log(copy.deepcopy(events), path)       # the run, writing its log
            gc.collect()
            dt, messages, tools, n = replay(path)             # the recovery
            verified = (messages == failed["messages"]) and (tools == failed["tools"])
            rows.append(dict(common, trial=trial, recovery="resume_from_log",
                             time_s=round(dt, 6), time_label="observed (local replay, this sandbox)",
                             input_tokens=0, output_tokens=0, cost_usd=0.0,
                             tokens_cost_label="computed (replay makes no model call)",
                             model_calls_redone=0, tool_calls_redone=0,
                             log_events=n, log_bytes=os.path.getsize(path),
                             log_write_s=round(w, 6), state_matches_failed_request=verified))
        rows.append(dict(common, trial=pd.NA, recovery="restart_from_scratch",
                         time_s=round(restart_time, 3), time_label="estimated (original run's elapsed time, n=1)",
                         input_tokens=int(ok.input_tokens.sum()), output_tokens=int(ok.output_tokens.sum()),
                         cost_usd=round(float(ok.cost_usd.sum()), 6),
                         tokens_cost_label="estimated (original run's totals, n=1)",
                         model_calls_redone=len(ok), tool_calls_redone=len(t),
                         log_events=pd.NA, log_bytes=pd.NA, log_write_s=pd.NA,
                         state_matches_failed_request=pd.NA))
        print(f"{s['task_id']}: events={len(events)} price_in=${price_in*1e6:.3f}/M price_out=${price_out*1e6:.3f}/M "
              f"(max resid ${price_resid:.6f}); next-call est {next_in:,.0f} tok (backtest MAE {backtest_mae:,.0f}, max {backtest_max:,.0f}) "
              f"-> ${next_cost:.3f}")

    cols = ["run", "task_id", "failure_kind", "failed_call_index", "recovery", "trial",
            "time_s", "time_label", "input_tokens", "output_tokens", "cost_usd", "tokens_cost_label",
            "model_calls_redone", "tool_calls_redone", "log_events", "log_bytes", "log_write_s",
            "state_matches_failed_request", "next_call_input_tokens_est", "next_call_input_cost_usd_est",
            "next_call_est_backtest_mae_tokens", "next_call_est_backtest_max_err_tokens", "price_in_usd_per_mtok", "price_out_usd_per_mtok"]
    df = pd.DataFrame(rows)[cols]
    df["trial"] = df["trial"].astype("Int64")
    df.to_csv(os.path.join(OUT, "trace_estimate.csv"), index=False)

    pd.set_option("display.width", 250, "display.max_columns", 40)
    print(df[["task_id", "recovery", "trial", "time_s", "input_tokens", "output_tokens", "cost_usd",
              "log_events", "log_bytes", "log_write_s", "state_matches_failed_request"]].to_string())
    r = df[df.recovery == "resume_from_log"].groupby("task_id").agg(
        replay_median_s=("time_s", "median"), replay_min_s=("time_s", "min"), replay_max_s=("time_s", "max"),
        write_median_s=("log_write_s", "median"), events=("log_events", "first"), bytes=("log_bytes", "first"),
        all_verified=("state_matches_failed_request", "all"))
    print(r)
    print("machine:", platform.platform(), "| python", platform.python_version(), "| tmp fs:", tmp)


if __name__ == "__main__":
    main()
