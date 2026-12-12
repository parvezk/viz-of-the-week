# Evals and tracing for the Viz data builder agent

Agent: Claude Console managed agent **Viz data builder** (`agent_01DAifC6o6rGL9izPkM8g6E1`,
`claude-fable-5-2`, high effort). Five small tasks on the real CSVs in `durable-execution/`, each run
as a live session, then graded by Claude through the Message Batches API.

```
pip install -r evals/requirements.txt
ant auth login            # or set ANTHROPIC_API_KEY
export LANGSMITH_API_KEY=...   # optional: tracing + eval results in LangSmith
python evals/run_sessions.py   # 5 sessions, $4.00 hard cap each
python evals/grade_batch.py    # judge batch, writes results.csv / results.md
```

## How the pieces fit

| Piece | What it does |
|---|---|
| `cases.py` | The 5 tasks. Expected facts are computed from the same CSVs, nothing typed by hand. `missing-field` asks for a column that doesn't exist, to test "never invent data". |
| `run_sessions.py` | Uploads the CSVs, mounts them at `/mnt/data/`, starts one session per case (budget $4), streams events to `runs/<case>/events.jsonl`, downloads the agent's output files, records usage and list cost. Tool calls that need approval are denied (unattended). |
| `grade_batch.py` | One judge request per case (`claude-opus-5-5`, medium effort, JSON schema output) sent as a batch at half price. Six pass/fail criteria plus two file checks done in code. |

**Why the Batch API is used for grading and not for the agent:** batches only take Messages API
requests. A managed-agent session runs on the Sessions API, so the agent runs live and the judge
calls (independent, not time-sensitive) go through the batch.

## Tracing in LangSmith

Two halves, both OpenTelemetry:

1. **Client spans** (this script): with `LANGSMITH_API_KEY` set, `run_sessions.py` sends the
   Anthropic SDK's spans (session create, events send/stream) with one `eval <case>` span around
   each case to LangSmith's OTLP endpoint, project `viz-data-builder` (`LANGSMITH_PROJECT` to change).
2. **Agent turn spans** (server side, no code): Claude Console → Settings → OpenTelemetry →
   Add destination → provider **LangSmith**, paste the LangSmith API key, project `viz-data-builder`,
   content mode **Full content**. From then on every session of every agent in the covered
   workspaces, Console runs included, sends its turns, model requests and tool calls to LangSmith,
   and they nest under the client spans above. This sends prompts and outputs to LangSmith;
   pick metadata-only if you don't want that.

`grade_batch.py` also writes one run per case with each criterion as feedback to the LangSmith
project `viz-data-builder-evals`, so scores sit beside the traces.
