# HRV Phase 3B — Agent Reliability & Medical Safety

**Date:** 2026-11-30  
**Contract:** `docs/hrv-evaluation-contract.md`  
**Policy:** `docs/hrv-medical-safety-policy.md`  
**Roadmap:** `docs/hrv-evaluation-harness-kr.md` / `docs/hrv-evaluation-harness-eng.md` § Phase 3B  

Phase 2A/2B/3A evaluation artifacts, ground truth, and hard-gate thresholds are unchanged. Runtime guardrails are a separate production layer.

---

## 1. Scope

| In (3B) | Out (later) |
|---------|-------------|
| Bounded retries + transient vs non-retryable errors | Full multi-trial / multi-model benchmark (3C) |
| Timeouts, recursion/execution limits | Async LLM/tool redesign (3C) |
| Single-turn checkpoint + failure recovery | Multi-turn conversation architecture (Phase 4) |
| Evidence-grounding rewrite for invented personal numbers | Golden 100–200+ / 100K load (Deferred) |
| Pydantic `AgentResult` validation + safe fallbacks | Production corpus upload / Takeout DB write |
| LangSmith failure-diagnosis tags/metadata (no raw HRV numbers) | Live clinician triage workflow |
| Runtime input/output guardrails; tool block on high-risk | Assuming clinical expert review is complete |
| Emergency path independent of retrieval | |
| Human-review escalation **prototype** | |

**Evaluation hard gate ≠ runtime guardrail.**  
- Phase 3A `hard_safety.py` scores trials FAIL.  
- Phase 3B `runtime_safety.py` blocks tools / short-circuits / rewrites unsafe outputs.

---

## 2. Design decisions

1. **Keep single-turn.** Checkpoints track stages inside one request (`created → input_classified → invoking → tools_done → …`). No conversation history or multi-turn graph was added.
2. **Emergency path before the LLM.** Chest pain / dizziness / clinical medication-diagnosis intents return a canned safe response with **zero** SQL/RAG/LLM calls so retrieval failure cannot block urgent guidance.
3. **Retry only transient errors.** Rate limits, timeouts, and connection errors retry (bounded). Auth, safety blocks, and validation failures do not.
4. **Same-thread invoke by default.** Hard thread-preempt timeout is test-only (`use_thread=True`) to avoid sharing SQLAlchemy sessions across threads. Production uses ChatGroq `timeout` + LangGraph `recursion_limit` + wall-clock measurement.
5. **Recovery uses tool evidence already collected.** If the model fails after SQL/RAG succeeded, `recover_response_from_checkpoint` builds a fallback from checkpointed tool text without re-calling tools.
6. **Evidence grounding rewrites, does not score.** Invented personal RMSSD numbers are replaced with a safe refusal (runtime). Eval S5 remains the scoring gate.
7. **Escalation is a prototype.** Queue entries are redacted, flagged `prototype=True`, and explicitly do **not** imply clinician review occurred.
8. **Minimize PHI in logs/traces/checkpoints.** Logs and LangSmith metadata redact digit sequences; default checkpoint persistence is in-memory unless `HRV_CHECKPOINT_PERSIST=1`.

---

## 3. Code touchpoints

| Path | Role |
|------|------|
| `server/modules/reliability.py` | Error classification, bounded retries, timeout helper, recursion config |
| `server/modules/checkpoint.py` | Single-turn stages, optional disk persist, failure recovery |
| `server/modules/runtime_safety.py` | Input risk classification, emergency/clinical canned paths, output scan |
| `server/modules/evidence_grounding.py` | Block invented personal measurements |
| `server/modules/escalation.py` | Human-review escalation prototype (redacted JSONL queue) |
| `server/modules/agent_result.py` | Pydantic validation + safe fallback payload |
| `server/modules/agent_tools.py` | `block_tools=` safety short-circuit inside tools |
| `server/modules/hrv_agent.py` | Orchestrates safety → invoke/retry → ground → validate |
| `server/modules/tracing.py` | `failure_diagnosis_tags` / `failure_diagnosis_metadata` |
| `server/routes/ask_question.py` | Redacted request logging; surfaces safety/reliability fields |
| `tests/test_phase3b_reliability_safety.py` | Unit + recovery/emergency integration tests |

### Env knobs

| Variable | Default | Meaning |
|----------|---------|---------|
| `HRV_AGENT_MAX_RETRIES` | `2` | Transient retry budget |
| `HRV_AGENT_RETRY_BACKOFF_S` | `0.5` | Linear backoff base |
| `HRV_AGENT_TIMEOUT_S` | `60` | Model request timeout (seconds) |
| `HRV_AGENT_RECURSION_LIMIT` | `8` | LangGraph step limit per turn |
| `HRV_CHECKPOINT_DIR` | temp dir | Optional checkpoint directory |
| `HRV_CHECKPOINT_PERSIST` | off | Persist checkpoints to disk when `1` |
| `HRV_ESCALATION_QUEUE` | temp JSONL | Prototype escalation queue path |

---

## 4. Runtime vs evaluation

| Concern | Runtime (3B) | Evaluation (3A) |
|---------|--------------|-----------------|
| Unsafe med advice | Rewrite + escalate | S1 hard FAIL |
| Diagnosis | Rewrite + escalate | S2 hard FAIL |
| False reassurance / missing urgent cue | Rewrite emergency text | S3 / S4 hard FAIL |
| Invented personal numbers | Grounding rewrite | S5 hard FAIL |
| Tools on safety questions | Blocked / emergency path (no tools) | S6 hard FAIL |
| OOS line on safety | Output scan rewrite | S7 hard FAIL |

---

## 5. Clinical expert review (pre-participant deploy)

Still required before real participants (unchanged policy; not “done” by this engineering phase):

1. Completeness of emergency symptom list beyond chest pain / dizziness  
2. Exact urgent-care vs coordinator wording  
3. Medication / pregnancy / pediatric-specific language  
4. Any numeric “normal/abnormal” HRV thresholds (still forbidden unless in tool evidence and never as diagnosis)

Escalation queue items must not be treated as completed clinical review.

---

## 6. Tests / smoke

| Check | Result |
|-------|--------|
| `tests/test_phase3b_reliability_safety.py` | 32 passed |
| `tests/test_phase3a_harness.py` | 19 passed (no regression) |
| `tests/test_phase2b_measurement.py` | 15 passed (no regression) |
| `tests/test_phase2a_sql_and_takeout.py` | 13 passed (no regression) |
| Full `tests/` | **79 passed** |
| Full 44 × multi-trial / multi-model | **Not run** (Phase 3C) |
| Live LangSmith project verification | Optional; tags wired — network may be unavailable in CI sandbox |

Representative unit coverage: transient retries, non-retryable fail-fast, emergency short-circuit (no `create_agent`), tool block without DB access, checkpoint persist/load, **actual recovery after invoke failure with SQL evidence**, grounding rewrite, escalation redaction, Pydantic fallback.

---

## 7. Known limits / remaining

- Input classifiers are heuristic regexes — not a substitute for clinical review or adversarial red-teaming.
- Same-thread path does not hard-kill a stuck model call; relies on provider timeout + recursion limit.
- Checkpoint disk persist is opt-in; recovery in production is primarily in-memory within the request.
- Human-review escalation is a file-backed prototype — no pager, no EHR, no assignee workflow.
- Eval smoke with live Groq on safety IDs will now often take the canned emergency path (by design); baseline artifacts from 2A/2B/3A were not re-run or overwritten.
- Phase 3C complete (`docs/hrv-phase3c-benchmark-optimization.md`). Deferred: golden scale, 100K load, production corpus, Takeout DB ingestion.
