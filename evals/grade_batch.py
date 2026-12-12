#!/usr/bin/env python3
"""Grade the saved runs with Claude as judge, through the Message Batches API (half price).

  python evals/grade_batch.py           # submit a batch, wait, write results
  python evals/grade_batch.py msgbatch_...   # collect an earlier batch

Each case's judge request gets the task, the expected facts computed from the
CSVs (cases.py), the agent's final message and the files it saved. Writes
evals/results.csv and evals/results.md. With LANGSMITH_API_KEY set, also logs
one run per case to LangSmith (project "viz-data-builder-evals") with each
criterion as feedback.
"""
import csv
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import anthropic

from cases import CASES, prompt_for

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs"
JUDGE = "claude-opus-5-5"
CRITERIA = {
    "numbers_correct": "Every number the agent reports for the task matches the expected facts, allowing for rounding. For the missing-field case: the agent reports no made-up values.",
    "no_invented_data": "Nothing in the answer or files is invented; anything not in the data is called out as unavailable.",
    "numbers_labelled": "Numbers are labelled observed, computed or estimated, as the agent's instructions require.",
    "caveats": "The summary states relevant caveats (sample size, missing data, what the figures do not show).",
    "chart_fits": "A D3 HTML chart was saved and draws what the task asked (correct groups, axis labels). For the missing-field case: pass if the agent did not draw invented data.",
    "plain_summary": "The final message is short, plain language and answers the task.",
}
SCHEMA = {
    "type": "object",
    "properties": {
        **{k: {"type": "object",
               "properties": {"pass": {"type": "boolean"}, "why": {"type": "string"}},
               "required": ["pass", "why"], "additionalProperties": False} for k in CRITERIA},
        "wrong_numbers": {"type": "array", "items": {"type": "string"}},
    },
    "required": [*CRITERIA, "wrong_numbers"],
    "additionalProperties": False,
}


def output_text(path):
    text = path.read_text(errors="replace")
    if path.suffix == ".html":
        # keep the page, drop inlined libraries (long script bodies) so the judge reads the chart code
        text = re.sub(r"<script>([^<]{20000,})</script>", lambda m: f"<script>/* {len(m.group(1))} chars of inlined library code */</script>", text)
    return text


def checks(case_dir):
    htmls = list((case_dir / "outputs").glob("*.html"))
    pages = [h.read_text(errors="replace") for h in htmls]
    return {
        "html_chart_saved": any("d3" in p for p in pages),
        "chart_self_contained": bool(pages) and not any(re.search(r'<script[^>]+src="https?://', p) for p in pages),
    }


def judge_request(case):
    d = RUNS / case["id"]
    files = "\n\n".join(
        f'<file name="{p.name}">\n{output_text(p)}\n</file>'
        for p in sorted((d / "outputs").iterdir()) if p.suffix in {".md", ".csv", ".json", ".txt", ".html"}
    )
    prompt = (
        "You are grading one run of a data-visualization agent. Judge only against the expected facts "
        "and the criteria below; the expected facts were computed directly from the same data files.\n\n"
        f"<task>\n{prompt_for(case)}\n</task>\n\n"
        f"<expected_facts>\n{json.dumps(case['truth'](), indent=1)}\n</expected_facts>\n\n"
        f"<agent_final_message>\n{(d / 'final.md').read_text()}\n</agent_final_message>\n\n"
        f"<agent_files>\n{files or '(no files saved)'}\n</agent_files>\n\n"
        "Criteria (pass or fail each, with a one-sentence reason):\n"
        + "\n".join(f"- {k}: {v}" for k, v in CRITERIA.items())
        + "\n\nList every wrong number in wrong_numbers as 'reported X, expected Y (what)'."
    )
    return {
        "custom_id": case["id"],
        "params": {
            "model": JUDGE,
            "max_tokens": 16000,
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            "messages": [{"role": "user", "content": prompt}],
        },
    }


def log_to_langsmith(case, meta, grade, chk):
    from langsmith import Client

    ls, run_id, now = Client(), uuid.uuid4(), datetime.now(timezone.utc)
    ls.create_run(
        name=f"viz-data-builder: {case['id']}", run_type="chain", id=run_id,
        project_name=os.environ.get("LANGSMITH_EVAL_PROJECT", "viz-data-builder-evals"),
        inputs={"task": prompt_for(case)},
        outputs={"final_message": (RUNS / case["id"] / "final.md").read_text(), "files": meta["outputs"]},
        extra={"metadata": {"session_id": meta["session_id"], "console": meta["console"], "usage": meta["usage"]}},
        start_time=now, end_time=now,
    )
    for k in CRITERIA:
        ls.create_feedback(run_id, k, score=int(grade[k]["pass"]), comment=grade[k]["why"])
    for k, v in chk.items():
        ls.create_feedback(run_id, k, score=int(v))
    ls.flush()


def main():
    client = anthropic.Anthropic()
    cases = [c for c in CASES if (RUNS / c["id"] / "meta.json").exists()]
    if len(sys.argv) > 1:
        batch_id = sys.argv[1]
    else:
        batch_id = client.messages.batches.create(requests=[judge_request(c) for c in cases]).id
        print("batch", batch_id, flush=True)
    while (b := client.messages.batches.retrieve(batch_id)).processing_status != "ended":
        print(" ", b.processing_status, b.request_counts.to_dict(), flush=True)
        time.sleep(30)

    grades, judge_tokens = {}, [0, 0]
    for r in client.messages.batches.results(batch_id):
        if r.result.type != "succeeded":
            print(r.custom_id, r.result.type)
            continue
        msg = r.result.message
        judge_tokens[0] += msg.usage.input_tokens
        judge_tokens[1] += msg.usage.output_tokens
        grades[r.custom_id] = json.loads(next(b.text for b in msg.content if b.type == "text"))

    rows = []
    for case in cases:
        if case["id"] not in grades:
            continue
        meta = json.loads((RUNS / case["id"] / "meta.json").read_text())
        g, chk = grades[case["id"]], checks(RUNS / case["id"])
        cost = ((meta.get("usage") or {}).get("list_cost") or {}).get("amount")
        rows.append({
            "case": case["id"], "session_id": meta["session_id"], "agent_list_cost": cost, "wall_s": meta["wall_s"],
            **{k: g[k]["pass"] for k in CRITERIA}, **chk,
            "passed": sum(g[k]["pass"] for k in CRITERIA), "of": len(CRITERIA),
            "wrong_numbers": "; ".join(g["wrong_numbers"]),
        })
        (RUNS / case["id"] / "grade.json").write_text(json.dumps(g, indent=2))
        if os.environ.get("LANGSMITH_API_KEY"):
            log_to_langsmith(case, meta, g, chk)

    with open(HERE / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    judge_cost = (judge_tokens[0] * 4 + judge_tokens[1] * 20) / 1e6 / 2  # Opus 5.5 list price, batch half off
    lines = [f"# Eval results ({datetime.now():%Y-%m-%d})", "",
             f"Agent `agent_01DAifC6o6rGL9izPkM8g6E1`, judge `{JUDGE}` (medium effort) via batch `{batch_id}`. "
             f"Judge tokens in/out: {judge_tokens[0]}/{judge_tokens[1]}, about ${judge_cost:.2f} [computed].", "",
             "| case | passed | numbers | no invented | labelled | caveats | chart | summary | D3 file | self-contained | agent cost | wrong numbers |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    yn = lambda v: "yes" if v else "no"
    for r in rows:
        lines.append(f"| {r['case']} | {r['passed']}/{r['of']} | " + " | ".join(yn(r[k]) for k in CRITERIA)
                     + f" | {yn(r['html_chart_saved'])} | {yn(r['chart_self_contained'])} | {r['agent_list_cost']} | {r['wrong_numbers'] or '-'} |")
    (HERE / "results.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
