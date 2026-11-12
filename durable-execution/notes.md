# Notes: resume vs restart for a failed agent run

Updated 2026-11-12. The chart now draws a live experiment on `claude-opus-5-5`, with prompt caching
off and on. The earlier `claude-opus-4-6` runs are kept in `experiment.csv` and in the chart's table
view. Trace-based figures for the WildClaw runs are kept, as estimates, in `trace_estimate.csv`.

Every number below is tagged **[observed]** (read from a log, a trace or an API response),
**[computed]** (arithmetic on observed values) or **[estimate]** (rests on an assumption, stated next
to it).

Sources:

- Live experiment: `experiment.csv`, `experiment_steps.csv`, raw event logs in `experiment_logs/`.
  Models `claude-opus-5-5` and `claude-opus-4-6` through `api.anthropic.com`, 2026-11-12.
- Trace data: [sammshen/wildclaw-opus-traces](https://huggingface.co/datasets/sammshen/wildclaw-opus-traces)
  (MIT, single uploader), revision `a8f1321c92433992d5e20b2e38537002084c19ec`.
- Prices, US dollars per million tokens, from
  [Anthropic's pricing page](https://platform.claude.com/docs/en/about-claude/pricing), read 2026-11-12:

  | model | input | output | 5-minute cache write | cache read |
  |---|---|---|---|---|
  | claude-opus-5-5 | 4.00 | 20.00 | 5.00 | 0.20 |
  | claude-opus-4-6 | 5.00 | 25.00 | 6.25 | 0.50 |

- Cache rules, from [Anthropic's prompt caching page](https://platform.claude.com/docs/en/build-with-claude/prompt-caching):
  the smallest cacheable prompt is 512 tokens on Opus 5.5 and 4,096 on Opus 4.6; entries live 5 minutes
  and match on the exact prompt prefix.

## The live experiment

**Task.** `agent.py` follows a chain of 8 vaults. Each `open_vault(key)` returns a coin count and the
next key, so look-ups cannot be skipped or run in parallel. It then calls `submit_total` and
answers in one sentence. That is 10 model calls and 9 tool calls. A step is one model call plus the
tool call it asked for. `open_vault` does real work (one million rounds of PBKDF2), so tool time is
measurable.

**Event log.** One JSON line, synced to disk, after every model response, every tool result and
every completed step.

**Kill and recover.** A fresh process runs and hard-exits right after step 6. A new process then
recovers it, either by replaying the log and continuing, or by starting again with no log.

**Opus 5.5 protocol.** 5 trials with caching off and 5 with it on, interleaved. In each trial each
recovery gets its own freshly killed run and its own run id, a line added to the system prompt.
That keeps the two recoveries from reading each other's cache entries. The restart keeps the run
id of the run it replaces, as a resubmitted job would. 40 processes, 260 model calls.

**Differences from the Opus 4.6 runs.** Three, none chosen freely:

- Opus 5.5 rejects the `temperature` parameter, so it runs at the default. Opus 4.6 ran at 0.
- The run id adds about 11 tokens to each prompt. Opus 4.6 had none.
- Opus 4.6 used one killed run per trial, recovered both ways. Without caching that is equivalent.

Opus 4.6 was not run with caching on: this task never exceeds 1,519 input tokens, below that
model's 4,096-token minimum, so the setting would do nothing.

### Opus 5.5 results, median of 5 trials (range)

| | Caching off: restart | Caching off: resume | Caching on: restart | Caching on: resume |
|---|---|---|---|---|
| Time until the task is done | 12.7 s (12.6 to 29.2) | 5.0 s (4.5 to 10.6) | 13.0 s (12.0 to 29.1) | 4.9 s (4.8 to 5.3) |
| Time to be back at the kill point | 7.9 s | 0.11 s | 8.2 s | 0.11 s |
| Model calls / tool calls | 10 / 9 | 4 / 3 | 10 / 9 | 4 / 3 |
| Input tokens | 9,907 | 4,904 | 9,897 | 4,904 |
| of which read from cache | 0 | 0 | 9,531 | 4,552 |
| of which written to cache | 0 | 0 | 344 | 344 |
| Output tokens | 527 | 227 | 527 | 228 |
| Cost | $0.0501 | $0.0242 | $0.0143 | $0.0072 |
| of which steps 1 to 6 done again | $0.0260 | $0 | $0.0070 | $0 |

The killed runs (10 per caching setting) took a median of about 8 s and cost $0.0259 with caching
off and $0.0119 with it on. Times and tokens **[observed]**; costs **[computed]** at list price.

**Resume against restart.**

- Caching off: restart cost 2.07 times the resume and took 2.5 times as long **[computed]**.
- Caching on: restart cost 1.97 times the resume and took 2.7 times as long **[computed]**.
- The dollar gap shrank from $0.026 to $0.007. The time gap, about 8 s, did not move.

**What caching did to the resume.**

- Cost fell 70%, from $0.0242 to $0.0072 **[computed]**. 93% of the resumed run's input tokens were
  read from the cache **[observed]**.
- The resumed process read entries written by the dead one. Its first call, step 7, read 1,022
  cached tokens and wrote 78 **[observed]**. A resume within the cache lifetime behaves, for billing,
  as if the run had never stopped.
- Time did not change visibly: 4.9 s against 5.0 s, with overlapping ranges. Median model-call time
  was 1.03 s with caching on and 1.05 s with it off **[observed]**. The prompts here are short.

**What caching did to the restart.** This is the finding to be careful with.

- The restart's first six calls wrote nothing to the cache and read 632 to 1,023 tokens each
  **[observed]**. It re-bought steps 1 to 6 for $0.0070, not $0.0260.
- It could do that because it started within seconds, sent the same system prompt, and made the
  same calls with the same results. Its tool-call ids differ from the dead run's and the cache
  still matched **[observed]**.
- That is the best case for a restart. Past the 5-minute lifetime, or on a different path, it would
  pay what an uninterrupted cached run pays: about $0.0192 **[computed]**, the killed run's $0.0119
  plus the resumed run's $0.0072.

**Other observations.**

- Log replay took 0.32 to 0.50 ms for 20 events, 8,706 to 8,740 bytes **[observed]**. The rest of
  the 0.11 s to the kill point is the Python process starting.
- All 20 recoveries finished with the correct total, 3,983. All 10 replays rebuilt a conversation
  with the same hash as the one logged at step 6. No API call was retried. Every process made the
  designed number of model calls **[observed]**.
- Token counts varied by a few tokens between trials (input 9,887 to 9,917 for a restart), because
  run ids tokenize differently and the final sentence varies **[observed]**.
- Trial 4 ran during a slow spell at the API. Calls took up to 5.2 s against a median of 1.0 s,
  in both caching settings, with no retries **[observed]**. Those rows are kept; they are why some
  ranges reach 29 s.
- About 85% of each restart's wall time was spent inside model calls **[computed]**.

### Opus 4.6 results, median of 5 trials (range), caching off

| | Original run, killed after step 6 | Restart from scratch | Resume from log |
|---|---|---|---|
| Time until the task is done | not finished | 20.6 s (20.1 to 22.0) | 7.7 s (7.6 to 8.1) |
| Time to be back at the kill point | 12.9 s (12.5 to 13.7) to reach it | 12.8 s (12.5 to 13.4) | 0.10 s (0.09 to 0.11) |
| Input tokens | 4,883 | 10,298 | 5,415 |
| Output tokens | 410 | 653 | 243 |
| Cost | $0.0347 | $0.0678 | $0.0332 |
| of which steps 1 to 6 done again | n/a | $0.0347 | $0 |

Restart cost 2.05 times the resume and took 2.65 times as long **[computed]**. Token counts were
identical in all 5 trials **[observed]**.

Across the two models with caching off: Opus 5.5 finished the same task in 62 to 65% of the time and
for 73 to 74% of the cost **[computed]**. The restart-to-resume ratios barely differ: cost 2.07
against 2.05, time 2.5 against 2.65. This compares two models under slightly different settings,
listed above.

### API spend

At list price **[computed]** from observed tokens; the billed amount was not checked.

| | |
|---|---|
| Opus 5.5: 10 trials | $0.86 |
| Opus 5.5: test runs before them | $0.31 |
| Opus 4.6: 5 trials | $0.68 |
| Opus 4.6: test runs before them | $0.21 |
| Total | $2.06 |

## Observed

Live experiment: every time, token count, cache read and write, stop reason, tool result and hash
check in `experiment.csv`, `experiment_steps.csv` and `experiment_logs/`.

WildClaw trace, run `task_4_2022_conference_papers`:

- 46 model requests; 45 answered HTTP 200, the 46th answered HTTP 402.
- 402 message: "This request requires more credits, or fewer max_tokens. You requested up to 8192
  tokens, but can only afford 1505."
- First model request at 12.751 s on the trace clock; failing request sent at 431.112 s; 402 received
  at 431.862 s.
- Per-call prompt tokens, completion tokens and cost. Smallest prompt 13,587 tokens (call 1),
  largest 78,063 (call 30). `cached_tokens` is 0 on all 45 calls.
- `scores.json` entry for this run: 46 requests, 3,006,238 input tokens, 10,218 output tokens,
  422.39 s elapsed, overall score 0.0.

## Computed

Live experiment: every cost; every median, range, ratio and percentage above.

WildClaw trace, run `task_4_2022_conference_papers`:

| number | value | how |
|---|---|---|
| Input tokens, 45 calls | 3,006,238 | sum of `usage.prompt_tokens`; equals `scores.json` |
| Output tokens | 10,218 | sum of `usage.completion_tokens`; equals `scores.json` |
| Cost | $15.28664 | sum of `usage.cost` |
| Price | $5.00 per million input tokens, $25.00 per million output | least-squares fit of cost on tokens over the 45 calls; residual zero |
| First request to failing request | 418.361 s | 431.112 − 12.751 |
| Time inside model calls | 356.589 s, 85% of the 418.4 s | sum of response time − request time |
| Time in tool windows | 61.770 s over 45 windows, median 0.78 s | gap from each response to the next request |
| Tool calls | 60: exec 25, web_search 18, web_fetch 16, process 1 | count of `tool_calls` in the 45 responses |
| Tool errors | 5, all web_fetch | tool output has `"status": "error"` |
| Steps in the step table | 107 = 1 other + 46 model calls + 60 tool calls | `steps.csv` |

Tool-call times in the trace are inferred, not stamped. Where a tool reports its own duration
(`tookMs`, 33 windows across the six runs) the inferred window is at least as long in all 33.

## Estimates

All remaining estimates concern the WildClaw run, which nobody recovered. They are in
`trace_estimate.csv` and appear on the chart only in the one-line "Scale" footnote.

| number | value | assumption |
|---|---|---|
| Restart of the WildClaw run, time to get back to call 46 | 418.4 s | a rerun repeats the same 105 steps at the same speed |
| Restart of the WildClaw run, spend | $15.29 | same steps, same prices, no caching, as recorded |
| Retry of its call 46, input side | about 74,900 tokens, about $0.37 | last good prompt (73,981) plus 0.346 tokens per added request character; backtest mean error 299 tokens, worst 3,863 |

What the live experiment says about those assumptions: in a small, tightly constrained task the
restart did repeat the same steps at the same token cost. The WildClaw run is 45 calls of web
search and shell work, where a rerun would take a different path. The experiment does not test that.
The experiment also shows that with caching on, a prompt and well-behaved restart can re-buy lost
input at the cache-read price. The WildClaw run used no caching, and its prompts were rewritten
mid-run by the harness, which would break a cache prefix.

## Check of the reference report's computed numbers

| report says | found | verdict |
|---|---|---|
| parquet 708 rows, 355 requests, 353 responses, 61 task ids, 18 MB | 708; 355; 353; 61; 18.1 MB | matches |
| 301 responses with 200, 52 with 402 | 301; 52 | matches |
| card: 60 tasks, 687 records, 128 MB | 60 root files, 687 lines, 128.2 MB for the repository | matches |
| 21-row gap between card and parquet is unexplained | explained: the parquet has 22 extra rows under a 61st task name, `task_1_arxiv_digest_image`, whose request ids all repeat rows of `task_1_arxiv_digest`; the root file for that task has 1 line more than the parquet. 687 − 1 + 22 = 708 | resolved; does not touch the six runs used here |
| task_4: 45 calls, 432 s, 3.0M, 10.2k, $15.29, exec 25, web_search 18, web_fetch 16 | 45; 431.9 s; 3,006,238; 10,218; $15.29; same tool counts, plus process 1 | matches |
| task_5: 40, 434 s, 3.9M, 15.2k, $19.70, web_fetch 15, exec 13, read 8 | 40; 434.1 s; 3,863,379; 15,175; $19.70; same, plus process 4 | matches |
| task_8: **37** successful calls, 316 s, 1.1M, 5.2k, $5.39, exec 32, process 3 | **35** model calls; 316.0 s; 1,052,447; 5,163; $5.39; same tool counts | **mismatch on the call count** |
| task_6: 21, 485 s, 0.5M, 31.6k, $3.43, exec 13, read 6, write 4 | 21; 485.5 s; 528,393; 31,580; $3.43; same, plus edit 2 | matches |
| "dies at step 46" | model call 46, which is step 107 once tool calls are rows | wording |
| resume lane width from a vendor's "few milliseconds" per entry | 20 entries replayed in about 0.4 ms from a local file | measured here; not a test of that vendor |

The task_8 mismatch: two of its 37 status-200 responses are not model calls. They are `GET /health`
and `GET /files/images.tar`, sent through the proxy and answered with an HTML page. `scores.json`
agrees: it lists 36 requests for that run, 35 good plus the refused one. Tokens and cost are unaffected.

The report's other external figures (benchmark failure rates, workflow-engine limits) were not
re-checked and are not used.

## Cleaning

- Trace: used the 60 root `*_trace.jsonl` files, not the parquet, to avoid the 22 duplicated rows.
  For the six runs the two agree on every request id, timestamp and cost.
- Trace: no rows dropped, no nulls filled. Tool-call ids are compared on letters and digits only,
  because the harness strips underscores when it sends them back. Two non-model HTTP requests in
  task_8 are typed `other`.
- Experiment: no trial was dropped or rerun, including the slow trial 4.
- Experiment: `experiment.csv` is rebuilt from the logs by `experiment.py analyse`. The Opus 4.6 logs
  were moved into `experiment_logs/opus-4-6_cache-off/`; their rows are unchanged, with four columns
  added. `input_tokens` now means all input tokens, cached or not; for Opus 4.6 that is the same
  number as before.

## WildClaw comparison runs (from the trace)

| run | how it ended | good model calls | tool calls | first request to failing request | cost so far |
|---|---|---|---|---|---|
| task_4_2022_conference_papers | 402 at call 46 | 45 | 60 | 418.4 s | $15.29 |
| task_5_wikipedia_biography | 402 at call 41 | 40 | 40 | 421.0 s | $19.70 |
| task_6_calendar_scheduling | 402 at call 22 | 21 | 25 | 461.3 s | $3.43 |
| task_8_real_image_category | 402 at call 36 | 35 | 35 | 305.9 s | $5.39 |
| task_3_bibtex | request 24 never answered | 23 | 23 | 137.3 s | $2.12 |
| task_8_link_a_pix_color_zh | request 11 never answered | 10 | 10 | 44.8 s | $0.74 |

All **[computed]** from the trace. Reading the last two columns as what a restart would re-spend is an
**[estimate]**.

- These are the only four runs in the dataset that fail mid-run with a 402. Their costs sum to
  $43.81 **[computed]**. They overlapped in time and were refused within 55 s of each other
  **[observed]**, so they drew on one credit balance.
- The other 48 of the 52 responses with status 402 are runs refused on their first request, with
  nothing to resume **[computed]**.
- The last two rows end on a request with no recorded response. The trace does not say why, so
  whether they "failed" is a judgement.

## What would change the chart

1. **A bigger, looser task.** Ten calls with one forced path let the restart repeat the dead run
   exactly. A long agent that searches the web would not. Its restart would vary in cost, and with
   caching on it would stop matching the dead run's cache at the first call that differs.
2. **How soon the recovery starts.** Every recovery here began within seconds. After 5 minutes the
   cache entries are gone: the resume's first call would pay full price for the whole history, and
   the restart would pay about $0.019, not $0.014. A 1-hour cache lifetime exists at a higher write
   price; it was not tested.
3. **Where the kill lands.** Killed after step 6 of 10, half the restart's cost was repeated work.
   Later kills waste more. The kill here is also clean, between two steps. A kill in the middle of a
   model call loses that call's tokens in both recoveries.
4. **Prompt size.** Prompts here are 600 to 1,400 tokens. Caching showed no time effect at that
   size. With prompts of tens of thousands of tokens, as in the WildClaw run, it may.
5. **Where the log lives.** Replay took about 0.4 ms from a local file. A durable-execution service
   adds a network round trip. The 0.1 s of process start-up is already about 280 times the replay
   **[computed]**.
6. **Side effects.** The tools here are safe to repeat. A restart of a real agent repeats its side
   effects too: it would submit twice, write files twice, send messages twice. Resume avoids that
   only for steps whose results are in the log.
7. **Workspace state.** Replay restores the conversation, not files on disk. This task keeps no
   files. In the WildClaw run 26 of the 60 tool calls were shell commands, so a resume there also
   needs the container to have survived or been snapshotted.
8. **Sample size.** Five trials per condition on one day, with one slow spell. The ranges are the
   full spread seen, not confidence intervals.
9. **Cause of failure.** The WildClaw run died of an out-of-credits error. Neither recovery gets
   past that until credits are added. The experiment's kill has no such cause.

## Files

| file | what |
|---|---|
| `resume_vs_restart.html` | the chart and its table view: self-contained, D3 7.9.0 inlined, opens offline |
| `resume_vs_restart.png` | static preview |
| `experiment.csv` | live experiment, one row per process: 55 rows (40 on Opus 5.5, 15 on Opus 4.6) |
| `experiment_steps.csv` | live experiment, one row per step of every process (760 rows) |
| `experiment_logs/` | the raw event logs, one folder per model and cache setting |
| `steps.csv`, `steps.json` | WildClaw step table, six runs, 381 rows |
| `runs_summary.csv` | WildClaw runs, one row each |
| `trace_estimate.csv` | trace-based restart estimates and local replay timings for the WildClaw runs |
| `data_dictionary.md` | column definitions |
| `agent.py`, `experiment.py` | the agent and the experiment driver |
| `etl.py`, `trace_estimate.py`, `build_chart.py`, `chart_template.html`, `run_all.sh` | code to rebuild the rest |

Rerunning `experiment.py run` calls the API again and gives new timings. The numbers above are the
ones in the committed `experiment.csv`.
