#!/usr/bin/env bash
# Phase 3C experiment chain. Idempotent via --resume-dir when interrupted.
# Does not expand golden set, load-test, or touch production corpus.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$ROOT"
mkdir -p server/eval/results/logs
export PYTHONPATH=server:.
export LANGSMITH_TRACING="${LANGSMITH_TRACING:-false}"
export PYTHONUNBUFFERED=1
PY="${PY:-.venv/bin/python}"

run() {
  local name="$1"; shift
  local ts
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  echo "=== START $name @ $ts ==="
  "$PY" -m server.eval.runners.baseline_runner --run-name "$name" --phase 3C "$@" \
    2>&1 | tee "server/eval/results/logs/${name}_${ts}.log"
  echo "=== DONE $name ==="
}

# 1) Post-3B baseline (gpt-oss-120b, top_k=5, score_thr=0)
run phase3c_baseline_gptoss120b_topk5 \
  --model openai/gpt-oss-120b --rag-top-k 5 --rag-score-threshold 0.0

# 2) Multi-model peers (same retrieval freeze)
run phase3c_bench_gptoss20b_topk5 \
  --model openai/gpt-oss-20b --rag-top-k 5 --rag-score-threshold 0.0

run phase3c_bench_qwen38_topk5 \
  --model qwen/qwen3.8-27b --rag-top-k 5 --rag-score-threshold 0.0

# 3) Reliability: stable regression subset × trials=3
run phase3c_reliability_regression_k3 \
  --model openai/gpt-oss-120b --rag-top-k 5 --rag-score-threshold 0.0 \
  --suite regression \
  --ids eval_007,eval_009,eval_010,eval_015,eval_016,eval_023,eval_024,eval_036 \
  --trials 3

# 4) One-axis optimization: score threshold only (top_k held at 5)
run phase3c_opt_scorethr076_topk5 \
  --model openai/gpt-oss-120b --rag-top-k 5 --rag-score-threshold 0.76
