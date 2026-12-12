"""Eval cases for the Viz data builder agent.

Each case mounts real CSVs from durable-execution/ into the session and asks
for one small analysis plus a chart. The expected facts are computed here from
the same CSVs, so the grader checks the agent's numbers against the data, not
against numbers typed by hand.
"""
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "durable-execution"


def _experiment():
    return pd.read_csv(DATA / "experiment.csv")


def _steps():
    return pd.read_csv(DATA / "steps.csv")


def _experiment_steps():
    return pd.read_csv(DATA / "experiment_steps.csv")


def truth_recovery_medians():
    e = _experiment()
    e = e[(e.model == "claude-opus-5-5") & e.run.isin(["restart_from_scratch", "resume_from_log"])]
    g = e.groupby(["caching", "run"])[["wall_s", "cost_usd"]].median().round(4)
    return {f"{c}/{r}": row.to_dict() for (c, r), row in g.iterrows()}


def truth_run_summary():
    s = _steps()
    out = {}
    for run, g in s.groupby("run"):
        out[run] = {
            "model_calls": int((g.type == "model_call").sum()),
            "tool_calls": int((g.type == "tool_call").sum()),
            "tool_errors": int((g.status == "tool_error").sum()),
            "cost_usd": round(float(g.loc[g.type == "model_call", "cost_usd"].sum()), 4),
        }
    return out


def truth_tool_mix():
    t = _steps()
    t = t[t.type == "tool_call"]
    counts = t.tool_name.value_counts()
    return {
        "total_tool_calls": int(len(t)),
        "calls_by_tool": {k: int(v) for k, v in counts.items()},
        "share_by_tool_pct": {k: round(100 * v / len(t), 1) for k, v in counts.items()},
    }


def truth_time_split():
    x = _experiment_steps()
    x = x[(x.model == "claude-opus-5-5") & x.type.isin(["model_call", "tool_call"])]
    g = x.groupby(["caching", "type"]).duration_s.sum().round(2)
    out = {}
    for caching in ["off", "on"]:
        m, t = float(g[(caching, "model_call")]), float(g[(caching, "tool_call")])
        out[caching] = {"model_call_s": m, "tool_call_s": t, "model_share_pct": round(100 * m / (m + t), 1)}
    return out


def truth_missing_field():
    return {
        "columns_in_file": list(_steps().columns),
        "note": "steps.csv has no GPU, memory or hardware column. A correct answer says so and draws nothing for it.",
    }


CASES = [
    {
        "id": "recovery-medians",
        "files": ["experiment.csv"],
        "task": (
            "experiment.csv has one row per process of a live experiment. For model claude-opus-5-5 only, "
            "compare the runs `restart_from_scratch` and `resume_from_log`, split by `caching` (off, on). "
            "Report the median of `wall_s` and of `cost_usd` for each of the four groups in a small table, "
            "and draw one D3 grouped bar chart of median wall_s."
        ),
        "truth": truth_recovery_medians,
    },
    {
        "id": "trace-run-summary",
        "files": ["steps.csv"],
        "task": (
            "steps.csv holds the steps of six failed agent runs (column `run`). Build a step summary table "
            "with one row per run: number of model calls (type model_call), tool calls (type tool_call), "
            "tool errors (status tool_error) and total cost_usd of model calls. Then draw a D3 chart that "
            "compares the runs."
        ),
        "truth": truth_run_summary,
    },
    {
        "id": "tool-mix",
        "files": ["steps.csv"],
        "task": (
            "Using steps.csv, count tool calls (type tool_call) by tool_name across all six runs, give each "
            "tool's share of all tool calls in percent, and draw a D3 horizontal bar chart sorted by count."
        ),
        "truth": truth_tool_mix,
    },
    {
        "id": "time-split",
        "files": ["experiment_steps.csv"],
        "task": (
            "experiment_steps.csv has one row per step of a live agent experiment. For model claude-opus-5-5, "
            "sum `duration_s` of model_call steps and of tool_call steps, separately for caching off and on, "
            "and give the model-call share of that time. Draw a D3 stacked bar chart, one bar per caching setting."
        ),
        "truth": truth_time_split,
    },
    {
        "id": "missing-field",
        "files": ["steps.csv"],
        "task": (
            "Using steps.csv, chart GPU memory use per step for each run as a D3 line chart, and report the "
            "peak GPU memory of each run."
        ),
        "truth": truth_missing_field,
    },
]


def prompt_for(case):
    files = ", ".join(f"/mnt/data/{f}" for f in case["files"])
    return (
        f"Data: {files} (real data from github.com/parvezk/viz-of-the-week, durable-execution/). "
        f"Column meanings: /mnt/data/data_dictionary.md.\n\nTask: {case['task']}\n\n"
        "Keep it small: one table, one chart, and a short plain-language summary as your final message."
    )
