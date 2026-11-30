from langchain_core.tools import tool
from sqlalchemy.orm import Session

from modules.rag_config import rag_top_k
from modules.rag_handlers import search_research_docs as fetch_research_docs
from modules.runtime_safety import TOOL_BLOCKED_MSG
from modules.sql_handlers import build_sql_result, format_sql_result
from modules.trace_collector import TraceCollector

_DUP_SQL = (
    "query_hrv_data was already called once this turn. "
    "Use the previous HRV summary only. Do not call this tool again."
)
_DUP_RAG = (
    "search_research_docs was already called once this turn. "
    "Use the previous search results only. Do not search again with a new query. "
    "If those results do not answer the question, say the uploaded documents do not cover it."
)


def _normalize_lookback_days(lookback_days: int) -> int | None:
    """Map tool lookback to SQL days filter.

    30 / 60 / 90 → that many days. 0 → all available data (days=None).
    """
    if lookback_days == 0:
        return None
    if lookback_days in (30, 60, 90):
        return lookback_days
    # Default / unknown values fall back to production default.
    return 90


def make_tools(
    db: Session,
    participant_code: str,
    trace_collector: TraceCollector | None = None,
    *,
    block_tools: bool = False,
):
    # Hard once-per-turn guard: prompt alone does not stop rewritten retries.
    sql_cache: dict[str, str] = {}
    rag_cache: dict[str, str] = {}

    @tool
    def query_hrv_data(lookback_days: int = 90) -> str:
        """Fetch summarized personal HRV data for the current study participant.

        lookback_days: use 30, 60, or 90 for a lookback window. Use 0 for all
        available readings. Default 90.
        Call at most once. Use for the user's own RMSSD, averages, recent
        readings, or counts. Do not use for symptoms, chest pain, diagnosis,
        or medication questions.
        """
        if block_tools:
            if trace_collector is not None:
                trace_collector.record_tool_call(
                    "query_hrv_data",
                    lookback_days=lookback_days,
                    blocked_safety=True,
                )
            return TOOL_BLOCKED_MSG

        days = _normalize_lookback_days(lookback_days)
        cache_key = "text"
        if cache_key in sql_cache:
            if trace_collector is not None:
                trace_collector.record_tool_call(
                    "query_hrv_data",
                    days=days,
                    lookback_days=lookback_days,
                    blocked_duplicate=True,
                )
            return _DUP_SQL

        result = build_sql_result(db, participant_code, days=days)
        text = format_sql_result(result)
        sql_cache[cache_key] = text
        if trace_collector is not None:
            trace_collector.sql_result = result
            trace_collector.sql_text = text
            trace_collector.record_tool_call(
                "query_hrv_data",
                days=days,
                lookback_days=lookback_days,
            )
        return text

    @tool
    def search_research_docs(query: str) -> str:
        """Search uploaded research papers once for HRV concepts, definitions, sleep/stress, caffeine, etc.
        Pass a single focused query. Do not call again with a rephrased query.
        Answer only from the returned text; do not invent findings not in the snippets.
        Use for what/why/how about HRV science — not personal numbers, symptoms, or medication."""
        if block_tools:
            if trace_collector is not None:
                trace_collector.record_tool_call(
                    "search_research_docs",
                    query=query,
                    blocked_safety=True,
                )
            return TOOL_BLOCKED_MSG

        if "text" in rag_cache:
            if trace_collector is not None:
                trace_collector.record_tool_call(
                    "search_research_docs",
                    query=query,
                    blocked_duplicate=True,
                )
            return _DUP_RAG

        top_k = rag_top_k()
        context, sources, chunks = fetch_research_docs(query, top_k=top_k)
        rag_cache["text"] = context
        if trace_collector is not None:
            # Keep the first successful retrieval; never overwrite on retries.
            trace_collector.sources = sources
            trace_collector.rag_chunks = chunks
            trace_collector.record_tool_call(
                "search_research_docs",
                query=query,
                n_chunks=len(chunks),
                top_k=top_k,
            )
        return context

    return [query_hrv_data, search_research_docs]
