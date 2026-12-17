# HRV Phase 4 — Production Multi-Turn

**Date:** 2026-12-17  
**Contract:** `docs/hrv-evaluation-contract.md` (eval remains single-turn until Phase 5)  
**Roadmap:** `docs/hrv-evaluation-harness-kr.md` / `docs/hrv-evaluation-harness-eng.md` § Phase 4  

Phases 3A–3C evaluation artifacts, ground truth, and hard-gate thresholds are unchanged. Conversational **evaluation** stays deferred to Phase 5.

---

## 1. Scope

| In (Phase 4) | Out (Phase 5 / Deferred) |
|--------------|--------------------------|
| `conversation_id` + DB message persistence | Scripted multi-turn eval scenarios |
| Agent receives bounded message history | Simulated users / judge calibration |
| Participant ↔ conversation ownership checks | Golden 100–200+ / 100K load |
| Context-window + extractive summary policy | LLM-based conversation summarizer |
| Retention days + explicit delete + purge | Production corpus / Takeout ingestion |
| System prompt: re-query tools for personal facts | Changing eval runner to multi-turn |

---

## 2. Design decisions

1. **Eval stays single-turn.** `run_hrv_agent` / harness omit `history`. Only `POST /ask/` wires conversation store → agent.
2. **Ownership is mandatory.** A `conversation_id` from another `participant_code` returns HTTP 403; missing id returns 404.
3. **Append user message before invoke.** History builder drops the trailing user turn so the live question is passed once as the final `HumanMessage`.
4. **Deterministic summary (no extra LLM).** When stored messages exceed `HRV_CONV_SUMMARIZE_AFTER`, older turns fold into `conversations.summary` with an explicit “do not treat numbers as current facts” banner.
5. **Context budget.** Agent sees at most `HRV_CONV_MAX_HISTORY_MESSAGES` prior turns and `HRV_CONV_MAX_HISTORY_CHARS` characters (plus truncated summary).
6. **Retention = hard delete.** Idle conversations older than `HRV_CONV_RETENTION_DAYS` are removed by `POST /conversations/purge_expired/`. Clients may also `DELETE /conversations/{id}`.
7. **Stale memory is not authoritative.** System prompt requires `query_hrv_data` / `search_research_docs` again for personal numbers and research claims on follow-ups.

---

## 3. Code touchpoints

| Path | Role |
|------|------|
| `server/models/hrv.py` | `Conversation`, `ConversationMessage` tables |
| `server/modules/conversation_store.py` | Create/resolve, ownership, history window, summary, retention |
| `server/modules/hrv_agent.py` | `history=` / `conversation_id=`; multi-turn system rules |
| `server/modules/agent_result.py` | Optional `conversation_id` on validated payload |
| `server/routes/ask_question.py` | Optional `conversation_id` form field; persist turns |
| `server/routes/conversations.py` | Create / get / delete / purge_expired |
| `client/utils/api.py` + `chatUI.py` | Pass/store `conversation_id`; New chat |
| `tests/test_phase4_multi_turn.py` | Store, ownership, window, retention, ask integration |

### Env knobs

| Variable | Default | Meaning |
|----------|---------|---------|
| `HRV_CONV_MAX_HISTORY_MESSAGES` | `12` | Prior turns sent to the agent |
| `HRV_CONV_MAX_HISTORY_CHARS` | `24000` | Char budget for prior content + summary share |
| `HRV_CONV_SUMMARIZE_AFTER` | `24` | Stored message count that triggers summary fold |
| `HRV_CONV_MAX_SUMMARY_CHARS` | `4000` | Max size of `conversations.summary` |
| `HRV_CONV_RETENTION_DAYS` | `90` | Idle conversations eligible for purge |

### API

| Method | Path | Notes |
|--------|------|-------|
| `POST` | `/ask/` | Form: `question`, `participant_code`, optional `conversation_id` → returns `conversation_id` |
| `POST` | `/conversations/` | Start empty thread |
| `GET` | `/conversations/{id}?participant_code=` | Messages + metadata (ownership checked) |
| `DELETE` | `/conversations/{id}?participant_code=` | Hard delete thread |
| `POST` | `/conversations/purge_expired/` | Apply retention policy |

---

## 4. Policies (summary)

### Context length
Recent turns win. Older content is either dropped from the model window or represented only via the compressed summary.

### Summarization
Extractive, deterministic concatenation of older user/assistant snippets. Not a substitute for tools; banner tells the model numbers are non-authoritative.

### Retention & deletion
- Default retain **90 days** since `updated_at`.
- Purge is hard delete (messages cascade).
- Explicit user/client delete via API or Streamlit **New chat** (best-effort delete of previous id).

### Personal data freshness
Linguistic context (pronouns, topic) may use history; numeric HRV facts must come from `query_hrv_data` on the current turn.

---

## 5. Verification

| Check | Result |
|-------|--------|
| `tests/test_phase4_multi_turn.py` | ownership, window, summary, retention, ask persist |
| Existing Phase 3C ask async test | updated for conversation persistence |
| Eval runner | unchanged (no history) |

### Schema on Supabase

`conversations` / `conversation_messages` are created by SQLAlchemy `create_all`:

1. **Automatic:** FastAPI lifespan in `server/main.py` on API **restart**
2. **Manual (once):** from repo root

```bash
PYTHONPATH=server uv run python server/scripts/ensure_schema.py
```

If Supabase Table Editor still only shows `participants` / `hrv_readings`, the API was not restarted after Phase 4 (or `create_all` never ran). Until those tables exist, `/ask/` cannot persist chat history.

---

## 6. Next

Phase 5: scripted multi-turn scenarios, reference resolution grading, follow-up tool-use checks, then simulated users.
