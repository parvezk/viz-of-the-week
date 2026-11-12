# Data dictionary

Two data sets live here.

- **WildClaw trace tables** (`steps.csv`, `steps.json`, `runs_summary.csv`, `trace_estimate.csv`):
  from [sammshen/wildclaw-opus-traces](https://huggingface.co/datasets/sammshen/wildclaw-opus-traces)
  (MIT), revision `a8f1321c92433992d5e20b2e38537002084c19ec`, the six `*_trace.jsonl` files named in
  `runs_summary.csv`. Built by `etl.py` and `trace_estimate.py`.
- **Live experiment tables** (`experiment.csv`, `experiment_steps.csv`, `experiment_logs/`): runs of
  `agent.py` against the Claude API on 2026-11-12. Built by `experiment.py`. The chart draws the
  `claude-opus-5-5` rows and lists all of them in its table view.

In the trace tables a "step" is one of three things:

| type | what it is | how its times are known |
|---|---|---|
| `model_call` | one `POST /v1/chat/completions` request and its response | observed: the proxy stamped both records |
| `tool_call` | one tool the model asked for in that response | inferred: from the response to the next model request |
| `other` | time before the first model request, or a non-model HTTP request through the proxy | see `timing_basis` |

Tool calls asked for in the same response share one window. The trace cannot split it between them.

## steps.csv (381 rows, one per step, six runs)

| column | type | meaning |
|---|---|---|
| `run` | string | trace file name without `_trace.jsonl` |
| `category`, `task_id` | string | copied from the trace's `task_metadata` |
| `step` | int | 1-based position in the run, ordered by `start_s` |
| `type` | string | `model_call`, `tool_call` or `other` |
| `tool_name` | string | tool the model asked for (`exec`, `web_search`, `web_fetch`, `process`, `read`, `write`, `edit`, `image`); empty unless `type` is `tool_call` |
| `call_index` | int | 1-based number of the model call; on a tool row, the model call that asked for it |
| `start_s`, `end_s` | float, seconds | position on the trace clock (`timestamp_rel_s`). The dataset card does not say what the clock's zero is |
| `duration_s` | float, seconds | `end_s - start_s` |
| `timing_basis` | string | `observed` (both ends stamped by the proxy) or `inferred` (a gap between records) |
| `input_tokens`, `output_tokens` | int | `usage.prompt_tokens`, `usage.completion_tokens` from the response; model calls with status 200 only |
| `cost_usd` | float, US dollars | `usage.cost` as reported by OpenRouter; model calls with status 200 only |
| `status` | string | `ok`; `http_402` (model call refused, out of credits); `no_response` (request recorded, no response in the trace); `tool_error` (the tool's own output has `"status": "error"`). On a tool row `ok` means only that a result came back: a shell command that printed a traceback is still `ok` |
| `http_status` | int | HTTP status of the response; model calls and proxied HTTP requests only |
| `tools_requested` | string | tool names the model call asked for, joined with a vertical bar |
| `n_tools_requested` | int | how many |
| `parallel_group_size`, `parallel_slot` | int | on a tool row: how many tools shared the window, and this one's position among them |
| `tool_reported_ms` | int, milliseconds | `tookMs` from the tool's own output, where it reports one (web_search, web_fetch) |
| `result_chars` | int | length of the tool result as first sent back to the model |
| `cached_tokens` | int | `usage.prompt_tokens_details.cached_tokens`; 0 on every call in these runs |
| `request_chars` | int | length of the model request body as JSON |
| `n_messages` | int | number of messages in the model request |
| `tool_call_id`, `request_id` | string | ids from the trace, for joining back to it |
| `start_utc` | ISO 8601 | `timestamp_utc` of the request record |
| `detail` | string | model call: first 160 characters of the model's text; failed call: the error message; tool call: its main argument; other: a description written by `etl.py` |

Empty cells mean the field does not apply to that step type or was not recorded. The trace records no
tokens or cost for a failed model call.

## steps.json

The same rows, grouped. Top level: `source`, `revision`, `license`, `note`, `runs`. Each entry of `runs`
has the fields of `runs_summary.csv` plus `steps`, a list of the step rows without `run`, `category`
and `task_id`.

## runs_summary.csv (6 rows, one per run, all computed from steps.csv)

| column | meaning |
|---|---|
| `failure_kind` | `http_402_out_of_credits` (last model call answered 402) or `final_request_unanswered` (the trace ends on a request with no response; cause not recorded) |
| `n_steps`, `n_model_calls`, `n_model_calls_ok`, `n_tool_calls`, `n_tool_errors`, `n_other` | row counts by type and status |
| `failed_call_index` | `call_index` of the last model call |
| `first_request_s`, `failure_s` | trace-clock time of the first model request, and of the last record of the run |
| `elapsed_first_request_to_failure_s` | their difference |
| `model_time_s` | summed duration of model calls with status 200 |
| `tool_window_time_s` | summed duration of tool windows, each window counted once |
| `input_tokens`, `output_tokens`, `cached_tokens`, `cost_usd` | sums over model calls with status 200 |
| `tools` | JSON object: tool name to number of calls |
| `failed_request_chars` | `request_chars` of the last model call |
| `failure_message` | error message of the last model call, if any |

## experiment.csv (55 rows, one per process of the live experiment)

Live runs of `agent.py`: 40 processes on `claude-opus-5-5` (5 trials with prompt caching off, 5 with it
on) and 15 on `claude-opus-4-6` (5 trials, caching off). Times and tokens are observed; costs are
tokens × list price (see `notes.md` for the price table).

On Opus 5.5 each trial has four processes per cache setting: a killed run and its resume, and a
second killed run and its restart. On Opus 4.6 each trial has three: one killed run, recovered
both ways.

| column | meaning |
|---|---|
| `model` | model id sent to the API |
| `caching` | `off`, or `on` when every request carried a top-level `cache_control` field |
| `trial` | 1 to 5 within a model and cache setting |
| `run` | `original_stopped`, `resume_from_log` or `restart_from_scratch` |
| `original_for` | on a killed run: which recovery it was killed for (`resume_from_log`, `restart_from_scratch`, or `both` on Opus 4.6); empty on recoveries |
| `run_id` | the id added to the system prompt; a restart shares it with the run it replaces. Empty on Opus 4.6 |
| `order_in_trial` | which pair ran first (1) or second (2) in the trial; on Opus 4.6, 0 for the killed run and 1 or 2 for the recoveries |
| `exit_code` | process exit code: 75 for the deliberate kill, 0 for a finished run |
| `wall_s` | seconds from spawning the process to its exit, timed by the parent |
| `startup_s` | seconds from spawn until the agent's modules were loaded |
| `replay_s` | seconds spent reading the log and rebuilding the conversation; resume only |
| `time_to_stop_point_s` | seconds from spawn until the process holds the state as of the end of step 6. Killed run and restart: when step 6 completed. Resume: when replay ended |
| `time_to_done_s` | seconds from spawn until the final answer was logged; empty for a killed run |
| `model_calls`, `tool_calls` | calls made by this process |
| `api_retries` | API calls that had to be repeated after an error; 0 throughout |
| `input_tokens` | all input tokens of this process: uncached + written to cache + read from cache |
| `uncached_input_tokens` | summed `usage.input_tokens` |
| `cache_write_tokens` | summed `usage.cache_creation_input_tokens` |
| `cache_read_tokens` | summed `usage.cache_read_input_tokens` |
| `output_tokens` | summed `usage.output_tokens` |
| `cost_usd` | computed from the four token counts at list price |
| `redone_model_calls`, `redone_tool_calls`, `redone_input_tokens`, `redone_output_tokens`, `redone_cost_usd` | the part of a restart that repeats steps 1 to 6; zero for the other runs |
| `new_input_tokens`, `new_output_tokens`, `new_cost_usd` | the part spent on steps 7 to 10 |
| `model_time_s`, `tool_time_s` | summed durations of model calls and of tool calls |
| `log_events_replayed`, `log_bytes_replayed` | size of the log a resume read |
| `replayed_state_matches` | True if the hash of the replayed conversation equals the hash logged at step 6 |
| `finished` | True if the process logged a final answer |
| `submitted_total`, `answer_correct` | the total the agent submitted, and whether it equals the true total (3,983) |
| `path_as_designed` | True if the process made the designed number of model calls (6, 10 or 4) |
| `log_file` | the raw event log for this process |

## experiment_steps.csv (760 rows, one per step of every process)

| column | meaning |
|---|---|
| `model`, `caching`, `trial`, `run`, `original_for` | as in `experiment.csv` |
| `step` | 1 to 10: one model call plus the tool call it asked for. Empty for start-up and replay |
| `type` | `model_call`, `tool_call`, `other` (process start-up) or `replay` |
| `name` | tool name, or a label for `other` and `replay` rows |
| `start_s`, `end_s`, `duration_s` | seconds since the process was spawned; all stamped by the agent |
| `input_tokens`, `uncached_input_tokens`, `cache_write_tokens`, `cache_read_tokens`, `output_tokens` | as in `experiment.csv`, for this one model call |
| `cost_usd` | computed at list price; model calls only |
| `status` | `ok` or `error` |
| `attempts` | API attempts for this model call; 1 throughout |
| `tools_requested` | tool the model call asked for |
| `stop_reason` | from the API response |
| `detail` | model call: the model's text, if any; tool call: its input and result |

## experiment_logs/ (one folder per model and cache setting)

`opus-5-5_cache-off/`, `opus-5-5_cache-on/` and `opus-4-6_cache-off/`. Each holds the event logs the
agent wrote, unedited, and `processes.json`, which lists every process with its exit code and wall
time as timed by `experiment.py`.

- Opus 5.5 logs: `trialN_original_for_resume.jsonl`, `trialN_resume.jsonl` (that log plus what the
  resuming process appended), `trialN_original_for_restart.jsonl`, `trialN_restart.jsonl`.
- Opus 4.6 logs: `trialN_original.jsonl`, `trialN_resume.jsonl`, `trialN_restart.jsonl`.

One event per line. Event types: `process_started`, `run_started` (model, cache setting, system
prompt, tools, first message), `model_call_completed` (full response content and usage),
`tool_call_completed`, `step_completed` (with a hash of the conversation), `resumed`, `run_completed`.
Every event carries `t` (Unix time) and `pid`.

## trace_estimate.csv (36 rows: for each WildClaw run, 5 local replay trials and 1 restart estimate)

Not a live experiment. Built by `trace_estimate.py` from the WildClaw traces.

| column | meaning |
|---|---|
| `recovery` | `resume_from_log` or `restart_from_scratch` |
| `trial` | 1 to 5 for resume; empty for restart, which is one estimate, not a repeated measurement |
| `time_s` | resume: seconds to read an event log rebuilt from the trace and rebuild the conversation. Restart: seconds from the first model request to the failing request in the original run |
| `time_label`, `tokens_cost_label` | whether that row's time, and its tokens and cost, are observed, computed or estimated |
| `input_tokens`, `output_tokens`, `cost_usd` | model tokens and dollars the recovery would spend to get back to the point of failure |
| `model_calls_redone`, `tool_calls_redone` | steps the recovery would run again |
| `log_events`, `log_bytes` | size of the rebuilt event log |
| `log_write_s` | seconds to write that log, one append and one fsync per event |
| `state_matches_failed_request` | True if the replayed conversation and tool list equal the recorded failing request exactly |
| `next_call_input_tokens_est`, `next_call_input_cost_usd_est` | estimated input size and input cost of retrying the failed call |
| `next_call_est_backtest_mae_tokens`, `next_call_est_backtest_max_err_tokens` | mean and largest absolute error of that estimator when backtested on the run's own calls |
| `price_in_usd_per_mtok`, `price_out_usd_per_mtok` | price per million tokens, fitted to the run's reported costs |
