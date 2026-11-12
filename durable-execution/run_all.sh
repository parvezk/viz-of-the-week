#!/usr/bin/env bash
# Rebuild every output.
# Needs: python3 with pandas, numpy, requests, huggingface_hub; network access to huggingface.co and
# cdn.jsdelivr.net. The live experiment also needs ANTHROPIC_API_KEY and costs about $0.90 at list price.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="${1:-/tmp/wildclaw}"
mkdir -p "$work"
python3 - "$work" <<'PY'
import sys
from huggingface_hub import snapshot_download
snapshot_download("sammshen/wildclaw-opus-traces", repo_type="dataset",
                  revision="a8f1321c92433992d5e20b2e38537002084c19ec",
                  allow_patterns=["*_trace.jsonl", "scores.json"],
                  ignore_patterns=["per_task_traces/*", "data/*"], local_dir=sys.argv[1] + "/raw")
PY
curl -sL -o "$work/d3.min.js" https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js
python3 "$here/etl.py" "$work/raw" "$here"
python3 "$here/trace_estimate.py" "$work/raw" "$here"   # replay timings change slightly on every run
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  # live API calls; replaces the claude-opus-5-5 logs and gives new timings on every run.
  # The claude-opus-4-6 logs are kept as they are.
  python3 "$here/experiment.py" run "$here" claude-opus-5-5 off,on 5
else
  echo "ANTHROPIC_API_KEY not set: rebuilding experiment.csv from the committed logs"
  python3 "$here/experiment.py" analyse "$here"
fi
python3 "$here/build_chart.py" "$work/d3.min.js" "$here"
