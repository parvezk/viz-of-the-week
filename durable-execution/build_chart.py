#!/usr/bin/env python3
"""Build the self-contained chart: inline D3 and the experiment data into chart_template.html.

Usage: python build_chart.py <path to d3.min.js (v7)> <dir with experiment.csv, experiment_steps.csv>
Output: resume_vs_restart.html in the same dir.
"""
import datetime
import glob
import json
import os
import sys

import pandas as pd

D3 = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import experiment as ex  # noqa: E402  (constants only; nothing runs on import)

DRAWN = "claude-opus-5-5"
runs = pd.read_csv(os.path.join(OUT, "experiment.csv"))
steps = pd.read_csv(os.path.join(OUT, "experiment_steps.csv"))

num = ["wall_s", "startup_s", "replay_s", "time_to_stop_point_s", "time_to_done_s", "model_calls", "tool_calls",
       "input_tokens", "uncached_input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens",
       "cost_usd", "redone_cost_usd", "new_cost_usd", "log_events_replayed", "log_bytes_replayed"]
summary = {}
for (model, caching, run), g in runs.groupby(["model", "caching", "run"]):
    s = {c: dict(median=float(g[c].median()), min=float(g[c].min()), max=float(g[c].max()))
         for c in num if g[c].notna().any()}
    s["n"] = int(len(g))
    summary[f"{model}|{caching}|{run}"] = s

d = runs[runs.model == DRAWN]
rec = d[d.run != "original_stopped"]
assert rec.finished.all() and rec.answer_correct.astype(str).eq("True").all() and d.path_as_designed.all()
rep = d[d.run == "resume_from_log"]
assert rep.replayed_state_matches.astype(str).eq("True").all()
on = d[d.caching == "on"]
# a restart that cannot reuse the dead run's cache costs what an uninterrupted cached run costs:
# steps 1-6 as the killed run paid for them cold, plus steps 7-10 as the resumed run paid for them
cold_restart = float(on[on.run == "original_stopped"].cost_usd.median() + on[on.run == "resume_from_log"].cost_usd.median())

first_log = sorted(glob.glob(os.path.join(OUT, "experiment_logs", ex.config_name(DRAWN, "off"), "trial1_original*.jsonl")))[0]
first = json.loads(open(first_log).readline())
date = datetime.datetime.fromtimestamp(first["t"], datetime.timezone.utc).strftime("%Y-%m-%d")

# the recorded WildClaw run, for the one "scale" footnote (an estimate, see notes.md)
te = pd.read_csv(os.path.join(OUT, "trace_estimate.csv"))
tr = te[(te.task_id == "task_4_2022_conference_papers") & (te.recovery == "restart_from_scratch")].iloc[0]
trace = dict(task_id=tr.task_id, n_calls=int(tr.model_calls_redone), cost_usd=float(tr.cost_usd), time_s=float(tr.time_s))

configs = [dict(model=DRAWN, caching="off"), dict(model=DRAWN, caching="on")] + \
          [dict(model=m, caching=c) for (m, c), _ in runs[runs.model != DRAWN].groupby(["model", "caching"])]
data = dict(
    drawn_model=DRAWN, date=date, stop_after=ex.STOP_AFTER,
    prices=ex.PRICES, price_source=ex.PRICE_SOURCE, configs=configs,
    runs=json.loads(runs.to_json(orient="records")),
    steps=json.loads(steps[steps.model == DRAWN].to_json(orient="records")),
    summary=summary, trace=trace, cold_restart_cost=cold_restart,
    checks=dict(recoveries=int(len(rec)), replays=int(len(rep))),
)
html = open(os.path.join(HERE, "chart_template.html"), encoding="utf-8").read()
html = html.replace("/*__D3__*/", open(D3, encoding="utf-8").read().replace("</script>", "<\\/script>"))
html = html.replace("/*__DATA__*/", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
path = os.path.join(OUT, "resume_vs_restart.html")
open(path, "w", encoding="utf-8").write(html)
print(path, os.path.getsize(path), "bytes;", len(data["steps"]), "step rows;", date, "; cold restart", round(cold_restart, 6))
for key, v in summary.items():
    print(key.ljust(52), v["n"], {c: round(v[c]["median"], 4) for c in ("wall_s", "cost_usd")})
