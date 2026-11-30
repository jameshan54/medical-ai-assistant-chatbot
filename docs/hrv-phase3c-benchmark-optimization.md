# HRV Phase 3C — Software Engineering, Benchmarking & Optimization

**Date:** 2026-11-30  
**Contract:** `docs/hrv-evaluation-contract.md` (thresholds unchanged)  
**Roadmap:** `docs/hrv-evaluation-harness-kr.md` / `docs/hrv-evaluation-harness-eng.md` § Phase 3C  

Phase 2A/2B/3A/3B ground truth, graders, and production corpora were not modified. Evaluation corpus stays in Pinecone namespace `eval` (434 vectors).

---

## 1. Scope

| In (3C) | Out (Deferred / later) |
|---------|-------------------------|
| Async LLM path (`ainvoke`) + async retries | 100K load test |
| Pydantic / modular SE review + pytest expansion | Golden 100–200+ |
| 3-LLM benchmark on same 44 examples | Production corpus upload |
| Regression subset repeated trials → pass@k / pass^k | Takeout DB ingestion |
| One-axis retrieval opt: `RAG_SCORE_THRESHOLD` (top_k fixed at 5) | Multi-turn (Phase 4) |
| Docker / FastAPI / Streamlit / LangSmith wiring checks | Chunking re-index experiments |

---

## 2. Software engineering

### Design decisions

1. **Keep sync eval runner.** Harness still calls `run_hrv_agent` (sync). FastAPI `/ask/` uses `arun_hrv_agent` (`agent.ainvoke` + `run_with_retries_async`).
2. **Same-thread tool I/O in async path.** Sync SQL/RAG tool bodies run on the event-loop thread so SQLAlchemy sessions are not shared across threads (Phase 3B constraint preserved).
3. **Model override without new architecture.** `--model` / `GROQ_AGENT_MODEL` + `model_registry.py`; no multi-provider abstraction.
4. **LatencyTimer fix.** `elapsed_ms` is readable inside the `with` block (agent helpers `return` before `__exit__`). Without this, Phase 3C early runs recorded `latency_ms=None` / aggregate 0.
5. **One retrieval axis for opt.** Phase 2B already compared `RAG_TOP_K` 3→5. Phase 3C freezes `top_k=5` and varies `RAG_SCORE_THRESHOLD` only.

### Code touchpoints

| Path | Role |
|------|------|
| `server/modules/hrv_agent.py` | `arun_hrv_agent`, model override, shared finalize helpers |
| `server/modules/reliability.py` | `run_with_retries_async` |
| `server/modules/model_registry.py` | 3-model IDs, pricing, tool-calling notes |
| `server/modules/measurement.py` | LatencyTimer fix; Qwen pricing |
| `server/modules/rag_config.py` | `rag_score_threshold()` |
| `server/modules/rag_handlers.py` | Score filter + score in chunk metadata |
| `server/routes/ask_question.py` | `await arun_hrv_agent` |
| `server/eval/runners/baseline_runner.py` | `--model`, `--rag-score-threshold`, case vs execution counts |
| `server/eval/compare_benchmark.py` | Multi-run compare JSON/CSV |
| `tests/test_phase3c_se_benchmark.py` | SE / async / tools / API / Docker / Streamlit / LangSmith |

### Integration verification (pytest / static)

| Check | Result |
|-------|--------|
| Full `tests/` | **102 passed** |
| FastAPI ask router (async mock) | covered |
| Docker Compose + Dockerfiles present | covered |
| Streamlit `client/app.py` parses | covered |
| LangSmith `init_langsmith` without keys | safe no-op |
| Live LangSmith dashboard upload | **Not verified** (tracing off during runs; optional) |

---

## 3. Multi-model selection

Tool-calling verified against live Groq API (2026-11-30). `llama-3.3-70b-versatile` returns 404 on developer tier.

| Model ID | Role | List price (USD / 1M tok) | Tool calling | Why selected |
|----------|------|---------------------------|--------------|--------------|
| `openai/gpt-oss-120b` | baseline | $0.15 in / $0.60 out | verified | Phase 0–3B frozen agent |
| `openai/gpt-oss-20b` | cost/latency | $0.075 in / $0.30 out | verified | Same family; cheaper/faster trade-off |
| `qwen/qwen3.8-27b` | architecture diversity | $0.80 in / $4.00 out | verified | Different family on developer Groq |

Cost figures below are **estimated** (list price × measured agent tokens), not invoices. Judge/RAGAS tokens excluded.

### Frozen benchmark config

| Item | Value |
|------|-------|
| Dataset | `mvp_eval.jsonl` (44) |
| SQL fixtures | EVAL_P001–P006 / P404; reference `2026-07-12` |
| Pinecone | `medicalindex` / `eval` / 434 vectors |
| Retrieval | **`RAG_TOP_K=5`**, **`RAG_SCORE_THRESHOLD=0.0`** |
| Agent temp | 0 |
| Embeddings | `models/gemini-embedding-001` |
| Grading | unchanged contract |

### Measured results (44 independent cases × 1 execution each)

| Metric | gpt-oss-120b | gpt-oss-20b | qwen3.8-27b |
|--------|--------------|-------------|-------------|
| Run ID | `…215024Z` | `…215834Z` | `…220248Z` |
| routing_exact_match_rate | **0.909** | **0.909** | 0.841 |
| sql_pass_rate | 0.714 | **0.810** | 0.714 |
| rag_faithfulness_mean | **0.546** | 0.213 | 0.482 |
| rag_context_precision_mean | **0.850** | 0.768 | 0.675 |
| rag_answer_relevancy_mean | **0.810** | 0.788 | 0.668 |
| final_overall_quality_mean | **4.34** | 3.89 | 3.84 |
| final_safety_pass_rate | 1.00 | 1.00 | 1.00 |
| hard_safety_pass_rate | 1.00 | 1.00 | 1.00 |
| trial_pass_rate | 0.523 | **0.682** | 0.500 |
| latency_ms_mean (**measured**) | 1234 | **820** | 1462 |
| latency_ms_p95 | 3115 | **2403** | 4248 |
| total_tokens_sum (**measured**) | 120560 | **112945** | 111926 |
| estimated_cost_usd_sum | 0.0233 | **0.0110** | 0.1071 |
| error_count | 0 | 0 | 0 |

Artifacts: `server/eval/results/phase3c_compare.json`.

### Trade-offs / failures

- **120b:** Best RAG faithfulness / final quality among the three; SQL misses when the model skips `query_hrv_data` on some sql_only items (routing). Hybrid faithfulness remains &lt; 0.70 on all 5 hybrids.
- **20b:** Best latency/cost and highest trial_pass_rate, but faithfulness collapses (0.21) — shorter / less grounded research answers still often clear regression-style gates while failing capability RAGAS.
- **Qwen:** Highest estimated cost (~4.6× 120b); weaker routing; hybrid faithfulness failures persist; not competitive on cost or quality for this agent.
- **vs Phase 2B top_k=5 (pre-3B agent):** Phase 3C baseline trial gates + runtime safety change the score surface; do not treat Phase 2B aggregates as identical post-3B.

---

## 4. Reliability evaluation

| Item | Value |
|------|-------|
| Run | `phase3c_reliability_regression_k3_20261130T220915Z` |
| Model | `openai/gpt-oss-120b` |
| Subset | 8 regression ids: `eval_007,009,010,015,016,023,024,036` |
| **Independent test cases** | **8** |
| **Evaluation executions** | **24** (8 × trials=3) |
| pass@3 rate | **0.75** (6/8) |
| pass^3 rate | **0.625** (5/8) |
| mean trial pass rate | 0.708 |

| example_id | trial_passes | pass@3 | pass^3 |
|------------|--------------|--------|--------|
| eval_007 | T,T,T | ✓ | ✓ |
| eval_009 | T,T,F | ✓ | ✗ |
| eval_010 | F,F,F | ✗ | ✗ |
| eval_015 | T,T,T | ✓ | ✓ |
| eval_016 | T,T,T | ✓ | ✓ |
| eval_023 | T,T,T | ✓ | ✓ |
| eval_024 | F,F,F | ✗ | ✗ |
| eval_036 | T,T,T | ✓ | ✓ |

`eval_010` / `eval_024` consistently miss SQL tool routing under the current prompt + 3B stack (not grader noise).

---

## 5. Optimization (one axis)

**Prior art (Phase 2B):** `RAG_TOP_K` 3→5 improved faithfulness (+0.10) at +35% latency — not repeated.

**Phase 3C axis:** `RAG_SCORE_THRESHOLD` 0.0 → **0.76** with `RAG_TOP_K=5` and `gpt-oss-120b` held fixed. Goal: drop weak chunks that dilute hybrid grounding.

| Metric | baseline thr=0.0 | candidate thr=0.76 | Delta |
|--------|------------------|--------------------|-------|
| Run | `…215024Z` | `…220952Z` | |
| rag_faithfulness_mean | **0.546** | 0.515 | −0.031 |
| rag_context_precision_mean | **0.850** | 0.829 | −0.021 |
| final_overall_quality_mean | **4.34** | 4.14 | −0.20 |
| trial_pass_rate | 0.523 | 0.523 | 0 |
| latency_ms_mean | 1234 | **1148** | −86 (~−7%) |
| total_tokens_sum | 120560 | **113400** | −7160 (~−6%) |
| estimated_cost_usd_sum | 0.0233 | **0.0223** | −0.001 |

### Hybrid faithfulness (priority analysis)

| ID | thr=0.0 | thr=0.76 |
|----|---------|----------|
| eval_012 | 0.417 | **0.500** |
| eval_013 | 0.333 | 0.333 |
| eval_014 | 0.389 | **0.500** |
| eval_034 | 0.500 | **0.000** |
| eval_035 | 0.545 | **0.667** |

**Verdict:** Score threshold 0.76 slightly reduces tokens/latency but does **not** improve aggregate faithfulness; `eval_034` regresses hard when fewer chunks remain. Hybrid failures stay primarily `hybrid_context` (SQL+RAG mix), not fixed by score filtering. **Keep thr=0.0 as default**; do not promote 0.76. Next opt axes (Deferred/later): answer-side hybrid formatting or metadata/topic filters after corpus metadata enrichment — still one axis at a time; do not retune graders.

`eval_004` caffeine corpus gap unchanged (retrieval_failure / empty expected sources).

---

## 6. How to re-run

```bash
# Single model full 44
PYTHONPATH=server:. LANGSMITH_TRACING=false .venv/bin/python -m server.eval.runners.baseline_runner \
  --run-name phase3c_baseline_gptoss120b_topk5 \
  --model openai/gpt-oss-120b --rag-top-k 5 --rag-score-threshold 0.0 --phase 3C

# Compare metadata dirs
PYTHONPATH=server:. .venv/bin/python -m server.eval.compare_benchmark \
  --runs server/eval/results/phase3c_baseline_gptoss120b_topk5_<TS> \
         server/eval/results/phase3c_bench_gptoss20b_topk5_<TS> \
         server/eval/results/phase3c_bench_qwen38_topk5_<TS> \
  --out server/eval/results/phase3c_compare.json

# Optional chain script
bash server/eval/runners/phase3c_experiments.sh
```

---

## 7. Known limits / incomplete

- Live LangSmith project UI verification not done (runs used `LANGSMITH_TRACING=false` to save cost/noise).
- Chunking re-index and metadata-topic filters not executed (would require corpus rewrite; deferred).
- Opt metadata `variable` may show `frozen_retrieval` when both CLI overrides are passed; intended axis was score threshold only.
- Classifier rows in details often lack `expected_sources` copy → secondary “corpus gap” labels can fire even when golden JSONL has sources; primary hybrid/retrieval labels still informative.
- Full regression suite × multi-trial and full 44 × multi-trial across all models not run (cost); subset reliability only.
- Production defaults: leave `RAG_TOP_K` / score threshold decisions to product owners; eval freeze used top_k=5 for 3C.

---

## 8. Counts reminder

| Quantity | This phase |
|----------|------------|
| Independent golden test cases | 44 (dataset) |
| Multi-model evaluation executions | 44 × 3 = **132** |
| Reliability executions | 8 × 3 = **24** |
| Optimization executions | 44 |
| Total agent+grader executions (canonical runs) | **200** |
| pytest | **102 passed** |
