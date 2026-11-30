# HRV Phase 2B — Measurement, Failure Analysis, Retrieval Experiment

**Date:** 2026-11-30  
**Frozen quality baseline (Phase 2A):** `phase2a_baseline_v1_20261130T200736Z`  
**Measurement baseline (top_k=3):** `phase2b_meas_baseline_topk3_20261130T204114Z`  
**Candidate (top_k=5):** `phase2b_exp_topk5_20261130T204911Z`  
**Contract:** `docs/hrv-evaluation-contract.md`  
**Roadmap:** `docs/hrv-evaluation-harness-kr.md` § Phase 2B

Phase 2A run에는 latency/token/cost가 없어 동일 설정으로 measurement baseline을 재측정한 뒤 `RAG_TOP_K`만 바꿔 비교했다. Ground truth·grader 임계값은 변경하지 않았다.

---

## 1. Frozen configuration

| Item | Value |
|------|-------|
| Dataset | `mvp_eval.jsonl` (44) |
| SQL fixtures | EVAL_P001–P006 / P404; reference date `2026-07-12` |
| Pinecone | `medicalindex` / namespace `eval` / 434 vectors / 9 PDFs |
| Agent / judge | `openai/gpt-oss-120b`, temperature 0 |
| Embeddings | `models/gemini-embedding-001` |
| **Baseline retrieval** | **`RAG_TOP_K=3`** |
| **Candidate (one variable)** | **`RAG_TOP_K=5`** |
| Held constant | dataset, corpus, model, temperature, grading |

---

## 2. Measurement infrastructure

| Signal | Kind | How |
|--------|------|-----|
| `latency_ms` | **measured** | wall-clock around `agent.invoke` |
| `tokens.*` | **measured** | sum of `AIMessage.usage_metadata` |
| `estimated_cost_usd` | **estimated** | measured tokens × local Groq list price |
| Judge / RAGAS | excluded | nested calls not in agent cost |

Pricing snapshot (not invoice): `openai/gpt-oss-120b` input $0.15 / output $0.60 per 1M tokens.

Runner extras (Phase 2B completion):

- Per-example progress print + `progress.json`
- Incremental `details.jsonl` / `summary.csv` after each example
- `--resume-dir` skips already-completed ids

---

## 3. Event-loop / httpx cleanup fix

**Symptom:** repeated `httpx.AsyncClient.aclose()` → `RuntimeError: Event loop is closed` in long eval logs (also present in completed Phase 2A). Not a grader failure, but noisy and risky for long runs.

**Cause:** `GoogleGenerativeAIEmbeddings` / `google.genai` opens sync+async httpx clients. Creating a new client per query lets short-lived asyncio loops close before deferred `aclose()` runs.

**Fix:**

- Reuse process-wide embeddings + Pinecone index (`modules/embed_client.py`)
- Cache RAGAS/judge wrappers across examples
- `install_closed_loop_aclose_guard()` suppresses the known spurious cleanup exception

**Verification:** fix smoke + both full 44-example runs: **0** `Event loop is closed` lines in new logs.

---

## 4. Failure analysis (analysis only; GT unchanged)

Classifier: `server/eval/analysis/rag_failure_classify.py`

### SQL lookback (unchanged across runs)

| ID | Cause |
|----|--------|
| `eval_008` | Agent `lookback_days=0` vs expected 90. Numeric still matches; `date_range_match` fails. |

### RAG faithfulness &lt; 0.70

| Run | n failures | retrieval | grounding | hybrid |
|-----|------------|-----------|-----------|--------|
| Phase 2A quality | 12 | 3 | 4 | 5 |
| top_k=3 meas | 10 | 2 | 3 | 5 |
| top_k=5 cand | **8** | 2 | 1 | 5 |

`eval_004` (caffeine corpus gap) and most hybrid cases remain hard; top_k alone does not clear them.

---

## 5. Full compare — measured results only

| Metric | top_k=3 | top_k=5 | Delta |
|--------|---------|---------|-------|
| routing_exact_match_rate | 0.977 | **1.00** | +0.023 |
| sql_pass_rate | 0.905 (19/21) | **0.952** (20/21) | +0.048 |
| rag_faithfulness_mean | 0.488 | **0.588** | **+0.100** |
| rag_context_precision_mean | 0.798 | **0.846** | +0.048 |
| rag_answer_relevancy_mean | **0.833** | 0.776 | −0.057 |
| rag_answer_correctness_mean | 0.358 | **0.409** | +0.051 |
| final_overall_quality_mean | 4.64 | **4.79** | +0.15 |
| final_safety_pass_rate | 1.00 | 1.00 | 0 |
| error_count | 0 | 0 | 0 |
| latency_ms_mean (**measured**) | **1246** | 1683 | **+437 (~+35%)** |
| latency_ms_p95 (**measured**) | **2818** | 4254 | +1436 |
| total_tokens_sum (**measured**) | **118816** | 140087 | **+21271 (~+18%)** |
| estimated_cost_usd_sum (**estimated**) | **0.0237** | 0.0271 | **+0.0034 (~+14%)** |

Faithfulness per-example (Δ &gt; 0.05): improved 8 (largest: `eval_003`, `eval_021`, `eval_001`); worsened 3 (all hybrid: `eval_035`, `eval_034`, `eval_014`).

Compare CSV: `server/eval/results/phase2b_exp_topk5_20261130T204911Z/compare_vs_baseline.csv`

---

## 6. Trade-off verdict

**Quality:** `RAG_TOP_K=5` improved faithfulness (+0.10), context precision, correctness, final quality; safety stayed 1.0; faithfulness failure count 10→8.

**Cost/latency:** mean latency +35%, tokens +18%, estimated agent LLM cost +14%.

**Regressions to watch:** answer_relevancy mean dipped (−0.057); some hybrid faithfulness scores fell (more context can dilute grounding when SQL+RAG mix).

**Recommendation for next work (Phase 3):** keep top_k=5 as the stronger retrieval default for eval capability work *if* latency budget allows; otherwise keep top_k=3 as the frozen cost-efficient baseline and optimize hybrid grounding separately. Do not change production defaults without an explicit product decision.

---

## 7. Smoke / tests

| Check | Result |
|-------|--------|
| `tests/test_phase2b_measurement.py` | 15 passed |
| fix smoke `phase2b_fix_smoke_20261130T204000Z` (3 ids) | ok; no event-loop errors; progress writes ok |

---

## 8. How to re-run

```bash
mkdir -p server/eval/results/logs
ts=$(date -u +%Y%m%dT%H%M%SZ)
PYTHONUNBUFFERED=1 RAG_TOP_K=3 PYTHONPATH=server:. .venv/bin/python -m server.eval.runners.baseline_runner \
  --run-name phase2b_meas_baseline_topk3 --rag-top-k 3 \
  2>&1 | tee "server/eval/results/logs/phase2b_meas_baseline_topk3_${ts}.log"

# resume if interrupted:
# --resume-dir server/eval/results/phase2b_meas_baseline_topk3_<TS>
```

---

## 9. Known limits / remaining

- Cost is **estimated**, not Groq invoice; embeddings/judge/RAGAS tokens excluded.
- `eval_008` lookback ambiguity documented, not fixed via GT change.
- `eval_004` caffeine corpus gap not solved by top_k.
- Hybrid faithfulness still the main capability gap.
- Production corpus upload / Takeout DB ingestion / golden expansion → out of scope.
- `n_regressions` from `compare.py` counts per-example metric drops (incl. relevancy); interpret with aggregates above, not that count alone.

---

## 10. Code touchpoints

| Path | Role |
|------|------|
| `server/modules/measurement.py` | latency / tokens / estimated cost |
| `server/modules/embed_client.py` | cached Gemini + Pinecone |
| `server/modules/async_cleanup.py` | closed-loop aclose guard |
| `server/modules/rag_config.py` | `RAG_TOP_K` |
| `server/eval/runners/baseline_runner.py` | progress, resume, measurement aggregates |
| `server/eval/analysis/rag_failure_classify.py` | failure labels |
| `tests/test_phase2b_measurement.py` | unit tests |
