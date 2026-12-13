On `claude-opus-5-5`, model calls take about 85% of combined model-call and tool-call time whether prompt caching is off or on. The half-point gap between the two settings is far smaller than the trial-to-trial spread, so this data does not show caching changing the split.

| Caching | Model calls (s) | Tool calls (s) | Model + tool (s) | Model-call share |
|---|---|---|---|---|
| off | 174.97 | 30.20 | 205.16 | 85.28% |
| on | 168.92 | 30.21 | 199.13 | 84.83% |

All figures are computed from the observed `duration_s` values in `experiment_steps.csv`. Each row sums 130 model-call steps and 120 tool-call steps from 20 processes (5 trials). The share is model-call seconds divided by model-call plus tool-call seconds; start-up and log-replay rows are left out.

- **Sample size:** there are only 5 trials per setting. Per-trial shares run from 81% to 90% with caching off and 81% to 91% with it on.
- **Trial 4:** in both settings it has several model calls of about 5 s against a median near 1 s, which pulls the pooled share up. Without trial 4 the shares are 82.8% (off) and 81.4% (on).
- **What is pooled:** each bar mixes killed runs, resumes and restarts, so it describes the experiment as a whole, not one run.
- **Zero-length tool calls:** 10 `submit_total` tool calls per setting have a duration of 0.0 s; I kept them as recorded.
- **Cleaning:** none was needed. There are no duplicates, no missing values in the columns used, and `duration_s` matches `end_s - start_s` to within 0.0001 s.
- **Cross-check:** the sums match `model_time_s` and `tool_time_s` in the repo's `experiment.csv` to within 0.001 s.
- **Reference report:** its computed numbers are about the WildClaw traces, which are not in this file, so I could not check them here.
- **File location:** the data was at `/mnt/session/uploads/mnt/data/`, not `/mnt/data/`.

The chart is a horizontal stacked bar, one bar per caching setting, with D3 inlined so it opens offline. I checked it in a headless browser in light and dark mode and at phone width.

Files are in `/mnt/session/outputs/`:
- `opus55_model_vs_tool_time_by_caching.csv`
- `opus55_model_vs_tool_time_by_caching.html`