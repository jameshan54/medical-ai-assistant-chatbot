# Phase 2A 검증 메모 (2026-11-30)

이 문서는 실제로 확인한 것만 적는다. 논문 PDF 다운로드, Pinecone 업로드, 프로젝트 DB 변경, 44개 golden example 실행은 하지 않았다.

## 1. SQL과 Takeout

읽기 전용으로 프로젝트 DB의 participant code와 reading 수만 확인했다.

| Code | Readings | 구분 |
|------|----------|------|
| `EVAL_P001` | 30 | Phase 1 fixture와 같은 행 수 |
| `P001` | 8640 | production participant |

`EVAL_P002`–`EVAL_P006`은 아직 DB에 없다. Synthetic fixture 파일은 그대로다. `EVAL_P001` 30행, registry 전체 143행.

`seed_eval_participant()`는 `EVAL_`로 시작하지 않는 code를 거부한다. Takeout SQL 확인은 `TAKEOUT_LOCAL`만 허용한다. 둘 다 단위 테스트로 확인했다.

Takeout은 파일 하나가 아니다. `data/raw/Heart Rate Variability/`의 월별 CSV 14개, 합계 13,755행이다. 헤더는 timestamp, RMSSD, SD, data source다.

로컬 정규화 결과 (`data/processed/takeout_hrv_normalized.csv`, gitignore):

| 항목 | 값 |
|------|-----|
| 파일 | 14 |
| 행 | 13,755 |
| 빈 RMSSD | 0 |
| 중복 timestamp | 0 |
| 기간 | 2025-09-18 – 2026-11-12 |

같은 CSV를 in-memory SQLite에 넣고 `build_sql_result()`와 `compute_sql_truth.py`를 비교했다. reference date는 마지막 기록일인 2026-11-12다.

| Window | Readings | count / avg / min / max |
|--------|----------|-------------------------|
| 30일 | 1,030 | 일치 |
| 60일 | 2,192 | 일치 |
| 90일 | 3,791 | 일치 |
| 전체 | 13,755 | 일치 |

이 확인은 Supabase에 쓰지 않았고 외부로 전송하지 않았다. 13,755행을 production `P001`에 넣는 작업은 남아 있다.

## 2. 현재 RAG 인덱스

`medicalindex`는 370 vectors, dimension 3072, namespace는 `__default__`뿐이다. `eval`과 `production` namespace에는 vector가 없다.

`DIABETES.pdf`는 인덱스에 없다. 실제 source filename 7개:

| Vectors | 논문 | 라이선스 | eval namespace로 다시 올릴 수 있는지 |
|---------|------|----------|--------------------------------------|
| 68 | Shaffer & Ginsberg 2017, PMC5624990 | cc by | 가능 |
| 68 | Laborde, Mosley & Thayer 2017, PMC5316555 | cc by | 가능 |
| 47 | Tobaldini 등 2013, PMC3797399 | cc by | 가능 |
| 32 | Kim 등 2018, PMC5900369 | cc by-nc | 비상업 연구에 한정 |
| 95 | Task Force 1996 standards | 공개 라이선스 없음 | 다시 올리지 않음 |
| 31 | Georgiou 등 2018, DOI 10.2478/folmed-2018-0012 | cc by-nc-nd, OA 아님 | 다시 올리지 않음 |
| 29 | Castaldo 등 2015, DOI 10.1016/j.bspc.2015.02.012 | CC 없음 (Elsevier) | 다시 올리지 않음 |

라이선스 문자열은 2026-11-30 Europe PMC 조회 결과다. Task Force와 Castaldo는 PMC 공개 전문이 확인되지 않았다.

## 3. expected_sources

RAG/hybrid 15개의 `expected_sources`를 위 7개 filename에 맞췄다. 인덱스에 해당 주제가 없는 문항은 빈 목록이다.

| ID | 이유 | 현재 source |
|----|------|-------------|
| eval_002 | diabetes 논문 없음 | 없음 |
| eval_004 | caffeine은 답할 문서가 없음 | 없음 |
| eval_021, eval_034 | recovery 논문 없음 | 없음 |
| eval_022 | exercise 논문 없음 | 없음 |

빈 목록은 제안 논문을 미리 가리키지 않기 위한 것이다. 그 논문이 `eval` namespace에 들어간 뒤에만 source를 바꾼다.

## 4. 권장 evaluation corpus (9편)

이미 인덱스에 있고 재사용 가능한 4편에, 빠져 있는 주제를 메우는 CC BY 5편을 더한다. 5편은 아직 다운로드하지 않았다.

1. Shaffer & Ginsberg 2017, PMC5624990. fundamentals, RMSSD, norms.
2. Laborde 등 2017, PMC5316555. 측정·보고, RMSSD.
3. Tobaldini 등 2013, PMC3797399. sleep.
4. Kim 등 2018, PMC5900369. stress. CC BY-NC.
5. Miller, Sargent & Roach 2022, PMC9412437. wearable와 sleep. Georgiou 대체.
6. Michael, Graham & Davis 2017, PMC5447093. exercise, recovery.
7. Hayano & Yuda 2019, PMC6416928. interpretation pitfalls.
8. Quintana & Heathers 2014, PMC4106423. assessment limitations. Task Force 대체.
9. Benichou 등 2018, PMC5880391. type 2 diabetes. eval_002 공백.

## 5. 권장 production corpus (40편)

전체 목록, PMCID, DOI, 라이선스는 `server/eval/corpus/production_manifest.json`에 있다. 40편 모두 Europe PMC에서 실재와 라이선스를 확인했다. 39편은 `cc by`, Kim 2018만 `cc by-nc`다. production namespace에는 아직 한 편도 없다.

주제 분포: fundamentals/RMSSD, stress, sleep, exercise, recovery, wearable reliability, interpretation limitations. 임상 진료지침은 넣지 않는다. Task Force 1996, Georgiou 2018, Castaldo 2015는 권장 목록에서 뺐다.

## 6. 수집과 업로드

1. PMC 페이지에서 PDF를 받는다. 예: `https://pmc.ncbi.nlm.nih.gov/articles/PMC9412437/`.
2. manifest의 `filename`으로 바꾼다. 예: `Miller_2022_PMC9412437.pdf`.
3. 로컬 폴더에만 둔다. Git에 넣지 않는다.
4. Evaluation 9편은 `POST /upload_pdfs/?namespace=eval`.
5. Production 40편은 `POST /upload_pdfs/?namespace=production`.
6. 업로드 후 manifest `status`를 `uploaded`로 바꾸고, 그때 `expected_sources`를 새 filename에 맞춘다.

업로드는 Gemini embedding과 Pinecone upsert를 호출한다. 대량 업로드 전에 확인이 필요하다. `__default__`의 370 vectors를 `eval`로 복사하면 라이선스가 없는 3편이 따라간다. 복사 대신 PMC PDF를 `eval`에 새로 넣는 쪽이 맞다.

## 7. Phase 2A baseline

44개 example 실행은 하지 않았다. 따라서 routing, SQL correctness, RAGAS, final-answer quality, safety의 Phase 2A 수치는 없다.

실행 전에 필요한 것:

- `eval` namespace에 라이선스가 확인된 corpus가 있어야 한다. 지금 runner는 `EVAL_PINECONE_NAMESPACE=true`로 `eval`을 조회한다. 그 namespace는 비어 있다.
- `EVAL_P002`–`EVAL_P006` seed는 synthetic 데이터지만 Supabase write다.
- 44문 실행은 Groq agent, RAGAS judge, Gemini embedding 비용을 만든다.

Phase 1 baseline `phase1_baseline_v1_20261116T225851Z`는 변경하지 않았다.

## 8. 이후 완료 (같은 날 후속)

1. Synthetic `EVAL_*` seed 완료. production `P001` 유지.
2. Eval corpus 9편 / **434 vectors** 확인. Tobaldini는 중단 후 재시도 시 이미 존재해 중복 업로드하지 않음.
3. Phase 2A baseline 실행: `phase2a_baseline_v1_20261130T200736Z` — 자세한 수치와 failure는 `docs/hrv-phase2a-baseline.md`.
4. 여전히 보류: production 40편 업로드, Takeout DB ingestion.
