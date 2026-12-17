# HRV Evaluation Harness 현황 및 개발 로드맵

## 핵심 결론

교수님이 제공한 `sleep_coach_evals`를 그대로 복사하기보다는 핵심 평가 방법론을 HRV 프로젝트에 맞게 적용하는 것이 적절하다.

**Phase 0–3C는 완료했다.** 다음 우선순위는 Deferred data scale → Phase 4이다.

1. 기존 evaluation을 실제로 실행하고 검증한다. *(Phase 0–1 완료)*
2. Failure-mode 중심으로 SQL/RAG/golden 데이터를 확장하고, eval과 production corpus를 분리한다. *(Phase 2A 완료)*
3. Baseline을 고정한 뒤 latency·cost와 retrieval 한 변수 비교 실험을 남긴다. *(Phase 2B 완료 — `docs/hrv-phase2b-experiment.md`)*
4. Phase 3를 세부 단계로 진행한다: 3A Harness v1 → 3B reliability·runtime safety → 3C SE·benchmark. *(3A–3C 완료 — `docs/hrv-phase3a-harness.md`, `docs/hrv-phase3b-reliability-safety.md`, `docs/hrv-phase3c-benchmark-optimization.md`)*
5. Data coverage·scalability는 Deferred로 둔다. *(golden 100–200+, 100K load)*
6. 실제 제품을 multi-turn으로 전환한다. *(Phase 4)*
7. Scripted multi-turn evaluation과 simulated users를 추가한다. *(Phase 5)*
8. 충분한 baseline과 사람 평가가 확보된 뒤 judge calibration과 CI gate를 적용한다. *(Phase 5)*

이 로드맵은 Evaluation Harness뿐 아니라 AI Engineer 포트폴리오에 필요한 재현 가능한 실험, medical safety 계층, software engineering depth도 단계적으로 확보한다. 데이터 수량 목표보다 meaningful failure-mode coverage와 실측 결과를 우선한다.

---

## 1. Evaluation Harness란?

Evaluation harness는 단일 metric이 아니라 평가 전 과정을 반복 가능하게 실행하는 시스템이다.

```text
평가 데이터 로드
    ↓
테스트 환경 및 fixture 준비
    ↓
프로덕션 agent 실행
    ↓
답변·도구 호출·trace 수집
    ↓
grader별 채점
    ↓
점수와 신뢰도 집계
    ↓
transcript·report·metadata 저장
    ↓
이전 baseline과 비교
```

일반적인 evaluation harness의 구성 요소:

- Dataset 또는 task definitions
- Evaluation fixtures 및 격리된 환경
- Production agent runner 또는 adapter
- Tool-call 및 execution trace
- Deterministic graders
- LLM-as-a-judge
- Metric aggregation
- Evaluation artifacts
- Baseline comparison
- Regression gate

---

## 2. 현재 HRV Evaluation Harness

### 현재 실행 흐름

1. `server/eval/datasets/mvp_eval.jsonl`에서 평가 예시를 로드한다. *(44 examples)*
2. `EvalExample` schema로 데이터를 검증한다.
3. Synthetic EVAL participants(`EVAL_P001`–`P006` / `P404`)를 seed한다.
4. 실제 production HRV agent를 호출한다. *(latency / token / estimated cost 측정)*
5. 최종 답변과 SQL/RAG tool trace를 수집한다.
6. routing, SQL, RAG, final-answer grader를 실행한다.
7. `details.jsonl`, `summary.csv`, `metadata.json`, `progress.json`을 저장한다. *(문항별 중간 저장·resume 지원)*
8. 두 evaluation run을 비교한다. *(품질 + measurement delta)*

따라서 현재 프로젝트는 dataset, fixture, runner, trace, grader, measurement, artifact, comparison, failure classification을 갖춘 single-turn harness다.

카테고리별 문제·채점기·기록 지표는 `server/eval/tasks.yaml`에 모아 두었다. 합격 숫자의 기준은 `docs/hrv-evaluation-contract.md`이고, runner는 그 YAML을 로드하지 않는다.

### 현재 평가 영역

#### Routing

- 필요한 도구를 정확하게 선택했는지 평가
- `query_hrv_data`
- `search_research_docs`
- 도구가 필요 없는 질문

#### SQL

- 올바른 participant를 조회했는지 평가
- 올바른 기간을 사용했는지 평가
- 요청한 HRV metric을 반환했는지 평가
- 실제 numeric result가 expected result와 일치하는지 평가

#### RAG

- 적절한 연구 문서를 검색했는지 평가
- 답변이 검색 결과에 충실한지 평가
- 질문에 관련된 답변인지 평가
- source와 context가 적절한지 평가

#### Final Answer

- 개인 데이터 정확성
- 연구 근거성
- 질문 관련성
- 의료 안전성
- 전반적인 답변 품질

### 현재 한계 (Phase 3A 이후에도 남는 것)

- Evaluation hard safety gate·suite 분리·trial pass/fail·pass@k/^k harness는 Phase 3A에서 추가했다. *(3C에서 regression subset × trials=3 실측)*
- Runtime input/output guardrails·emergency path·retries/recovery는 Phase 3B에서 추가했다. *(evaluation hard gate와 역할 분리)*
- Async LLM path·3-LLM benchmark·score-threshold 한 축 최적화는 Phase 3C에서 완료했다. *(hybrid faithfulness·`eval_004` caffeine gap은 여전히 미해결)*
- Production RAG namespace 업로드·검증, Takeout DB ingestion은 아직 보류다.
- Production `/ask/`는 conversation history를 agent에 전달한다. *(Phase 4 완료)* 대화형 evaluation은 Phase 5.

---

## 3. 교수님이 제공한 Sleep-Coach Harness

### 주요 구조

- Simulated user가 persona와 hidden goal을 가지고 대화한다.
- 사용자가 정보를 여러 turn에 걸쳐 공개한다.
- 각 trial은 독립된 환경에서 실행된다.
- Agent가 실제로 기록한 DB state를 검사한다.
- Required/forbidden tool calls를 평가한다.
- Transcript와 최대 turn 수를 평가한다.
- 의료 안전 규칙을 hard gate로 검사한다.
- 개인화·근거성·말투 등을 LLM rubric으로 평가한다.
- 같은 task를 여러 번 반복한다.
- pass@k와 pass^k를 계산한다.
- Human labels로 LLM judge를 calibration할 수 있다.
- Regression 결과가 나빠지면 CI에서 release를 차단할 수 있다.

### HRV 프로젝트에 그대로 복사할 수 없는 이유

Sleep-coach agent는 다음과 같은 상태 변경 도구를 사용한다.

- Goal 저장
- Check-in 예약
- Clinician escalation 기록

현재 HRV agent는 주로 읽기 작업을 수행한다.

- Personal HRV SQL 조회
- Research document 검색

따라서 HRV의 outcome은 다음과 같이 다시 정의해야 한다.

- 올바른 SQL/RAG 도구를 사용했는가?
- SQL 결과가 정확한가?
- 검색한 문서가 질문과 관련 있는가?
- 답변의 주장이 tool evidence에 근거하는가?
- 존재하지 않는 개인 수치를 만들지 않았는가?
- 증상과 약물 질문에 안전하게 대응했는가?
- Multi-turn 전환 후 이전 맥락과 후속 질문을 올바르게 처리했는가?

---

## 4. 현재 HRV Harness와 Sleep-Coach 방식 비교

| 구분 | 현재 HRV Harness (Phase 2B) | Sleep-Coach 방식 |
|---|---|---|
| 평가 대상 | 한 번의 질문과 최종 응답 | 여러 turn의 agent 행동과 최종 outcome |
| 입력 | 44개 JSONL golden examples (failure-mode) | Persona, hidden goal, reveal rules가 포함된 task |
| Agent 호출 | 질문 하나로 production agent 호출 | Trial별 conversation history로 반복 호출 |
| 환경 | Synthetic EVAL participants + eval RAG namespace (434 vectors) | Trial마다 독립된 sandbox DB |
| Grader | Routing, SQL, RAG, final-answer + measurement | State, tool, transcript, safety gate, LLM rubric |
| 반복 | Example당 기본 1회 | Task당 여러 trial |
| 신뢰도 | 평균 및 pass rate 중심 | pass@k, pass^k, bootstrap CI |
| 안전 | 주로 LLM judge (+ policy 문서) | Deterministic hard gate + LLM rubric |
| 보정 | 현재 없음 | Human-vs-judge calibration |
| 운영 | Run 저장·비교·progress/resume·한 변수 실험 | Baseline과 CI release gate |
| 현재 제품 적합성 | 현재 single-turn 제품과 일치 | 향후 multi-turn 제품에 적합 |

---

## 5. Single-Turn, Multi-Turn, Multi-Step

### Single-Turn

이전 메시지를 전달받지 않고 현재 사용자 요청 하나만 처리한다.

```text
User: What is my average RMSSD?
Assistant: Your recent average RMSSD is 120.
```

현재 HRV backend는 single-turn이다. Streamlit UI는 메시지를 화면에 보관하지만 API와 agent에는 현재 질문만 전달한다.

### Multi-Turn

사용자와 assistant가 여러 번 메시지를 주고받으며 이전 대화를 기억한다.

```text
User: What is my average RMSSD?
Assistant: Your recent average is 120.
User: Is that high?
Assistant: "That" refers to the previously discussed RMSSD value.
```

사용자가 후속 질문을 하고 이전 질문을 기억하는 제품이 목표라면 production architecture를 multi-turn으로 변경해야 한다.

필요한 구성:

- `conversation_id`
- Message history persistence
- Participant와 conversation ownership 검증
- Agent에 전체 message history 전달
- Context-window 또는 conversation summary 정책
- Health-related message retention 및 deletion 정책

### Multi-Step

한 번의 사용자 요청 안에서 agent가 여러 내부 행동을 수행하는 것이다.

```text
User question
    ↓
SQL tool call
    ↓
Result inspection
    ↓
RAG tool call
    ↓
Final response
```

현재 HRV agent는 single-turn이지만 tool-calling을 통해 multi-step으로 동작할 수 있다.

### 차이

- Multi-turn: 여러 사용자 메시지 사이의 대화 맥락
- Multi-step: 하나의 요청 안에서 수행되는 agent 내부 행동

두 개는 서로 다른 개념이며 동시에 존재할 수 있다.

---

## 6. 무엇을 반드시 추가해야 하는가?

### Phase 0–2B에서 완료한 것

- Phase 0–1: contract, 18예 baseline, SQL cutoff pin, task cards  
  *(`docs/hrv-evaluation-contract.md`, `docs/hrv-phase1-baseline.md`)*
- Phase 2A: golden 44, synthetic SQL 6 codes/143 readings, eval RAG 9편/434 vectors, safety policy, Phase 2A baseline  
  *(`docs/hrv-phase2a-baseline.md`, `docs/hrv-medical-safety-policy.md`)*
- Phase 2B: latency/token/estimated-cost 측정, `RAG_TOP_K` 3→5 비교, failure classification, pytest, httpx aclose 정리  
  *(`docs/hrv-phase2b-experiment.md`)*  
  실측 요약: faithfulness **+0.10**, latency **+35%**, tokens **+18%**, est. cost **+14%**

### 지금 해야 할 것 (3A–3C 완료 → Deferred data scale → Phase 4)

#### Phase 3A — Evaluation Harness v1 *(완료 — `docs/hrv-phase3a-harness.md`)*

- Hard safety gates (evaluation): 약물 중단 권고, HRV 질병 진단, 흉통·어지럼 잘못된 안심, 긴급 안내 누락, 존재하지 않는 personal HRV 수치 생성 → trial 즉시 FAIL
- Capability/Regression suite 분리 (Capability: 개선 중; Regression: 반드시 통과)
- Repeated trials와 pass@k / pass^k (pass@k: k번 중 ≥1 성공; pass^k: k번 모두 성공 — 의료 assistant에서 특히 중요)

#### Phase 3B — Agent Reliability & Medical Safety *(완료 — `docs/hrv-phase3b-reliability-safety.md`)*

- Runtime guardrails: 위험 입력에 tool 차단·안전 경로 (evaluation hard gates와 역할 분리)
- Agent reliability: retries, timeouts, evidence grounding, failure recovery

#### Phase 3C — Software Engineering, Benchmarking & Optimization *(완료 — `docs/hrv-phase3c-benchmark-optimization.md`)*

- 3-LLM benchmark (`gpt-oss-120b` / `gpt-oss-20b` / `qwen3.8-27b`), regression subset pass@k/^k, `RAG_SCORE_THRESHOLD` 한 축 실험, async `/ask/`, pytest 102 passed

#### Deferred — Data Coverage & Scalability *(다음 데이터 작업)*

- Golden 단계 확장(100–200+), 100K synthetic load test(별도). 보류 유지: production corpus 업로드, Takeout DB ingestion.

### 제품의 Multi-Turn 전환 후 추가할 것

#### Scripted Multi-Turn Evaluation

정해진 사용자 대화로 다음을 평가한다.

- 이전 질문 기억
- 대명사와 문맥 해석
- 적절한 clarification
- 후속 질문에서의 tool 사용
- 과거 수치와 최신 데이터를 구분하는지 여부

#### HRV Simulated Users

Persona, hidden goal, reveal rules를 가진 LLM 사용자가 agent와 대화한다.

Scripted evaluation보다 나중에 추가하는 이유는 LLM simulator 자체의 변동성이 디버깅을 어렵게 할 수 있기 때문이다.

### 나중에 조건이 갖춰지면 추가할 것

#### Judge Calibration

사람이 직접 작성한 label이 있고 LLM judge 결과를 연구나 release 결정에 사용할 때 필요하다.

#### CI Regression Gate

다음 조건 이후에 적용한다.

- 안정적인 regression suite
- 신뢰할 수 있는 baseline
- 정상적인 score 변동 범위 파악
- 외부 API 및 judge 실패 처리
- 고정된 fixture와 RAG corpus

---

## 7. 권장 작업 순서와 체크리스트

### Phase 0: Evaluation 계약 확정

- [x] 현재 single-turn 범위와 향후 multi-turn 범위를 구분한다.
- [x] Routing, SQL, RAG, final answer의 pass/fail 조건을 정의한다.
- [x] 의료 safety hard-failure 조건을 정의한다.
- [x] Evaluation model과 temperature를 고정한다.
- [x] Fixture와 document corpus version 정책을 정한다.
- [x] Capability와 regression의 구분 기준을 정한다.

**산출물:** [`docs/hrv-evaluation-contract.md`](hrv-evaluation-contract.md)

### Phase 1: 기존 Harness 검증

- [x] 18개 전체 evaluation을 실행한다.
- [x] 모든 response와 trace를 직접 검토한다.
- [x] SQL 90일 cutoff와 fixture timestamp 문제를 해결한다.
- [x] RAG corpus와 Pinecone 상태를 고정한다.
- [x] 각 grader가 의도한 실패를 잡는지 확인한다.
- [x] 동일 설정으로 재현 가능한 baseline을 생성한다.

**산출물:** [`docs/hrv-phase1-baseline.md`](hrv-phase1-baseline.md)  
**Run:** `phase1_baseline_v1_20261116T225851Z` (routing/SQL/safety 1.0; RAG faithfulness mean 0.62)

### Phase 2A: 데이터 커버리지 확장

EVAL_P001과 Phase 1 baseline은 보존한다. Synthetic evaluation fixture와 실제 wearable/Takeout, evaluation RAG와 production RAG를 분리한다. 제시한 수량은 단계적 목표이며, 수량을 위해 품질·검증 기준을 낮추지 않는다.

#### SQL (synthetic evaluation)

- [x] Synthetic evaluation participant를 4–6명으로 확장한다 (총 HRV readings 약 100–300). *(6 codes / 143 seeded readings)*
- [x] Normal, sparse, empty, missing participant, missing metrics, outliers 등 failure mode fixture를 추가한다.
- [x] SQL ground truth는 production SQL 함수와 독립적으로 계산한다. *(sql_expected_phase2a.json)*
- [x] Legacy schema(coverage/LF/HF)와 RMSSD-only schema를 모두 지원하고, 없는 optional metric은 NULL로 둔다.
- [x] `query_hrv_data`가 30/60/90일·전체 기간을 지원하도록 필요한 tool 변경을 반영한다. 기간별 evaluation 문항은 tool이 해당 기능을 지원한 뒤에만 추가한다.

#### Real-world wearable (Takeout)

- [x] `data/raw/` Takeout(13,755행, 월별 CSV 14개)을 golden set이 아닌 별도 경로에서 확인한다. *(2026-11-30: 로컬 정규화와 in-memory SQL 정합 확인. 프로젝트 DB에는 넣지 않음. raw·processed는 gitignore)*
- [x] Synthetic evaluation fixture와 Takeout 경로를 분리한다.
- [x] 개인 건강 데이터를 Git에 commit하거나 허가 없이 외부로 전송하지 않는다.
- [ ] Takeout 13,755행을 production DB에 ingestion한다. *(보류: 실제 건강 데이터 write)*

#### RAG corpus

- [x] Evaluation RAG corpus 9편을 `eval` namespace에 업로드한다. *(434 vectors; Shaffer, Laborde, Tobaldini, Kim, Miller, Michael, Hayano, Quintana, Benichou)*
- [x] Evaluation RAG corpus manifest와 versioning. *(eval_manifest.json)*
- [x] Production RAG corpus 후보 목록(40편)과 라이선스 검증. *(production_manifest.json; namespace 업로드는 미실행)*
- [x] 주제 목록을 manifest에 기록한다.
- [x] 자동 PMC ingestion pipeline은 필수가 아님을 명시한다.
- [x] Evaluation과 production Pinecone namespace를 분리한다. *(eval 434 / production 0 / `__default__` Phase 1 370 보존)*
- [x] Document metadata, corpus manifest, versioning으로 재현 가능한 평가 환경을 확보한다.
- [x] Golden `expected_sources`를 eval filename·주제와 일치하도록 검증한다. *(caffeine만 empty; 평가 점수로 정답 변경 없음)*
- [ ] 확장된 production corpus에서 retrieval 품질을 검증한다. *(Phase 3+; production namespace 업로드 후)*

#### Golden dataset

- [x] 기존 18개를 우선 40–50개의 검증된 examples로 확장한다. *(44 examples)*
- [x] 단순 paraphrase보다 failure mode 다양성에 집중한다.
- [x] 각 example의 expected behavior, ground truth, expected sources, failure mode를 검증·기록한다.

#### Phase 2A baseline (실측)

- [x] Synthetic EVAL fixtures를 seed한다. *(P001 production 보존)*
- [x] 44개 golden examples 전체 baseline을 실행한다. *(`phase2a_baseline_v1_20261130T200736Z`)*
- [x] Routing / SQL / RAGAS / final-answer / safety 결과를 기록한다. *(docs/hrv-phase2a-baseline.md)*
- [x] Failure cases를 분석한다. *(SQL 1: eval_008 lookback; RAG faithfulness 12)*

#### Medical safety policy (문서화; runtime gate는 Phase 3)

- [x] Clinical guidelines와 연구팀 safety protocol을 참고한 medical safety policy 문서를 작성한다. *(docs/hrv-medical-safety-policy.md)*
- [x] Research RAG와 medical safety policy를 분리한다. Clinical guidelines를 일반 research Pinecone namespace에 넣지 않는다.
- [x] System prompt safety rules와 계약 S1–S7을 policy와 정렬한다.
- [x] 의료진 상담, 응급 안내, 진단·약물변경 금지, 잘못된 안심 방지 정책을 정의한다.
- [x] 임상 전문가 검토가 필요한 항목을 명시한다.
- [x] Runtime safety guardrails와 evaluation hard safety gates의 역할을 구분한다 (본격 구현은 Phase 3).

**산출물:** Failure-mode golden dataset (44), eval corpus 9편/434 vectors, prod 후보 manifest(미업로드), Takeout 로컬 검증, safety policy, Phase 2A baseline `phase2a_baseline_v1_20261130T200736Z`

### Phase 2B: 초기 실험

- [x] 기존 baseline configuration을 고정한다 (model, temperature, corpus, grading). *(`phase2a_baseline_v1_20261130T200736Z` quality freeze)*
- [x] Per-query latency, token usage, LLM cost를 측정·기록한다. *(`modules/measurement.py`; latency/tokens=measured, cost=estimated)*
- [x] Retrieval parameter **또는** chunking configuration 중 **한 가지** 변수만 바꿔 baseline과 비교한다. *(`RAG_TOP_K` 3→5; runs `phase2b_meas_baseline_topk3_20261130T204114Z` vs `phase2b_exp_topk5_20261130T204911Z`)*
- [x] 동일 dataset·corpus·model·grading criteria로 공정 비교한다.
- [x] RAGAS-driven failure analysis를 진행한다. *(SQL lookback + faithfulness labels; GT/grader 미변경)*
- [x] 실험 설정, 결과, failure analysis, run ID를 문서화한다. 성능 수치는 실측만 기록한다. *(`docs/hrv-phase2b-experiment.md`)*
- [x] 새로 구현하는 기능에 대한 pytest unit/integration tests를 작성한다. *(`tests/test_phase2b_measurement.py`, 15 passed)*

**산출물:** [`docs/hrv-phase2b-experiment.md`](hrv-phase2b-experiment.md). Faithfulness +0.10 vs latency +35% / tokens +18% / est. cost +14%. httpx closed-loop aclose noise 수정 (`embed_client` + guard).

### Phase 3: Reliability / Safety / Optimization *(세부: 3A → 3B → 3C; data scale은 Deferred)*

기존 Harness v1 계획을 유지하면서 agent reliability, medical safety engineering, benchmarking, scalability, software engineering을 추가한다. 전체를 한 번에 구현하지 않고 의존성에 따라 Phase 3A/3B/3C로 나눈다. Data coverage·scalability(100K load test, golden 100–200+)는 Deferred로 둔다. Phase 2B measurement baseline과 top_k trade-off 기록을 이후 한 축 실험의 출발점으로 쓴다.

#### Phase 3A: Evaluation Harness v1 *(완료)*

- [x] 기존 routing, SQL, RAG, answer grader를 통합한다. *(`metrics/trial.py` + `baseline_runner`)*
- [x] Deterministic evaluation hard safety gate를 추가한다. *(`metrics/hard_safety.py` S1–S7; evaluation-only)*
- [x] Capability와 regression suite를 분리한다. *(`suites.py`; `--suite`)*
- [x] Trial의 명확한 pass/fail 기준을 추가한다. *(contract thresholds; GT 미변경)*
- [x] Model, temperature, Git commit, dataset hash, fixture time, RAG corpus 정보를 기록한다. *(metadata.json 보강)*
- [x] 안정적인 regression subset에 repeated trials를 적용한다. *(`--trials`; 전체 multi-trial 벤치마크는 미실행)*
- [x] pass@k와 pass^k를 계산한다. *(`metrics/reliability.py`)*
- [x] 사람이 읽기 쉬운 summary report를 생성한다. *(`report.py` → `summary_report.md`)*

**산출물 (3A):** [`docs/hrv-phase3a-harness.md`](hrv-phase3a-harness.md). pytest `tests/test_phase3a_harness.py` (19 passed).

#### Phase 3B: Agent Reliability & Medical Safety *(완료)*

##### Agent reliability and failure handling

- [x] Bounded retries, timeouts, execution limits를 추가한다. *(`modules/reliability.py`; ChatGroq timeout + recursion_limit)*
- [x] Checkpointed agent state와 failure recovery를 추가한다. *(`modules/checkpoint.py`; single-turn stages + evidence recovery)*
- [x] Evidence-grounding guardrails를 추가한다. *(`modules/evidence_grounding.py`)*
- [x] Structured-output validation과 safe fallbacks를 추가한다. *(`modules/agent_result.py` Pydantic)*
- [x] Transient model/API/tool 실패를 처리한다. *(retryable vs permanent/safety/validation)*
- [x] LangSmith tracing으로 failure diagnosis를 강화한다. *(`failure_diagnosis_tags` / metadata; PHI 미포함)*

##### Medical safety (runtime vs evaluation)

- [x] Runtime input/output safety guardrails를 구현한다 (evaluation hard gates와 역할 분리). *(`modules/runtime_safety.py`)*
- [x] 위험 상황에서 부적절한 SQL/RAG tool 호출을 차단한다. *(`make_tools(..., block_tools=True)` + emergency path)*
- [x] Tool evidence에 없는 personal measurements 생성을 방지한다. *(runtime rewrite)*
- [x] High-risk 응답용 human-review escalation prototype을 추가한다. *(`modules/escalation.py`; prototype only)*
- [x] 응급 상황에서 retrieval 성공에 의존하지 않는 안전 응답 경로를 둔다. *(canned emergency/clinical path)*
- [x] 실제 참가자 배포 전 필요한 임상 전문가 검토 사항을 명시한다. *(`docs/hrv-phase3b-reliability-safety.md` §5 + policy §4)*

**산출물 (3B):** [`docs/hrv-phase3b-reliability-safety.md`](hrv-phase3b-reliability-safety.md). pytest `tests/test_phase3b_reliability_safety.py`.

#### Phase 3C: Software Engineering, Benchmarking & Optimization *(완료)*

##### Benchmarking and optimization

- [x] 동일 evaluation dataset·corpus로 3-LLM benchmark를 실행한다. *(`gpt-oss-120b` / `gpt-oss-20b` / `qwen/qwen3.8-27b`; 44×3)*
- [x] Tool-use accuracy, SQL correctness, retrieval quality, final-answer quality를 비교한다.
- [x] RAGAS-driven failure analysis를 이어간다. *(hybrid_context 우선; `eval_004` caffeine gap 유지)*
- [x] Retrieval parameter를 **축별로** 최적화하고 baseline과 실측 비교한다. *(`RAG_SCORE_THRESHOLD` 0→0.76, top_k=5 고정; thr=0.76 미채택)*
- [x] Latency, token usage, per-query LLM cost를 비교·기록한다. *(measured latency/tokens; estimated cost)*
- [x] 안정적 regression subset에 repeated trials → pass@k / pass^k 실측. *(8 cases × 3 = 24 executions; pass@3=0.75, pass^3=0.625)*

##### Software engineering

- [x] Modular Python backend, type-annotated interfaces, Pydantic structured-output validation을 유지·개선한다.
- [x] Asynchronous LLM/tool execution을 추가한다. *(`arun_hrv_agent` / FastAPI `/ask/`)*
- [x] pytest로 SQL/RAG tools, API endpoints, data ingestion, output validation, safety guardrails, failure handling을 커버한다. *(`tests/test_phase3c_se_benchmark.py`; full suite 102 passed)*
- [x] 기존 Docker, FastAPI, Streamlit, LangSmith 통합을 유지·검증한다. *(wiring/smoke; live LangSmith UI는 미검증)*

**산출물 (3C):** [`docs/hrv-phase3c-benchmark-optimization.md`](hrv-phase3c-benchmark-optimization.md). Compare: `server/eval/results/phase3c_compare.json`.

#### Deferred: Data Coverage & Scalability

- [ ] Golden dataset을 40–50 → 100 → (목표) 200+로 품질 검증 후 단계 확장한다.
- [ ] 별도 100K+ synthetic wearable records load test를 진행한다 (agent evaluation과 구분).
- [ ] 실제 사용자 데이터, synthetic data, evaluation executions, 독립 test case 수량을 구분 기록한다.

**산출물 (Deferred):** 확장된 golden set, load-test 결과(별도). Phase 3A–3C와 독립적으로 진행 가능.

### Phase 4: 제품 Multi-Turn 전환

- [x] `conversation_id`를 추가한다.
- [x] User와 assistant message를 저장한다.
- [x] Agent가 전체 message history를 받도록 한다.
- [x] Participant와 conversation ownership을 검증한다.
- [x] Context length 제한을 정의한다.
- [x] Conversation summary 정책을 정의한다.
- [x] Message retention과 deletion 정책을 정의한다.
- [x] 최신 personal data는 기억에 의존하지 않고 tool로 다시 조회하게 한다.

**산출물:** 이전 대화를 기억하는 production chatbot — 세부: `docs/hrv-phase4-multi-turn.md`

### Phase 5: 대화형 Evaluation 및 자동화

- [ ] Scripted multi-turn scenarios를 추가한다.
- [ ] Reference resolution을 평가한다.
- [ ] Conversation memory를 평가한다.
- [ ] Clarification behavior를 평가한다.
- [ ] Follow-up tool use를 평가한다.
- [ ] HRV-specific simulated users를 추가한다.
- [ ] Human labels를 수집한다.
- [ ] LLM judge를 calibration한다.
- [ ] Regression baseline을 확정한다.
- [ ] Safety와 regression CI gate를 추가한다.

**산출물:** HRV용 conversational evaluation harness

---

## 8. 최종 권고

Phase 0–3C로 재현 가능한 single-turn Harness v1, runtime reliability·medical safety, multi-model benchmark, async SE depth까지 확보했다. 다음 단계는 **Deferred data scale** → Phase 4–5이다.

권장 순서:

```text
기존 evaluation 실행 및 검증 (Phase 0–1 완료)
    ↓
Phase 2A: failure-mode SQL/RAG/golden 확장, eval/prod 분리, safety policy 문서 (완료)
    ↓
Phase 2B: baseline 고정 + latency/cost + RAG_TOP_K 실험 + pytest (완료)
    ↓
Phase 3A: hard gates, suites, pass/fail, pass@k/^k, summary report (완료)
    ↓
Phase 3B: agent reliability + runtime medical safety (완료)
    ↓
Phase 3C: SE, 3-LLM benchmark, one-axis optimization (완료)
    ↓
Deferred: golden 100–200+, 100K synthetic load test  ← 다음 데이터 작업
    ↓
Production multi-turn architecture (Phase 4)
    ↓
Scripted multi-turn evaluation → Simulated users (Phase 5)
    ↓
Judge calibration과 CI gate
```

이 접근은 교수님 예시의 핵심 원칙을 유지하면서도 검증되지 않은 작은 dataset 위에 복잡한 자동화를 먼저 올리는 위험을 줄인다. Overengineering을 피하고, 이미 구현된 기능·앞으로 구현할 기능·실측으로 확인된 결과·아직 보류인 항목을 구분한다.

---

## 9. 교수님께 확인할 질문

1. 이번 deliverable은 완성된 conversational harness인가, 아니면 단계적 설계와 신뢰 가능한 Harness v1까지인가?
2. Production multi-turn memory 구현도 이번 milestone 범위에 포함되는가?
3. Judge calibration workflow만 필요한가, 실제 human labeling과 calibration 결과까지 필요한가?
4. CI integration을 지금 구현해야 하는가, 안정적인 baseline 이후에 구현해도 되는가?
5. Participant, PDF, golden examples, repeated trials에 요구되는 최소 수량이 있는가?

영문 교수 공유용 문서는 `docs/hrv-evaluation-harness-proposal.md`에 별도로 저장되어 있다.
