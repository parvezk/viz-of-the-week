# Durable execution: resume vs restart for a failed agent run

One chart. A small tool-using agent on Claude Opus 5.5 is killed after step 6 of 10, then recovered
two ways: restart from scratch, or resume by replaying its event log. Five live trials of each, with
prompt caching off and with it on.

![Preview of the chart](resume_vs_restart.png)

Median of 5 trials on `claude-opus-5-5`:

| | Restart | Resume |
|---|---|---|
| Caching off | 12.7 s, $0.050 | 5.0 s, $0.024 |
| Caching on | 13.0 s, $0.014 | 4.9 s, $0.007 |

Times and tokens are observed. Dollars are tokens × list price. The same task on `claude-opus-4-6`
(caching off) is in the chart's table view and in `experiment.csv`.

- **Chart:** `resume_vs_restart.html`. Self-contained, opens offline. Hover a step for its details.
  The table view under the chart has every figure.
- **Experiment data:** `experiment.csv` (one row per process), `experiment_steps.csv` (one row per
  step), `experiment_logs/` (raw event logs). Code: `agent.py`, `experiment.py`.
- **Trace data:** `steps.csv` / `steps.json` hold step tables for six failed runs from
  [sammshen/wildclaw-opus-traces](https://huggingface.co/datasets/sammshen/wildclaw-opus-traces)
  (MIT, revision `a8f1321`). `trace_estimate.csv` estimates what a restart of those would cost.
- **Read first:** `notes.md`. It says which numbers are observed, computed and estimated, why the
  cached restart figure is a best case, where the reference report was wrong, and what would change
  the chart. Columns are in `data_dictionary.md`.

Rebuild with `./run_all.sh`. The experiment step calls the API and needs `ANTHROPIC_API_KEY`; without
it the script rebuilds everything else from the committed logs.
