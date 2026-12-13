`exec` dominates: 115 of the 193 tool calls across the six runs (59.6%) are shell commands, and it is the only tool every run used.

| Rank | Tool | Tool calls | Share of all tool calls | Runs using it (of 6) |
|---|---|---|---|---|
| 1 | exec | 115 | 59.6% | 6 |
| 2 | web_fetch | 31 | 16.1% | 2 |
| 3 | web_search | 18 | 9.3% | 1 |
| 4 | read | 14 | 7.3% | 2 |
| 5 | process | 8 | 4.1% | 3 |
| 6 | write | 4 | 2.1% | 1 |
| 7 | edit | 2 | 1.0% | 1 |
| 8 | image | 1 | 0.5% | 1 |
| | Total | 193 | 100.0% | |

Tool names are observed in the traces; counts, shares and the runs column (which I added) are computed from `steps.csv` rows with type `tool_call`.

- **Web tools:** `web_fetch` and `web_search` together make up 49 calls (25.4%), but they come from only two runs. All 18 `web_search` calls are from the conference-papers run.
- **Tail:** the other five tools together account for 29 calls (15.0%).
- **Data quality:** the file has 381 rows and 29 columns, with no duplicates and no tool call missing a name, so I changed nothing. The counts also match the tools listed on the model-call rows (193 both ways).
- **File location:** the files were at `/mnt/session/uploads/mnt/data/`, not `/mnt/data/`.

Caveats:
- **Small sample:** this is six runs of one model, and every run was cut short, so the mix describes these runs rather than agent behaviour in general.
- **Errors counted:** 9 of the 193 calls returned a tool error and are still counted.
- **Parallel calls:** tools requested together in one model response are counted individually.

One mismatch with the reference report: it gives 37 successful model calls for `task_8_real_image_category`, but `steps.csv` has 35. The other two status-200 responses in that run are non-model requests through the proxy (`GET /health` and `GET /files/images.tar`). The report's other figures for the four failed runs match the CSV, and tool counts are unaffected.

The chart is a single self-contained HTML file with D3 inlined, so it opens offline; it has hover and keyboard tooltips, a table toggle, and light and dark modes.

Files are in `/mnt/session/outputs/`:
- `tool_call_counts.csv`
- `tool_calls_by_tool.html`