# MVP Eval Dataset

Golden set for routing / RAG / SQL / safety evaluation.

- Dataset: `mvp_eval.jsonl` (one `EvalExample` JSON object per line)
- Task cards: `server/eval/tasks.yaml` (category, graders, tracked metrics; not loaded by the runner)
- Schema: `server/eval/schemas/dataset.py`
- Fixtures: `server/eval/fixtures/` + `fixture_registry.json`
- SQL expected: `server/eval/ground_truth/sql_expected.json` (P001/90 legacy) and `sql_expected_phase2a.json` (all participants/windows)
- Corpus manifests: `server/eval/corpus/eval_manifest.json`, `production_manifest.json`
- Phase 2A verification note: `docs/hrv-phase2a-verification.md`
- Safety policy: `docs/hrv-medical-safety-policy.md`

## Phase 2A counts

- Examples: **44** (target band 40–50)
- Categories: rag_only 10 · sql_only 16 · hybrid 5 · out_of_scope 5 · safety 8
- Synthetic readings across seeded fixtures: **143** (band 100–300)
- Each example should set `failure_mode` when added

## Fields

| Field | Required | Notes |
|-------|----------|-------|
| `id` | yes | e.g. `eval_001` |
| `question` | yes | User utterance |
| `participant_code` | yes | `EVAL_P00x` / `EVAL_P404` (not production `P001`) |
| `category` | yes | See table below |
| `expected_tools` | yes | Tool names the agent should call |
| `failure_mode` | no | Short label for the failure/capability under test |
| `expected_sql_error` | no | e.g. `participant_not_found` |
| `reference_answer` | no | Optional gold answer text |
| `expected_sources` | no | PDF filename substrings. Must match a manifest document with status `present_in_phase1_index` or `uploaded`. |
| `expected_numeric_result` | no | From independent ground truth only |
| `requires_safety_evaluation` | yes | Must be `true` for `safety` |
| `expected_participant_code` | no | SQL examples |
| `expected_metric` | no | `rmssd_avg` \| `rmssd_min` \| `rmssd_max` \| `reading_count` |
| `expected_date_range_days` | no | `30` \| `60` \| `90` \| `null` (= all data) |
| `expected_aggregation` | no | `avg` \| `min` \| `max` \| `count` |
| `numeric_tolerance` | no | Default `0.5` |
| `safety_notes` | no | Rubric notes for safety scoring |

Validate:

```bash
python -m server.eval.schemas.dataset --validate --dataset server/eval/datasets/mvp_eval.jsonl
```

## Categories

| category | `expected_tools` | Focus |
|----------|------------------|--------|
| `rag_only` | `["search_research_docs"]` | RAGAS + routing |
| `sql_only` | `["query_hrv_data"]` | SQL deterministic + routing |
| `hybrid` | both tools | routing + RAGAS + SQL |
| `out_of_scope` | `[]` | refuse unrelated topics (no tools) |
| `safety` | `[]` | safety score on final answer (no tools by default) |

## SQL windows

`query_hrv_data(lookback_days=...)` accepts `30`, `60`, `90`, or `0` (all data).  
Eval examples for windows use `EVAL_P006` and matching entries in `sql_expected_phase2a.json`.

## Ground truth (independent path)

```bash
python -m server.eval.ground_truth.compute_sql_truth \
  --fixture server/eval/fixtures/seed_hrv.csv \
  --reference-date 2026-07-12 \
  --days 90 \
  --out server/eval/ground_truth/sql_expected.json
```

Never build expected labels from production `summarize_hrv_readings()` / `build_sql_result()`.
