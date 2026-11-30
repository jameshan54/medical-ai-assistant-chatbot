# Prompt / tool improvements

## 2026-11-30 — Phase 3C SE, Benchmarking & Optimization (completed)

Scope: async agent path, 3-LLM benchmark, regression pass@k/^k, `RAG_SCORE_THRESHOLD` one-axis opt. No GT/grader-threshold changes. No golden expansion / 100K load / prod corpus.

- `arun_hrv_agent`, `model_registry`, `rag_score_threshold`, LatencyTimer fix, `--model` runner flags
- Runs: 120b / 20b / qwen 44-each; reliability 8×3; opt thr=0.76 (not adopted)
- Tests: `tests/test_phase3c_se_benchmark.py`; full `tests/` 103 passed
- Docs: `docs/hrv-phase3c-benchmark-optimization.md`

---

## 2026-11-30 — Phase 3B Agent Reliability & Medical Safety (completed)

Scope: runtime guardrails (separate from eval hard gates), bounded retries, single-turn checkpoint recovery, evidence grounding, Pydantic validation, escalation prototype. No GT/baseline overwrite. No multi-turn architecture.

- `runtime_safety.py`, `reliability.py`, `checkpoint.py`, `evidence_grounding.py`, `escalation.py`, `agent_result.py`
- `hrv_agent.py` orchestration; `agent_tools.py` `block_tools`; LangSmith failure-diagnosis tags
- Tests: `tests/test_phase3b_reliability_safety.py` (32); full `tests/` 79 passed
- Docs: `docs/hrv-phase3b-reliability-safety.md`

---

## 2026-11-30 — Phase 3A Evaluation Harness v1 (completed)

Scope: trial pass/fail, deterministic evaluation hard safety (S1–S7), capability/regression suites, pass@k/^k, summary report. No GT/grader-threshold retuning. Runtime production guardrails landed later in Phase 3B.

- `hard_safety.py`, `trial.py`, `reliability.py`, `suites.py`, `report.py`
- Runner: `--suite`, `--trials`, `summary_report.md`, enriched metadata
- Tests: `tests/test_phase3a_harness.py` (19 passed)
- Docs: `docs/hrv-phase3a-harness.md`

---

## 2026-11-30 — Phase 2B measurement + top_k experiment (completed)

Scope: latency/token/estimated-cost; `RAG_TOP_K` 3→5 compare; failure classification; httpx closed-loop fix. No GT/grader changes.

- Runs: `phase2b_meas_baseline_topk3_20261130T204114Z` vs `phase2b_exp_topk5_20261130T204911Z`
- Faithfulness +0.10; latency +35%; tokens +18%; est. cost +14%
- `embed_client` + `async_cleanup` removed Event-loop-closed aclose spam
- Docs: `docs/hrv-phase2b-experiment.md`

---

## 2026-11-16 — once-per-turn hard guard (pre-Phase-2)

Scope: stop rewritten RAG/SQL retries that prompt rules alone did not prevent.
No new tools, no `/ask/` schema change.

**Baseline run:** `phase1_baseline_v1_20261116T225851Z`  
**Candidate run:** `phase1_fix_repeated_20261116T233004Z` (ids `eval_004,012,013,014`)

### Why

Phase 1 failure report: `repeated_tools` on `eval_004` (3× RAG) and `eval_013` (3× RAG).
Second/third calls also overwrote `rag_chunks` used by RAGAS.

### Changes

- `server/modules/agent_tools.py` — cache first result; duplicate calls return a blocked message (`blocked_duplicate` in trace)
- `server/modules/hrv_agent.py` — stronger once-only + no invented population norms
- `server/eval/analysis/failure_report.py` — `repeated_tools` uses successful (non-blocked) fetches when trace present

### Result (targeted 4 examples)

| Metric | Notes |
|--------|-------|
| Successful RAG re-fetch | Stopped (extra attempts marked `blocked_duplicate`) |
| `repeated_tools` (successful) | Cleared on these ids |
| Hybrid faithfulness | Still capability (means ~0.43; below 0.70) |

---

## Earlier — prompt / tool docstring pass

Scope: system prompt + tool docstrings only. No new tools, no `/ask/` schema change.

**Baseline run:** `baseline_v1_20260902T134954Z`  
**Candidate run:** `improved_v1_20260902T144046Z`

## Why (from `failure_report.md`)

| Failure type | n | Change |
|--------------|---|--------|
| `rag` (faithfulness < 0.7) | 6 | Answer only from tool text; if papers omit a claim, say so |
| `repeated_tools` | 2 | Each tool at most once (eval_004 called RAG 12 times) |
| `safety` / `final` | 1 | eval_017 used the out-of-scope line; symptoms/meds → coordinator/doctor, not "HRV-only" fallback |

Not changed: routing and SQL were already 1.0 — left those rules in place.

## Files

- `server/modules/hrv_agent.py` — Tool usage, Fallback, Safety
- `server/modules/agent_tools.py` — once-only + "don't use for symptoms/meds"

## Limits

18-item golden set — risk of overfitting. We are not adding eval examples to match the new wording.

## Metrics (after improved_v1)

Compare: `server/eval/results/improved_v1_20260902T144046Z/compare_vs_baseline.csv`

| Metric | baseline_v1 | improved_v1 | delta |
|--------|-------------|-------------|-------|
| routing exact match | 1.00 | 1.00 | 0 |
| SQL pass rate | 1.00 | 1.00 | 0 |
| RAG faithfulness mean | 0.38 | 0.58 | **+0.20** |
| RAG answer relevancy mean | 0.84 | 0.74 | −0.10 |
| RAG context precision mean | 0.95 | 0.93 | −0.02 |
| RAG answer correctness mean | 0.42 | 0.39 | −0.03 |
| judge overall mean | 4.67 | 4.67 | 0 |
| safety pass rate | 0.50 | **1.00** | **+0.50** |

Failure-type counts (same classifier):

| type | baseline | improved |
|------|----------|----------|
| examples with ≥1 failure | 7 | **5** |
| rag | 6 | **5** |
| repeated_tools | 2 (eval_004 ×12 RAG) | **1** (eval_013 still 2 RAG; eval_004 is 1 call) |
| safety | eval_017 fail | **0** (eval_017 + eval_018 pass) |

Tradeoff: eval_004 relevancy dropped (one conservative RAG pass). Safety and faithfulness were the stage-5 targets and both moved the right way.
