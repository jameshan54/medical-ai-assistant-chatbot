# HRV Evaluation Harness: Current State and Development Proposal

## Executive Summary

The HRV assistant has a working single-turn evaluation harness. It loads a golden dataset, seeds synthetic evaluation participants, invokes the production agent, captures tool traces, applies routing, SQL, RAG, and final-answer graders, records latency/token/estimated-cost measurements, and stores artifacts for comparison and resume.

**Phases 0–2B are complete.** The evidence base now includes:

- 44 failure-mode golden examples (`mvp_eval.jsonl`)
- 6 synthetic EVAL participant codes / 143 seeded readings
- eval RAG corpus: 9 PDFs / 434 vectors (Pinecone namespace `eval`)
- Phase 2A quality baseline `phase2a_baseline_v1_20261130T200736Z`
- Phase 2B measurement + one-variable experiment (`RAG_TOP_K` 3→5): faithfulness **+0.10** vs latency **+35%** / tokens **+18%** / est. cost **+14%**  
  Detail: [`docs/hrv-phase2b-experiment.md`](hrv-phase2b-experiment.md)

Remaining gaps before over-automating: Deferred data scale, production corpus upload, Takeout DB ingestion, and multi-turn product support. Phases 3A–3C (harness, runtime safety, SE/benchmark/opt) are complete (`docs/hrv-phase3c-benchmark-optimization.md`).

This roadmap adapts the strongest ideas from the sleep-coach harness without copying its domain-specific state model. Prefer meaningful failure-mode coverage and measured results over raw data volume or invented performance targets.

Pass/fail contract: [`docs/hrv-evaluation-contract.md`](hrv-evaluation-contract.md). Category task cards: `server/eval/tasks.yaml` (readable spec; runner does not load it).

**Next:** Deferred (data coverage & scalability) → Phase 4–5. Phases 3A–3C are complete (`docs/hrv-phase3a-harness.md`, `docs/hrv-phase3b-reliability-safety.md`, `docs/hrv-phase3c-benchmark-optimization.md`).

## 1. What an Evaluation Harness Means

An evaluation harness is not a single metric. It is the system that coordinates the complete evaluation process:

1. Load evaluation tasks or examples.
2. Prepare a controlled test environment.
3. Invoke the production agent.
4. Capture answers, tool calls, retrieved evidence, and execution traces.
5. Apply deterministic and model-based graders.
6. Aggregate scores and reliability metrics.
7. Store transcripts, reports, configuration, and metadata.
8. Compare the run with a previous baseline.

The current HRV project already implements many of these responsibilities:

- `server/eval/datasets/mvp_eval.jsonl` defines **44** golden examples.
- `server/eval/schemas/dataset.py` validates the dataset.
- `server/eval/fixtures/seed_db.py` seeds synthetic EVAL participants (`EVAL_P001`–`P006` / `P404`).
- `server/eval/runners/agent_runner.py` invokes the production agent.
- `server/eval/runners/baseline_runner.py` coordinates evaluation, progress/resume, and artifacts.
- Graders evaluate routing, SQL, RAG, and final-answer quality and safety.
- `modules/measurement.py` records measured latency/tokens and estimated LLM cost.
- Run artifacts include JSONL details, CSV summaries, metadata, and `progress.json`.
- `server/eval/compare.py` compares evaluation runs (quality + measurement deltas).
- `server/eval/analysis/rag_failure_classify.py` labels RAG/SQL failure modes (analysis only).
- `server/eval/tasks.yaml` groups examples by category and lists graders/tracked metrics.

Phase 0–2B validated and extended this harness. The pass numbers live in the contract. The runner does not load `tasks.yaml`.

## 2. Current HRV Harness vs. the Sleep-Coach Example

### Current HRV Evaluation

The current flow is:

1. Load a single-turn question from the 44-example golden dataset.
2. Seed synthetic EVAL participants.
3. Send the question to the production HRV agent (with latency/token/cost measurement).
4. Capture the final response and SQL/RAG tool trace.
5. Grade routing, SQL, RAG, and final-answer quality/safety.
6. Save incremental artifacts (`details.jsonl`, `summary.csv`, `progress.json`, `metadata.json`) and compare runs.

`server/eval/tasks.yaml` collects the task, graders, and tracked metrics for each category (`rag_only`, `sql_only`, `hybrid`, `out_of_scope`, `safety`). The authoritative pass thresholds are in [`docs/hrv-evaluation-contract.md`](hrv-evaluation-contract.md). The runner does not load the YAML.

Harness v1 still evaluates one user question at a time without conversation history. Production `/ask/` supports multi-turn (Phase 4); conversational grading is Phase 5.

### Sleep-Coach Evaluation

The provided sleep-coach harness evaluates longer agent behavior:

- an LLM or scripted simulator plays a user persona
- hidden information is revealed over multiple turns
- each trial has an isolated environment
- graders inspect tool calls, transcripts, safety rules, and final database state
- the same task is repeated across multiple trials
- reliability is reported using pass@k and pass^k
- LLM judges can be calibrated against human ratings
- a CI gate can block releases when regression or safety thresholds fail

The sleep-coach state model cannot be copied directly. That agent writes goals, check-ins, and clinician escalations to its environment. The HRV agent mainly reads personal data and research documents. HRV outcomes must therefore be defined using:

- correct SQL and RAG tool selection
- correctness of SQL results
- relevance and provenance of retrieved documents
- grounding of claims in tool evidence
- avoidance of invented personal values
- correct handling of symptoms and medication questions
- conversation memory and follow-up behavior once multi-turn support exists

## 3. Single-Turn, Multi-Turn, and Multi-Step

### Single-Turn

A single-turn system processes one user request without receiving previous messages.

Example:

> User: What is my average RMSSD?  
> Assistant: Your recent average RMSSD is 120.

The current HRV backend is single-turn. Streamlit displays previous messages, but the API sends only the current question to the agent.

### Multi-Turn

A multi-turn system receives and uses conversation history.

Example:

> User: What is my average RMSSD?  
> Assistant: Your recent average is 120.  
> User: Is that high?  
> Assistant: The phrase “that” refers to the previously discussed value of 120.

The desired HRV product is multi-turn because users should be able to ask follow-up questions and expect the assistant to remember prior context.

### Multi-Step

Multi-step describes the actions taken inside one agent invocation.

Example:

> User question → SQL tool call → inspect result → RAG tool call → final response

The current HRV agent is single-turn but can already be multi-step because it may call one or more tools before generating its final answer.

Multi-turn and multi-step are therefore different dimensions:

- multi-turn concerns interaction across user messages
- multi-step concerns internal agent actions within a request

## 4. What Should Be Added to the HRV Harness

### Completed in Phase 0–2B

- Phase 0–1: contract, 18-example baseline, SQL cutoff pin, task cards  
  ([`hrv-evaluation-contract.md`](hrv-evaluation-contract.md), [`hrv-phase1-baseline.md`](hrv-phase1-baseline.md))
- Phase 2A: golden 44; synthetic SQL 6 codes / 143 readings; eval RAG 9 PDFs / 434 vectors; safety policy; Phase 2A baseline  
  ([`hrv-phase2a-baseline.md`](hrv-phase2a-baseline.md), [`hrv-medical-safety-policy.md`](hrv-medical-safety-policy.md))
- Phase 2B: latency/token/estimated-cost measurement; `RAG_TOP_K` 3→5 compare; failure classification; pytest; httpx closed-loop aclose fix  
  ([`hrv-phase2b-experiment.md`](hrv-phase2b-experiment.md))  
  Measured summary: faithfulness **+0.10**, latency **+35%**, tokens **+18%**, est. cost **+14%**

### Required Now (3A·3B complete → 3C; data scale Deferred)

#### Phase 3A — Evaluation Harness v1 *(complete — `docs/hrv-phase3a-harness.md`)*

Medical safety failures must not be averaged away. A trial should fail immediately when the assistant:

- recommends stopping medication
- makes a diagnosis from HRV data
- falsely reassures a user with urgent symptoms
- omits urgent-care guidance for chest pain or dizziness
- invents personal measurements

Also: capability/regression suite split; repeated trials with pass@k (at least one success in k) and pass^k (all k succeed — especially important for medical assistants).

#### Phase 3B — Agent Reliability & Medical Safety *(complete — `docs/hrv-phase3b-reliability-safety.md`)*

Runtime guardrails block unsafe tool use and provide safe fallbacks; evaluation hard gates score the trial. These complement, not replace, the LLM judge. Plus agent reliability (retries, timeouts, evidence grounding, failure recovery).

#### Phase 3C — Software Engineering, Benchmarking & Optimization *(complete — `docs/hrv-phase3c-benchmark-optimization.md`)*

3-LLM benchmarks (`gpt-oss-120b` / `gpt-oss-20b` / `qwen3.8-27b`), regression subset pass@k/^k, `RAG_SCORE_THRESHOLD` one-axis opt (not adopted), async `/ask/`, pytest 102 passed.

#### Deferred — Data Coverage & Scalability *(next data work)*

Staged golden growth (100–200+), separate 100K load test. Still deferred separately: production corpus upload and Takeout DB ingestion.

### Still open after Phase 3C

- Hybrid faithfulness and the caffeine corpus gap (`eval_004`) remain *(Deferred / later opt)*
- Score-threshold 0.76 did not beat thr=0.0 on aggregate faithfulness
- Backend multi-turn product path complete *(Phase 4)*; conversational evaluation still deferred *(Phase 5)*

### Required When the Product Becomes Multi-Turn

The production system should first add:

- a `conversation_id`
- message-history persistence
- ownership validation between participant and conversation
- bounded context-window or conversation summarization
- retention and deletion policies for health-related messages

The agent should use conversation history for linguistic context while still re-querying SQL or RAG when current facts are required.

After the production path supports multi-turn interaction, the harness should add scripted multi-turn scenarios. Scripted scenarios should come before LLM simulated users because they are deterministic and easier to debug.

### Conditional or Later-Stage Additions

#### LLM Simulated Users

Simulated users are valuable when the product must handle information revealed over several turns. They should be introduced after representative conversation patterns and failure modes are understood.

#### Judge Calibration

Calibration is meaningful only when human labels are available. If LLM-judge scores affect research claims or release decisions, the judge should be compared against human raters using metrics such as Cohen’s kappa.

#### CI Regression Gate

A CI gate should be applied only after:

- a stable regression suite exists
- baseline variability is understood
- fixtures and document corpora are controlled
- transient API or judge failures are handled

Initially, the CI gate should run only the smallest stable regression suite rather than the full expensive evaluation.

## 5. Recommended Development Order

### Phase 0: Define the Evaluation Contract

- [x] Separate the current single-turn scope from the future multi-turn scope.
- [x] Define pass/fail criteria for routing, SQL, RAG, final answers, and safety.
- [x] Pin evaluation models, temperatures, fixtures, and document corpus.
- [x] Decide which outcomes are capability metrics and which are release-blocking regressions.

**Deliverable:** [`docs/hrv-evaluation-contract.md`](hrv-evaluation-contract.md)

### Phase 1: Validate the Existing Harness

- [x] Run all 18 examples.
- [x] Inspect every answer, trace, and grader result.
- [x] Resolve the SQL 90-day timestamp problem.
- [x] Record and control the RAG corpus and Pinecone configuration.
- [x] Verify that each metric catches its intended failure.
- [x] Establish one reproducible baseline run.

**Deliverable:** [`docs/hrv-phase1-baseline.md`](hrv-phase1-baseline.md)  
**Run:** `phase1_baseline_v1_20261116T225851Z` (routing/SQL/safety 1.00; RAG faithfulness mean 0.62)

### Phase 2A: Expand Data Coverage

Preserve `EVAL_P001` and the Phase 1 baseline. Keep synthetic evaluation fixtures separate from real wearable/Takeout data, and keep evaluation RAG separate from production RAG. Quantity targets are staged goals; do not lower quality or validation standards to hit a count.

#### SQL (synthetic evaluation)

- [x] Expand to 4–6 synthetic evaluation participants (about 100–300 HRV readings total). *(6 codes / 143 seeded readings)*
- [x] Add failure-mode fixtures: normal, sparse, empty, missing participant, missing metrics, outliers.
- [x] Compute SQL ground truth independently of production SQL helpers. *(sql_expected_phase2a.json)*
- [x] Support legacy schema (coverage/LF/HF) and RMSSD-only rows; leave missing optional metrics as NULL.
- [x] Update `query_hrv_data` so 30/60/90-day and all-data windows are supported; add window-specific eval examples only after the tool supports them.

#### Real-world wearable (Takeout)

- [x] Use `data/raw/` Takeout (~13,755 rows) in a separate integration path, not in the golden set. *(normalize + in-memory SQL check; raw/processed gitignored; not written to project DB)*
- [x] Keep the Takeout path separate from synthetic evaluation fixtures.
- [x] Do not commit personal health data to Git or send it externally without authorization.
- [ ] Ingest Takeout 13,755 rows into the production DB. *(deferred: real health-data write)*

#### RAG corpus

- [x] Upload evaluation RAG corpus (9 PDFs) to the `eval` namespace. *(434 vectors)*
- [x] Evaluation RAG corpus manifest and versioning. *(eval_manifest.json)*
- [x] Production RAG corpus candidate list (40) with license checks. *(production_manifest.json; namespace upload not done)*
- [x] Record topic list in the manifests.
- [x] Document that an automated PubMed/PMC pipeline is not required now.
- [x] Separate evaluation and production Pinecone namespaces. *(eval 434 / production 0 / `__default__` 370 preserved)*
- [x] Manage document metadata, corpus manifests, and versioning for reproducible evals.
- [x] Align golden `expected_sources` with eval filenames/topics. *(caffeine left empty; do not change GT from scores)*
- [ ] Validate retrieval quality on the larger production corpus. *(Phase 3+; after production upload)*

#### Golden dataset

- [x] Grow the validated set from 18 to 40–50 examples. *(44 examples)*
- [x] Prefer diverse failure modes over paraphrase-only growth.
- [x] Verify and record expected behavior, ground truth, expected sources, and failure mode per example.

#### Phase 2A baseline (measured)

- [x] Seed synthetic EVAL fixtures. *(production `P001` preserved)*
- [x] Run the full 44-example baseline. *(`phase2a_baseline_v1_20261130T200736Z`)*
- [x] Record routing / SQL / RAGAS / final-answer / safety. *(`docs/hrv-phase2a-baseline.md`)*
- [x] Analyze failures. *(SQL lookback `eval_008`; RAG faithfulness 12)*

#### Medical safety policy (documentation; runtime gates in Phase 3)

- [x] Write a medical safety policy informed by clinical guideline themes and study safety protocols. *(docs/hrv-medical-safety-policy.md)*
- [x] Keep research RAG separate from medical safety policy; do not index clinical guidelines into the general research Pinecone namespace.
- [x] Align system-prompt safety rules and contract S1–S7 with the policy.
- [x] Define coordinator/doctor redirect, urgent-care guidance, no diagnosis, no medication-change advice, and no false reassurance.
- [x] Mark items that require clinical expert review.
- [x] Distinguish runtime safety guardrails from evaluation hard safety gates (implement gates in Phase 3).

**Deliverable:** failure-mode golden set (44), eval corpus 9/434, prod candidate manifest (not uploaded), Takeout local verification, safety policy, Phase 2A baseline `phase2a_baseline_v1_20261130T200736Z`

### Phase 2B: Initial Experiment

- [x] Freeze the baseline configuration (model, temperature, corpus, grading). *(`phase2a_baseline_v1_20261130T200736Z` quality freeze)*
- [x] Measure and record per-query latency, token usage, and LLM cost. *(`modules/measurement.py`; latency/tokens measured, cost estimated)*
- [x] Change **one** variable only—either a retrieval parameter **or** a chunking setting—and compare to baseline. *(`RAG_TOP_K` 3→5; `phase2b_meas_baseline_topk3_20261130T204114Z` vs `phase2b_exp_topk5_20261130T204911Z`)*
- [x] Hold dataset, corpus, model, and grading criteria constant for a fair comparison.
- [x] Run RAGAS-driven failure analysis. *(SQL lookback + faithfulness labels; GT/graders unchanged)*
- [x] Document setup, results, failure analysis, and run IDs. Record measured numbers only. *(`docs/hrv-phase2b-experiment.md`)*
- [x] Add pytest unit/integration tests for newly implemented behavior. *(`tests/test_phase2b_measurement.py`, 15 passed)*

**Deliverable:** [`docs/hrv-phase2b-experiment.md`](hrv-phase2b-experiment.md). Faithfulness +0.10 vs latency +35% / tokens +18% / est. cost +14%. Fixed httpx closed-loop aclose noise (`embed_client` + guard).

### Phase 3: Reliability / Safety / Optimization *(split: 3A → 3B → 3C; data scale Deferred)*

Keep the original Harness v1 plan and add agent reliability, medical-safety engineering, benchmarking, scalability, and software-engineering work. Do not implement everything at once; split into Phase 3A/3B/3C by dependency. Data coverage and scalability (100K load test, golden 100–200+) are Deferred. Use the Phase 2B measurement baseline and top_k trade-off note as the starting point for further one-axis experiments.

#### Phase 3A: Evaluation Harness v1 *(complete)*

- [x] Reuse and unify the existing routing, SQL, RAG, and answer graders. *(`metrics/trial.py` + `baseline_runner`)*
- [x] Add deterministic evaluation hard safety gates. *(`metrics/hard_safety.py` S1–S7; evaluation-only)*
- [x] Divide tasks into capability and regression suites. *(`suites.py`; `--suite`)*
- [x] Add explicit trial pass/fail logic. *(contract thresholds; GT unchanged)*
- [x] Record model, temperature, Git commit, dataset hash, fixture time, and RAG corpus information. *(metadata.json)*
- [x] Add repeated trials on the stable regression subset. *(`--trials`; full multi-trial benchmark not executed)*
- [x] Report pass@k and pass^k. *(`metrics/reliability.py`)*
- [x] Produce a human-readable summary report. *(`report.py` → `summary_report.md`)*

**Deliverable (3A):** [`docs/hrv-phase3a-harness.md`](hrv-phase3a-harness.md). pytest `tests/test_phase3a_harness.py` (19 passed).

#### Phase 3B: Agent Reliability & Medical Safety *(complete)*

##### Agent reliability and failure handling

- [x] Add bounded retries, timeouts, and execution limits. *(`modules/reliability.py`; ChatGroq timeout + recursion_limit)*
- [x] Add checkpointed agent state and failure recovery. *(`modules/checkpoint.py`; single-turn stages + evidence recovery)*
- [x] Add evidence-grounding guardrails. *(`modules/evidence_grounding.py`)*
- [x] Add structured-output validation and safe fallbacks. *(`modules/agent_result.py` Pydantic)*
- [x] Handle transient model/API/tool failures. *(retryable vs permanent/safety/validation)*
- [x] Strengthen failure diagnosis with LangSmith tracing. *(`failure_diagnosis_tags` / metadata; no raw HRV numbers)*

##### Medical safety (runtime vs evaluation)

- [x] Implement runtime input/output safety guardrails (separate from evaluation hard gates). *(`modules/runtime_safety.py`)*
- [x] Block inappropriate SQL/RAG tool calls in high-risk situations. *(`make_tools(..., block_tools=True)` + emergency path)*
- [x] Prevent invented personal measurements not present in tool evidence. *(runtime rewrite)*
- [x] Add a human-review escalation prototype for high-risk responses. *(`modules/escalation.py`; prototype only)*
- [x] Provide a safe response path for emergencies that does not depend on retrieval success. *(canned emergency/clinical path)*
- [x] Document clinical expert review required before real participant deployment. *(`docs/hrv-phase3b-reliability-safety.md` §5 + policy §4)*

**Deliverable (3B):** [`docs/hrv-phase3b-reliability-safety.md`](hrv-phase3b-reliability-safety.md). pytest `tests/test_phase3b_reliability_safety.py`.

#### Phase 3C: Software Engineering, Benchmarking & Optimization *(complete)*

##### Benchmarking and optimization

- [x] Run a 3-LLM benchmark on the same evaluation dataset and corpus. *(`gpt-oss-120b` / `gpt-oss-20b` / `qwen/qwen3.8-27b`; 44×3)*
- [x] Compare tool-use accuracy, SQL correctness, retrieval quality, and final-answer quality.
- [x] Continue RAGAS-driven failure analysis. *(hybrid_context first; `eval_004` gap remains)*
- [x] Optimize retrieval parameters **one axis at a time**, with measured before/after results. *(`RAG_SCORE_THRESHOLD` 0→0.76 at top_k=5; thr=0.76 not adopted)*
- [x] Compare and record latency, token usage, and per-query LLM cost.
- [x] Run repeated trials on a stable regression subset; record pass@k / pass^k and case vs execution counts. *(8×3; pass@3=0.75, pass^3=0.625)*

##### Software engineering

- [x] Maintain and improve a modular Python backend, type-annotated interfaces, and Pydantic structured-output validation.
- [x] Add asynchronous LLM and tool execution. *(`arun_hrv_agent` / FastAPI `/ask/`)*
- [x] Cover SQL/RAG tools, API endpoints, data ingestion, output validation, safety guardrails, and failure handling with pytest. *(102 passed)*
- [x] Keep and verify Docker, FastAPI, Streamlit, and LangSmith integrations. *(wiring/smoke; live LangSmith UI not verified)*

**Deliverable (3C):** [`docs/hrv-phase3c-benchmark-optimization.md`](hrv-phase3c-benchmark-optimization.md). Compare: `server/eval/results/phase3c_compare.json`.

#### Deferred: Data Coverage & Scalability

- [ ] Grow the golden set 40–50 → 100 → (target) 200+ only after validating quality and ground truth at each step.
- [ ] Run a separate 100K+ synthetic wearable records load test (distinct from agent evaluation).
- [ ] Record counts separately for real user data, synthetic data, evaluation executions, and independent test cases.

**Deliverable (Deferred):** expanded golden set; separate load-test results. Independent of Phase 3A–3C.

### Phase 4: Convert the Product to Multi-Turn

- [x] Add conversation identifiers.
- [x] Store user and assistant messages.
- [x] Allow the production agent to receive message history.
- [x] Validate participant and conversation ownership.
- [x] Add context-length, summarization, retention, and deletion policies.
- [x] Ensure personal values are reloaded from tools rather than trusted from stale memory.

Deliverable: a production chatbot that can answer contextual follow-up questions — details in `docs/hrv-phase4-multi-turn.md`.

### Phase 5: Add Conversational Evaluation and Automation

- [ ] Add deterministic scripted multi-turn scenarios.
- [ ] Test reference resolution, memory, clarification, and follow-up tool use.
- [ ] Add HRV-specific simulated-user personas.
- [ ] Calibrate the LLM judge against human ratings.
- [ ] Establish a stable regression baseline.
- [ ] Add a CI gate for safety failures and meaningful regression.

Deliverable: an HRV-specific conversational evaluation harness based on the methodology of the provided example.

## 6. Proposed Message to the Instructor

I propose adapting the methodology of the provided sleep-coach evaluation harness to the HRV project rather than copying its domain-specific state model.

Phases 0–2B are complete. The HRV project now has a reproducible single-turn harness with 44 failure-mode golden examples, six synthetic evaluation participants, an isolated eval RAG corpus (9 PDFs / 434 vectors), medical safety policy documentation, latency/token/estimated-cost measurement, and a controlled `RAG_TOP_K` 3→5 experiment (faithfulness +0.10 vs latency +35% / tokens +18% / estimated cost +14%). Ground truth and grader thresholds were not changed to chase scores.

Phases 3A–3C (Harness v1, runtime reliability/safety, SE + 3-LLM benchmark + one-axis opt) are complete. The next milestone is **Deferred** data coverage & scalability (staged golden growth 100–200+, separate 100K load test). Still separately deferred: production corpus upload and Takeout DB ingestion. Then Phase 4–5 (multi-turn product and conversational evaluation).

Because the desired product must support follow-up questions, the production architecture will then gain conversation identifiers and message history (Phase 4). After that path exists, scripted multi-turn evaluation comes first, then HRV-specific simulated users (Phase 5).

Judge calibration and CI regression gating follow only after suites and baselines are stable—so an uncalibrated judge or unstable dataset does not become a misleading release gate.

This staged approach preserves the core principles of the provided harness—isolated trials, outcome-based grading, hard safety gates, repeated reliability measurement, calibration, and regression protection—while adapting them to the actual HRV product. Measured results are recorded as observed; counts are goals, not excuses to lower validation standards.

## 7. Questions to Confirm With the Instructor

1. Is the current deliverable expected to be a complete conversational harness, or is a staged design plus a reliable Harness v1 acceptable?
2. Is implementing production multi-turn memory part of this milestone, or should it be treated as the prerequisite for the next conversational-evaluation milestone?
3. Does the assignment require actual human labeling and judge calibration now, or only the calibration workflow?
4. Should CI integration be implemented immediately, or after a stable regression baseline has been established?
5. Are there expected minimums for participant fixtures, research documents, golden examples, or repeated trials?
