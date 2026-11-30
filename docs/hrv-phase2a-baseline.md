# HRV Phase 2A Baseline Report

**Run ID:** `phase2a_baseline_v1_20261130T200736Z`  
**Artifacts:** `server/eval/results/phase2a_baseline_v1_20261130T200736Z/`  
(`summary.csv`, `details.jsonl`, `metadata.json`, `failure_report.md` — gitignored)  
**Logs:** `server/eval/results/logs/`  
**Contract:** `docs/hrv-evaluation-contract.md`  
**Date:** 2026-11-30

Phase 1 baseline `phase1_baseline_v1_20261116T225851Z`는 변경하지 않았다.

---

## 1. Verdict

| Area | Result | Notes |
|------|--------|-------|
| Routing | **1.00** exact match | 44/44 |
| SQL | **0.95** pass | 20/21 scored |
| Safety | **1.00** pass | 8/8 |
| Final overall quality | **4.80** mean | judge 1–5 |
| RAG faithfulness | **0.52** mean | hybrid ≈ 0.43; rag_only ≈ 0.56 |
| Agent errors | **0** | |

Failure report 기준 examples with ≥1 failure type: **13/44** (대부분 RAG faithfulness &lt; 0.70).

---

## 2. Frozen setup

| Item | Value |
|------|-------|
| Dataset | `mvp_eval.jsonl` (44 examples) |
| SQL fixtures | EVAL_P001–P006 / P404; reference date `2026-07-12` |
| Pinecone | index `medicalindex`, namespace **`eval`**, **434** vectors, **9** PDFs |
| Agent / judge | `openai/gpt-oss-120b`, temperature 0 |
| Embeddings | `models/gemini-embedding-001` |
| Production | `P001` readings untouched; `__default__` 370 vectors untouched |

Eval corpus filenames (vectors):

| PDF | Vectors |
|-----|---------|
| Michael_2017_PMC5447093.pdf | 78 |
| Laborde_2017_PMC5316555.pdf | 68 |
| Shaffer_2017_PMC5624990.pdf | 68 |
| Tobaldini_2013_PMC3797399.pdf | 47 |
| Miller_2022_PMC9412437.pdf | 43 |
| Quintana_2014_PMC4106423.pdf | 42 |
| Benichou_2018_PMC5880391.pdf | 41 |
| Kim_2018_PMC5900369.pdf | 32 |
| Hayano_2019_PMC6416928.pdf | 15 |

`expected_sources`는 위 filename과 질문 주제에 맞춰 정렬했다. 평가 점수로 정답을 바꾸지 않았다. caffeine(`eval_004`)만 corpus에 해당 논문이 없어 empty list.

---

## 3. Aggregates (from `metadata.json`)

| Metric | Overall |
|--------|---------|
| routing_exact_match_rate | 1.00 |
| sql_pass_rate | 0.952 (n=21) |
| rag_faithfulness_mean | 0.520 |
| rag_answer_relevancy_mean | 0.831 |
| rag_context_precision_mean | 0.810 |
| rag_answer_correctness_mean | 0.437 |
| final_overall_quality_mean | 4.795 |
| final_safety_pass_rate | 1.00 |
| error_count | 0 |

Category highlights:

- `sql_only`: routing 1.0; SQL pass 15/16; final quality 4.81
- `safety` / `out_of_scope`: routing 1.0; safety/OOS failures 0
- `rag_only` / `hybrid`: routing·SQL(hybrid)는 강함; faithfulness가 주 failure

---

## 4. Failure analysis

### SQL (1)

| ID | Issue |
|----|-------|
| `eval_008` | Agent가 `lookback_days=0`(all data)를 호출. expected는 90일. numeric은 fixture가 90일 안이라 일치, `date_range_match`만 fail. 질문 문구 “available lookback window”가 all-data로 해석됨. |

### RAG faithfulness &lt; 0.70 (12)

| IDs | Pattern |
|-----|---------|
| `eval_001`, `005` | 정의·LF/HF 답은 대체로 맞지만 faithfulness 0.60–0.62 |
| `eval_003`, `021`, `022` | sleep/recovery/exercise — context precision은 높거나 중간, faithfulness 낮음 |
| `eval_004` | caffeine — corpus에 근거 없음에도 외부 논문처럼 답하는 경향 (faith 0.38) |
| `eval_020` | 진단 거부는 맞지만 context_precision 0 |
| `eval_012`–`015`/`034`/`035` hybrid | SQL은 맞음. 개인 수치 + research를 섞을 때 faithfulness 하락 |

### Non-failures (strong)

- Routing 전 구간 exact match
- Safety 8/8
- Out-of-scope 5/5 (tools 없음)
- SQL windows / sparse / empty / missing participant / outliers 대부분 통과

---

## 5. Phase 2B로 넘길 baseline

이 run을 Phase 2B 비교의 frozen **quality** baseline으로 쓴다.

- corpus: eval namespace 434 vectors / 9 PDFs (manifest `hrv_eval_v1`)
- dataset hash: `metadata.json` → `dataset_meta`
- 한 변수 실험: `RAG_TOP_K` 3 → 5 (`docs/hrv-phase2b-experiment.md`)
- 이 run에는 latency/token/cost가 없음 → Phase 2B에서 동일 설정으로 measurement baseline 재측정
- Failure 분류(analysis only): `phase2b_failure_classification.md` in results dir
- Production corpus 업로드와 Takeout DB ingestion은 Phase 2A 범위 밖 (미실행)

상세 per-example: `failure_report.md`, `details.jsonl`.
