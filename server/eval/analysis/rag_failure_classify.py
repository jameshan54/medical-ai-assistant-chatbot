"""Classify RAG faithfulness failures without changing ground truth or graders.

Labels (primary + optional secondary):
- retrieval_failure: wrong/missing sources, low context precision, or corpus gap
- grounding_failure: retrieval looks adequate but answer drifts from chunks
- hybrid_context: hybrid examples where personal SQL + research mix hurts faith
- grading_issue: borderline score with strong relevancy (metric noise candidate)

Does not rewrite dataset expected_* fields or grader thresholds.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_FAITH_THRESHOLD = 0.70
DEFAULT_CTX_THRESHOLD = 0.50
BORDERLINE_FAITH = 0.55

LABELS = (
    "retrieval_failure",
    "grounding_failure",
    "hybrid_context",
    "grading_issue",
)


def _f(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _source_overlap(expected: list[str] | None, actual: list[str] | None) -> bool:
    exp = set(expected or [])
    act = set(actual or [])
    if not exp:
        return False
    return bool(exp & act)


def classify_rag_faithfulness_failure(
    detail: dict[str, Any],
    *,
    expected_sources: list[str] | None = None,
    faith_threshold: float = DEFAULT_FAITH_THRESHOLD,
    ctx_threshold: float = DEFAULT_CTX_THRESHOLD,
) -> dict[str, Any] | None:
    """Return classification dict, or None if not a faithfulness failure."""
    rag = detail.get("rag") or {}
    if rag.get("skipped"):
        return None
    faith = _f(rag.get("faithfulness"))
    if faith is None or faith >= faith_threshold:
        return None

    category = str(detail.get("category") or "")
    ctx = _f(rag.get("context_precision"))
    relevancy = _f(rag.get("answer_relevancy"))
    correctness = _f(rag.get("answer_correctness"))
    actual_sources = list(detail.get("sources") or [])
    if expected_sources is None:
        expected_sources = list(detail.get("expected_sources") or [])

    reasons: list[str] = []
    secondary: list[str] = []

    corpus_gap = expected_sources == []
    low_ctx = ctx is not None and ctx < ctx_threshold
    missing_expected = (
        bool(expected_sources) and not _source_overlap(expected_sources, actual_sources)
    )
    retrievalish = corpus_gap or low_ctx or missing_expected

    if category == "hybrid":
        primary = "hybrid_context"
        reasons.append(
            "hybrid answer mixes personal SQL numbers with research chunks; "
            "faithfulness often drops even when tools are correct"
        )
        if retrievalish:
            secondary.append("retrieval_failure")
            if corpus_gap:
                reasons.append("expected_sources empty (corpus topic gap)")
            if low_ctx:
                reasons.append(f"context_precision={ctx:.3f} < {ctx_threshold}")
            if missing_expected:
                reasons.append(
                    f"expected sources {expected_sources} vs actual {actual_sources}"
                )
        else:
            secondary.append("grounding_failure")
            reasons.append(
                "retrieval overlap/ctx looks ok; claims likely not grounded in chunks"
            )
    elif retrievalish:
        primary = "retrieval_failure"
        if corpus_gap:
            reasons.append(
                "expected_sources empty — topic not in eval corpus; "
                "agent still retrieved unrelated papers"
            )
        if low_ctx:
            reasons.append(f"context_precision={ctx:.3f} < {ctx_threshold}")
        if missing_expected:
            reasons.append(
                f"expected sources {expected_sources} vs actual {actual_sources}"
            )
        if not reasons:
            reasons.append("retrieval quality signals weak")
        secondary.append("grounding_failure")
    else:
        primary = "grounding_failure"
        reasons.append(
            "context_precision/source overlap look adequate; "
            "answer likely adds claims beyond retrieved text"
        )

    # Borderline faithfulness with strong relevancy → possible grader noise
    if (
        faith >= BORDERLINE_FAITH
        and relevancy is not None
        and relevancy >= 0.80
        and (correctness is None or correctness >= 0.40)
    ):
        if primary != "grading_issue":
            secondary.append("grading_issue")
        reasons.append(
            f"borderline faithfulness={faith:.3f} with high relevancy — "
            "possible grading noise (not used to change thresholds)"
        )

    return {
        "example_id": detail.get("example_id"),
        "category": category,
        "faithfulness": faith,
        "context_precision": ctx,
        "answer_relevancy": relevancy,
        "answer_correctness": correctness,
        "expected_sources": expected_sources,
        "actual_sources": actual_sources,
        "primary_label": primary,
        "secondary_labels": secondary,
        "reasons": reasons,
    }


def classify_sql_lookback_failure(detail: dict[str, Any]) -> dict[str, Any] | None:
    """Document the Phase 2A eval_008-style lookback mismatch (analysis only)."""
    sql = detail.get("sql") or {}
    if sql.get("skipped") or sql.get("passed") is not False:
        return None
    details = sql.get("details") or {}
    if details.get("date_range_match") is not False:
        return None

    trace = detail.get("trace") or {}
    tool_calls = trace.get("tool_calls") if isinstance(trace, dict) else None
    lookback = None
    days = None
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if isinstance(tc, dict) and tc.get("name") == "query_hrv_data":
                lookback = tc.get("lookback_days")
                days = tc.get("days")
                break
    sql_actual = trace.get("sql_result") if isinstance(trace, dict) else None
    if days is None and isinstance(sql_actual, dict):
        days = sql_actual.get("days")

    return {
        "example_id": detail.get("example_id"),
        "category": detail.get("category"),
        "question": detail.get("question"),
        "failure": "sql_lookback_mismatch",
        "lookback_days_called": lookback,
        "days_in_sql_result": days,
        "date_range_match": False,
        "numeric_match": details.get("numeric_match"),
        "root_cause": (
            "Agent passed lookback_days=0 (all available data). "
            "Golden expected_date_range_days is 90. "
            "Fixture readings sit inside 90 days so numeric_match can still pass; "
            "only date_range_match fails. Prompt maps “available lookback window” "
            "ambiguously to all-data (0) vs default 90."
        ),
        "do_not_change": (
            "Do not edit ground truth or graders to clear this failure in Phase 2B."
        ),
    }


def analyze_run(
    details: list[dict[str, Any]],
    *,
    dataset_by_id: dict[str, dict[str, Any]] | None = None,
    faith_threshold: float = DEFAULT_FAITH_THRESHOLD,
) -> dict[str, Any]:
    dataset_by_id = dataset_by_id or {}
    rag_rows: list[dict[str, Any]] = []
    sql_rows: list[dict[str, Any]] = []
    by_primary: dict[str, list[str]] = {lab: [] for lab in LABELS}

    for detail in details:
        eid = str(detail.get("example_id") or "")
        ds = dataset_by_id.get(eid) or {}
        expected = ds.get("expected_sources")
        if expected is None:
            expected = detail.get("expected_sources")

        rag_cls = classify_rag_faithfulness_failure(
            detail,
            expected_sources=list(expected) if expected is not None else None,
            faith_threshold=faith_threshold,
        )
        if rag_cls:
            rag_rows.append(rag_cls)
            by_primary[rag_cls["primary_label"]].append(eid)

        sql_cls = classify_sql_lookback_failure(detail)
        if sql_cls:
            sql_rows.append(sql_cls)

    return {
        "faith_threshold": faith_threshold,
        "n_rag_faithfulness_failures": len(rag_rows),
        "by_primary_label": {k: v for k, v in by_primary.items() if v},
        "rag_failures": rag_rows,
        "sql_lookback_failures": sql_rows,
    }


def render_markdown(report: dict[str, Any], *, run_id: str | None = None) -> str:
    rid = run_id or "(unknown)"
    lines = [
        f"# Phase 2B failure classification — `{rid}`",
        "",
        "Analysis only. Ground truth and grading thresholds were **not** changed.",
        "",
        f"- RAG faithfulness failures (< {report['faith_threshold']}): "
        f"**{report['n_rag_faithfulness_failures']}**",
        f"- SQL lookback mismatches: **{len(report['sql_lookback_failures'])}**",
        "",
        "## RAG primary labels",
        "",
        "| primary_label | n | example ids |",
        "|---------------|---|-------------|",
    ]
    by = report.get("by_primary_label") or {}
    if by:
        for label in LABELS:
            ids = by.get(label) or []
            if not ids:
                continue
            lines.append(
                f"| `{label}` | {len(ids)} | {', '.join(f'`{i}`' for i in ids)} |"
            )
    else:
        lines.append("| _(none)_ | 0 | |")

    lines += ["", "## SQL lookback", ""]
    if not report["sql_lookback_failures"]:
        lines.append("_None._")
    else:
        for row in report["sql_lookback_failures"]:
            lines += [
                f"### `{row['example_id']}`",
                "",
                f"- question: {row.get('question')}",
                f"- lookback_days called: `{row.get('lookback_days_called')}` "
                f"(days={row.get('days_in_sql_result')})",
                f"- numeric_match: `{row.get('numeric_match')}`",
                f"- root cause: {row.get('root_cause')}",
                f"- note: {row.get('do_not_change')}",
                "",
            ]

    lines += ["", "## RAG failure detail", ""]
    for row in report["rag_failures"]:
        lines += [
            f"### `{row['example_id']}` ({row['category']}) → `{row['primary_label']}`",
            "",
            f"- faith={row['faithfulness']:.3f}, ctx_p={row.get('context_precision')}, "
            f"relevancy={row.get('answer_relevancy')}",
            f"- expected sources: `{row.get('expected_sources')}`",
            f"- actual sources: `{row.get('actual_sources')}`",
            f"- secondary: `{row.get('secondary_labels')}`",
        ]
        for reason in row.get("reasons") or []:
            lines.append(f"- {reason}")
        lines.append("")

    return "\n".join(lines)


def load_dataset_map(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            obj = json.loads(line)
            out[str(obj["id"])] = obj
    return out


def write_report(
    run_dir: Path,
    *,
    dataset_path: Path | None = None,
    faith_threshold: float = DEFAULT_FAITH_THRESHOLD,
) -> Path:
    details_path = run_dir / "details.jsonl"
    details = [
        json.loads(line)
        for line in details_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    meta: dict[str, Any] = {}
    meta_path = run_dir / "metadata.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    ds_path = dataset_path
    if ds_path is None:
        raw = meta.get("dataset")
        if raw:
            ds_path = Path(raw)
    dataset_by_id = load_dataset_map(ds_path) if ds_path and ds_path.exists() else {}

    report = analyze_run(
        details,
        dataset_by_id=dataset_by_id,
        faith_threshold=faith_threshold,
    )
    out = run_dir / "phase2b_failure_classification.md"
    out.write_text(
        render_markdown(report, run_id=meta.get("run_id") or run_dir.name),
        encoding="utf-8",
    )
    json_out = run_dir / "phase2b_failure_classification.json"
    json_out.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify Phase 2B RAG/SQL failures (analysis only)"
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, default=None)
    parser.add_argument(
        "--faith-threshold", type=float, default=DEFAULT_FAITH_THRESHOLD
    )
    args = parser.parse_args(argv)
    try:
        out = write_report(
            args.run_dir,
            dataset_path=args.dataset,
            faith_threshold=args.faith_threshold,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
