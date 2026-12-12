I could not make the GPU memory chart or the peak table: `steps.csv` contains no GPU memory measurement, and I did not invent one.

- **What the file holds (observed):** 381 rows, 29 columns, six runs, no duplicate rows. Each row is a model API call, a tool call, or a gap between them, with times, tokens, cost and HTTP status.
- **What I searched (observed):** no column name and no text cell mentions GPU, VRAM, NVIDIA, CUDA or memory (0 hits in 381 rows). The data dictionary does not mention them either.
- **Why it is absent:** the runs are proxy logs of calls to a hosted model through OpenRouter, so the model ran on the provider's hardware and nothing about it was recorded.
- **Not checked:** I could not fetch the GitHub repository (rate limited), so I cannot rule out GPU data in another file there. The data dictionary lists no such file.

The only output is a short note recording these checks, at `/mnt/session/outputs/notes.md`.

The closest thing the file does have is prompt size per model call (`input_tokens`), which grows step by step within each run and has a per-run peak. It is not GPU memory. If that is what you want, or if you have a file with real GPU readings, tell me and I'll build the one chart and one table from it.