#!/usr/bin/env python3
"""ETL: sammshen/wildclaw-opus-traces -> one row per step for six failed runs.

Source  : https://huggingface.co/datasets/sammshen/wildclaw-opus-traces (MIT)
Revision: a8f1321c92433992d5e20b2e38537002084c19ec (pinned)
Input   : the per-task *_trace.jsonl files at the repo root (60 files)
Output  : steps.csv, steps.json, runs_summary.csv

Usage: python etl.py <dir with the downloaded dataset> <output dir>

Every value written here is either copied from the trace ("observed") or
derived from it by the arithmetic in this file ("computed"). Nothing is
estimated in this script.
"""
import glob
import json
import os
import re
import sys

import pandas as pd

RAW = sys.argv[1] if len(sys.argv) > 1 else "data/raw"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
REVISION = "a8f1321c92433992d5e20b2e38537002084c19ec"

# The run the reference report names, then five comparison runs.
# failure_kind is assigned from what the trace shows (see classify() below).
RUNS = [
    "01_Productivity_Flow_task_4_2022_conference_papers",   # focus run
    "01_Productivity_Flow_task_5_wikipedia_biography",
    "01_Productivity_Flow_task_6_calendar_scheduling",
    "01_Productivity_Flow_task_8_real_image_category",
    "01_Productivity_Flow_task_3_bibtex",
    "02_Code_Intelligence_task_8_link_a_pix_color_zh",
]
CHAT = "/v1/chat/completions"


def norm_id(s):
    """The harness strips punctuation from tool-call ids when it sends them back
    (toolu_bdrk_01ab -> toolubdrk01ab), so compare on alphanumerics only."""
    return re.sub(r"[^A-Za-z0-9]", "", s or "")


def one_line(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def assistant_text(msg):
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def main_argument(arguments, n=160):
    """The argument that says what the tool was asked to do, e.g. 'query: ...'."""
    try:
        j = json.loads(arguments)
    except Exception:
        return one_line(arguments, n)
    if isinstance(j, dict):
        for key in ("command", "query", "url", "file_path", "path", "action", "image", "prompt"):
            if key in j:
                return one_line(f"{key}: {j[key]}", n)
    return one_line(arguments, n)


def tool_result_info(content):
    """Return (status, chars, tool_reported_ms) for a tool-result message."""
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    status, took = "ok", None
    try:
        j = json.loads(text)
        if isinstance(j, dict):
            if j.get("status") == "error":
                status = "tool_error"
            if isinstance(j.get("tookMs"), (int, float)):
                took = j["tookMs"]
    except Exception:
        pass
    return status, len(text), took


def parse_run(task_name):
    path = os.path.join(RAW, task_name + "_trace.jsonl")
    recs = [json.loads(line) for line in open(path)]
    meta = recs[0]["task_metadata"]
    reqs = sorted((r for r in recs if r["type"] == "request"), key=lambda r: r["timestamp_rel_s"])
    resp = {r["request_id"]: r for r in recs if r["type"] == "response"}
    chat = [r for r in reqs if r.get("path") == CHAT]
    other_http = [r for r in reqs if r.get("path") != CHAT]

    rows = []
    base = dict(run=task_name, category=meta["category"], task_id=meta["task_id"])

    # --- "other": time on the trace clock before the first model request
    first = chat[0]
    rows.append(dict(base, type="other", tool_name=None, call_index=None,
                     start_s=0.0, end_s=first["timestamp_rel_s"],
                     timing_basis="inferred", status="ok", http_status=None,
                     detail="time on the trace clock before the first model request (harness start-up)"))

    # --- "other": non-model HTTP requests that went through the proxy
    for r in other_http:
        rp = resp.get(r["request_id"])
        rows.append(dict(base, type="other", tool_name=None, call_index=None,
                         start_s=r["timestamp_rel_s"],
                         end_s=rp["timestamp_rel_s"] if rp else None,
                         timing_basis="observed",
                         status="ok" if rp and rp["status_code"] == 200 else "no_response",
                         http_status=rp["status_code"] if rp else None,
                         request_id=r["request_id"], start_utc=r["timestamp_utc"],
                         detail=f"{r.get('method')} {r.get('path')} through the proxy (not a model call; the response body is an HTML page)"))

    # --- model calls and the tool calls each one requested
    for i, q in enumerate(chat):
        k = i + 1
        rp = resp.get(q["request_id"])
        body = rp["body"] if rp else None
        nxt = chat[i + 1] if i + 1 < len(chat) else None
        row = dict(base, type="model_call", tool_name=None, call_index=k,
                   start_s=q["timestamp_rel_s"], end_s=rp["timestamp_rel_s"] if rp else None,
                   timing_basis="observed", request_id=q["request_id"], start_utc=q["timestamp_utc"],
                   request_chars=len(json.dumps(q["body"], ensure_ascii=False)),
                   n_messages=len(q["body"]["messages"]))
        if rp is None:
            row.update(status="no_response", http_status=None,
                       detail="request recorded, no response in the trace (cause not recorded)")
            rows.append(row)
            continue
        row["http_status"] = rp["status_code"]
        if rp["status_code"] != 200:
            err = body.get("error", {}) if isinstance(body, dict) else {}
            row.update(status=f"http_{rp['status_code']}", detail=one_line(err.get("message", ""), 200))
            rows.append(row)
            continue
        msg = body["choices"][0]["message"]
        u = body.get("usage", {})
        tcs = msg.get("tool_calls") or []
        row.update(status="ok", input_tokens=u.get("prompt_tokens"), output_tokens=u.get("completion_tokens"),
                   cost_usd=u.get("cost"), cached_tokens=(u.get("prompt_tokens_details") or {}).get("cached_tokens"),
                   tools_requested="|".join(t["function"]["name"] for t in tcs),
                   n_tools_requested=len(tcs),
                   detail=one_line(assistant_text(msg), 160))
        rows.append(row)

        # tool results appear as role=tool messages in the NEXT model request
        results = {}
        if nxt is not None:
            for m in nxt["body"]["messages"][len(q["body"]["messages"]):]:
                if m.get("role") == "tool":
                    results[norm_id(m.get("tool_call_id"))] = m
        for j, t in enumerate(tcs):
            res = results.get(norm_id(t["id"]))
            st, chars, took = tool_result_info(res["content"]) if res else ("no_result", None, None)
            rows.append(dict(base, type="tool_call", tool_name=t["function"]["name"], call_index=k,
                             start_s=rp["timestamp_rel_s"], end_s=nxt["timestamp_rel_s"] if nxt else None,
                             timing_basis="inferred", status=st, http_status=None,
                             tool_call_id=t["id"], parallel_group_size=len(tcs), parallel_slot=j + 1,
                             result_chars=chars, tool_reported_ms=took,
                             detail=main_argument(t["function"]["arguments"])))

    df = pd.DataFrame(rows)
    order = {"other": 0, "model_call": 1, "tool_call": 2}
    df["_o"] = df["type"].map(order)
    df = df.sort_values(["start_s", "_o", "parallel_slot"], kind="stable").drop(columns="_o").reset_index(drop=True)
    df.insert(1, "step", range(1, len(df) + 1))
    df["duration_s"] = df["end_s"] - df["start_s"]
    return df


def classify(df):
    """Label how the run ended, from the last model call in the trace."""
    last = df[df.type == "model_call"].iloc[-1]
    if last.status == "http_402":
        return "http_402_out_of_credits"
    if last.status == "no_response":
        return "final_request_unanswered"
    return "completed"


def main():
    frames = [parse_run(r) for r in RUNS]
    steps = pd.concat(frames, ignore_index=True)

    cols = ["run", "category", "task_id", "step", "type", "tool_name", "call_index",
            "start_s", "end_s", "duration_s", "timing_basis",
            "input_tokens", "output_tokens", "cost_usd", "status", "http_status",
            "tools_requested", "n_tools_requested", "parallel_group_size", "parallel_slot",
            "tool_reported_ms", "result_chars", "cached_tokens", "request_chars", "n_messages",
            "tool_call_id", "request_id", "start_utc", "detail"]
    steps = steps.reindex(columns=cols)
    for c in ["call_index", "input_tokens", "output_tokens", "http_status", "n_tools_requested",
              "parallel_group_size", "parallel_slot", "result_chars", "cached_tokens",
              "request_chars", "n_messages", "tool_reported_ms"]:
        steps[c] = steps[c].astype("Int64")
    for c in ["start_s", "end_s", "duration_s"]:
        steps[c] = steps[c].round(3)

    # --- per-run summary (all computed from steps)
    summ = []
    for run, g in steps.groupby("run", sort=False):
        m = g[g.type == "model_call"]
        ok = m[m.status == "ok"]
        t = g[g.type == "tool_call"]
        last = m.iloc[-1]
        fail_t = last.end_s if pd.notna(last.end_s) else last.start_s
        summ.append(dict(
            run=run, task_id=g.task_id.iloc[0], category=g.category.iloc[0],
            failure_kind=classify(g),
            n_steps=len(g), n_model_calls=len(m), n_model_calls_ok=len(ok),
            n_tool_calls=len(t), n_tool_errors=int((t.status == "tool_error").sum()),
            n_other=int((g.type == "other").sum()),
            failed_call_index=int(last.call_index),
            first_request_s=round(float(m.start_s.iloc[0]), 3),
            failure_s=round(float(fail_t), 3),
            elapsed_first_request_to_failure_s=round(float(fail_t - m.start_s.iloc[0]), 3),
            model_time_s=round(float(ok.duration_s.sum()), 3),
            tool_window_time_s=round(float(t.drop_duplicates("call_index").duration_s.sum()), 3),
            input_tokens=int(ok.input_tokens.sum()), output_tokens=int(ok.output_tokens.sum()),
            cached_tokens=int(ok.cached_tokens.sum()),
            cost_usd=round(float(ok.cost_usd.sum()), 6),
            tools=json.dumps(t.tool_name.value_counts().to_dict()),
            failed_request_chars=int(last.request_chars),
            failure_message=last.detail,
        ))
    summ = pd.DataFrame(summ)

    os.makedirs(OUT, exist_ok=True)
    steps.to_csv(os.path.join(OUT, "steps.csv"), index=False)
    summ.to_csv(os.path.join(OUT, "runs_summary.csv"), index=False)
    doc = {
        "source": "https://huggingface.co/datasets/sammshen/wildclaw-opus-traces",
        "revision": REVISION, "license": "MIT",
        "note": "One row per step. Model-call times, tokens and cost are observed in the trace; "
                "tool-call windows are inferred from the gap between a response and the next request.",
        "runs": [dict(s, tools=json.loads(s["tools"]),
                      steps=json.loads(steps[steps.run == s["run"]].drop(columns=["run", "category", "task_id"])
                                       .to_json(orient="records")))
                 for s in summ.to_dict("records")],
    }
    with open(os.path.join(OUT, "steps.json"), "w") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)

    pd.set_option("display.width", 250, "display.max_columns", 40)
    print("steps", steps.shape)
    print(steps.dtypes)
    print(steps.groupby(["run", "type"]).size().unstack(fill_value=0))
    print(summ.drop(columns=["failure_message", "category", "run"]).T)


if __name__ == "__main__":
    main()
