# Evaluation SQL fixtures (Phase 2A)

Synthetic fixtures only. Do **not** put personal Takeout exports here.

| File | Participant | Failure mode | Notes |
|------|-------------|--------------|-------|
| `seed_hrv.csv` | `EVAL_P001` | normal_legacy_metrics | Phase 1 baseline (30 rows, coverage/LF/HF) |
| `seed_hrv_p002_sparse.csv` | `EVAL_P002` | sparse_readings | 3 RMSSD-only rows |
| `seed_hrv_p003_empty.csv` | `EVAL_P003` | empty_readings | Header only |
| _(none)_ | `EVAL_P404` | missing_participant | Listed in registry with `seed: false` |
| `seed_hrv_p005_outliers.csv` | `EVAL_P005` | missing_metrics_and_outliers | Null RMSSD + extreme values |
| `seed_hrv_p006_dense90.csv` | `EVAL_P006` | dense_rmssd_only_windows | 90 daily rows for 30/60/90/all |

Registry: `fixture_registry.json`  
Seed all: `python -m server.eval.fixtures.seed_db --all`  
Ground truth: `server/eval/ground_truth/sql_expected_phase2a.json` (independent of production SQL helpers)

Takeout normalization stays local. The export is 14 monthly CSVs (13,755 rows), not one file. Output is gitignored. The SQL check uses in-memory SQLite and does not write the project database.

```bash
python -m server.eval.fixtures.takeout_normalize \
  --source "data/raw/Heart Rate Variability"

python -m server.eval.fixtures.takeout_sql_check \
  --source "data/raw/Heart Rate Variability"
```
