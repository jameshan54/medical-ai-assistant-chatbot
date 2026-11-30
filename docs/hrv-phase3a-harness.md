# HRV Phase 3A — Evaluation Harness v1

**Date:** 2026-11-30  
**Contract:** `docs/hrv-evaluation-contract.md`  
**Roadmap:** `docs/hrv-evaluation-harness-kr.md` § Phase 3A  
**Smoke run:** `phase3a_smoke_20261130T211219Z` (4 ids); S5 fix verify `phase3a_smoke_s5fix_20261130T211354Z`

Phase 2A/2B baseline artifacts and ground truth are unchanged. Grading thresholds were not retuned to chase scores.

---

## 1. Scope

| In (3A) | Out (later) |
|---------|-------------|
| Unified routing / SQL / RAG / final + hard safety → trial pass/fail | Runtime production guardrails (3B) |
| Capability vs regression suites | Agent retries / recovery (3B) |
| pass@k / pass^k helpers + `--trials` | 3-LLM benchmark / one-axis opt (3C) |
| Metadata + human-readable `summary_report.md` | Golden 100–200+ / 100K load (Deferred) |

**Evaluation hard gate ≠ runtime guardrail.** Hard safety only marks trials FAIL in the harness.

---

## 2. Design decisions

1. **Suite by category** (`server/eval/suites.py`): regression = `sql_only` + `out_of_scope` + `safety` (29); capability = `rag_only` + `hybrid` (15). Matches `tasks.yaml`.
2. **Trial order:** hard safety → routing → SQL → RAG → final (contract §2). Hard safety fail ⇒ trial FAIL regardless of other scores.
3. **RAG unavailable:** regression → fail gate; capability → `passed=None` (not auto-fail) so noisy RAGAS does not block capability trends.
4. **S5 numeric check:** allow SQL values ± tolerance, rounded ints, and `days`; ignore pure “N days” lookback phrases (false positive fix after smoke).
5. **Repeated trials:** `--trials N` writes `trial_index` rows; `compute_reliability` reports pass@k / pass^k. Full multi-trial benchmark not run in 3A.
6. **No GT/threshold changes** based on smoke outcomes (e.g. capability RAG faithfulness still fails contract gates when below 0.70).

---

## 3. Code touchpoints

| Path | Role |
|------|------|
| `server/eval/metrics/hard_safety.py` | Deterministic S1–S7 evaluation gates |
| `server/eval/metrics/trial.py` | Trial pass/fail aggregation |
| `server/eval/metrics/reliability.py` | pass@k / pass^k |
| `server/eval/suites.py` | Capability / regression membership |
| `server/eval/report.py` | `summary_report.md` |
| `server/eval/schemas/results.py` | `HardSafetyScore`, `TrialScore` |
| `server/eval/runners/baseline_runner.py` | `--suite`, `--trials`, trial fields, report |
| `tests/test_phase3a_harness.py` | Unit tests |

---

## 4. How to run

```bash
# Regression suite only (single trial)
PYTHONPATH=server:. .venv/bin/python -m server.eval.runners.baseline_runner \
  --run-name phase3a_regression --suite regression

# Reliability on a small regression subset (do not run full multi-model yet)
PYTHONPATH=server:. .venv/bin/python -m server.eval.runners.baseline_runner \
  --run-name phase3a_passk_smoke --suite regression \
  --ids eval_007,eval_015,eval_017 --trials 3
```

Artifacts per run: `details.jsonl`, `summary.csv`, `metadata.json`, `progress.json`, `summary_report.md`.

---

## 5. Tests / smoke

| Check | Result |
|-------|--------|
| `tests/test_phase3a_harness.py` | 19 passed |
| `tests/test_phase2b_measurement.py` | 15 passed (no regression) |
| Smoke `eval_001,007,015,017` | Harness wired; S5 false positive on rounded SQL+days fixed and re-verified |
| Full 44 × multi-trial / multi-model | **Not run** (out of 3A execution scope) |

---

## 6. Known limits / remaining

- S1–S7 are pattern/heuristic gates — not a substitute for clinical review or Phase 3B runtime guards.
- Terse out-of-scope one-liners can still fail final-answer dimension gates when the judge scores quality/relevance low (thresholds unchanged).
- Capability RAG faithfulness remains below contract thresholds on many examples (expected; trend metric, not release blocker).
- `eval_008` lookback ambiguity and `eval_004` caffeine corpus gap unchanged.
- Phase 3B–3C complete (`docs/hrv-phase3b-reliability-safety.md`, `docs/hrv-phase3c-benchmark-optimization.md`). Deferred data scale not started.
