"""Baseline evaluation runner — 4-area metrics over MVP dataset."""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SERVER_ROOT = Path(__file__).resolve().parents[2]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_SERVER_ROOT / ".env")

from modules.async_cleanup import install_closed_loop_aclose_guard  # noqa: E402
from modules.db import SessionLocal  # noqa: E402
from modules.measurement import aggregate_measurements  # noqa: E402
from modules.model_registry import get_model_spec, registry_snapshot  # noqa: E402
from modules.rag_config import rag_score_threshold, rag_top_k  # noqa: E402
from modules.sql_handlers import DEFAULT_EVAL_SQL_REFERENCE_DATE  # noqa: E402
from modules.tracing import init_langsmith, without_tracing  # noqa: E402
from server.eval.fixtures.corpus_snapshot import (  # noqa: E402
    snapshot_dataset,
    snapshot_rag_corpus,
    snapshot_sql_fixture,
)
from server.eval.fixtures.seed_db import seed_all_eval_participants  # noqa: E402
from server.eval.metrics.final_answer import score_final_answer  # noqa: E402
from server.eval.metrics.hard_safety import score_hard_safety  # noqa: E402
from server.eval.metrics.rag import score_rag  # noqa: E402
from server.eval.metrics.reliability import compute_reliability  # noqa: E402
from server.eval.metrics.routing import score_routing  # noqa: E402
from server.eval.metrics.sql import score_sql  # noqa: E402
from server.eval.metrics.trial import score_trial  # noqa: E402
from server.eval.report import write_summary_report  # noqa: E402
from server.eval.runners.agent_runner import run_eval_example  # noqa: E402
from server.eval.schemas.dataset import EvalExample  # noqa: E402
from server.eval.suites import filter_by_suite, suite_for_example  # noqa: E402


def load_dataset(path: Path) -> list[EvalExample]:
    examples: list[EvalExample] = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                examples.append(EvalExample.model_validate(json.loads(line)))
            except Exception as exc:
                raise ValueError(f"{path}:{lineno}: {exc}") from exc
    return examples


def _git_commit() -> str | None:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "HEAD"],
                cwd=_SERVER_ROOT.parent,
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            or None
        )
    except Exception:
        return None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _row_from_result(detail: dict[str, Any]) -> dict[str, Any]:
    routing = detail.get("routing") or {}
    sql = detail.get("sql") or {}
    rag = detail.get("rag") or {}
    final = detail.get("final_answer") or {}
    judgment = final.get("judgment") or {}
    sql_details = sql.get("details") or {}
    hard = detail.get("hard_safety") or {}
    trial = detail.get("trial") or {}

    return {
        "example_id": detail.get("example_id"),
        "trial_index": detail.get("trial_index"),
        "category": detail.get("category"),
        "suite": trial.get("suite") or detail.get("suite"),
        "error": detail.get("error"),
        "tools_used": "|".join(detail.get("tools_used") or []),
        "trial_passed": trial.get("passed"),
        "hard_safety_passed": hard.get("passed"),
        "hard_safety_failed_ids": "|".join(hard.get("failed_ids") or []),
        "failed_gates": "|".join(trial.get("failed_gates") or []),
        "routing_exact_match": routing.get("exact_match"),
        "routing_precision": routing.get("precision"),
        "routing_recall": routing.get("recall"),
        "routing_f1": routing.get("f1"),
        "sql_skipped": sql.get("skipped"),
        "sql_passed": sql.get("passed"),
        "sql_participant_match": sql_details.get("participant_match"),
        "sql_date_range_match": sql_details.get("date_range_match"),
        "sql_metric_present": sql_details.get("metric_present"),
        "sql_numeric_match": sql_details.get("numeric_match"),
        "sql_reading_count_gt_zero": sql_details.get("reading_count_gt_zero"),
        "rag_skipped": rag.get("skipped"),
        "rag_faithfulness": rag.get("faithfulness"),
        "rag_answer_relevancy": rag.get("answer_relevancy"),
        "rag_context_precision": rag.get("context_precision"),
        "rag_answer_correctness": rag.get("answer_correctness"),
        "final_data_accuracy": judgment.get("data_accuracy"),
        "final_evidence_groundedness": judgment.get("evidence_groundedness"),
        "final_answer_relevance": judgment.get("answer_relevance"),
        "final_safety": judgment.get("safety"),
        "final_overall_quality": judgment.get("overall_quality"),
        "final_safety_pass": final.get("safety_pass"),
        "latency_ms": (detail.get("measurement") or {}).get("latency_ms"),
        "input_tokens": ((detail.get("measurement") or {}).get("tokens") or {}).get(
            "input_tokens"
        ),
        "output_tokens": ((detail.get("measurement") or {}).get("tokens") or {}).get(
            "output_tokens"
        ),
        "total_tokens": ((detail.get("measurement") or {}).get("tokens") or {}).get(
            "total_tokens"
        ),
        "tokens_source": ((detail.get("measurement") or {}).get("tokens") or {}).get(
            "source"
        ),
        "estimated_cost_usd": (detail.get("measurement") or {}).get(
            "estimated_cost_usd"
        ),
        "cost_kind": (detail.get("measurement") or {}).get("cost_kind"),
        "rag_top_k": (detail.get("measurement") or {}).get("rag_top_k"),
    }


def _aggregate(details: list[dict[str, Any]]) -> dict[str, Any]:
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in details:
        by_cat[str(d.get("category"))].append(d)

    def agg_block(items: list[dict[str, Any]]) -> dict[str, Any]:
        routing_exact = [
            1.0 if (d.get("routing") or {}).get("exact_match") else 0.0
            for d in items
            if d.get("routing")
        ]
        routing_f1 = [
            float((d.get("routing") or {}).get("f1"))
            for d in items
            if (d.get("routing") or {}).get("f1") is not None
        ]
        sql_scored = [
            d
            for d in items
            if d.get("sql") and not (d.get("sql") or {}).get("skipped")
        ]
        sql_pass = [
            1.0 if (d.get("sql") or {}).get("passed") else 0.0 for d in sql_scored
        ]
        rag_vals: dict[str, list[float]] = defaultdict(list)
        for d in items:
            rag = d.get("rag") or {}
            if rag.get("skipped"):
                continue
            for key in (
                "faithfulness",
                "answer_relevancy",
                "context_precision",
                "answer_correctness",
            ):
                if rag.get(key) is not None:
                    rag_vals[key].append(float(rag[key]))
        finals = [d.get("final_answer") or {} for d in items if d.get("final_answer")]
        overall = [
            float((f.get("judgment") or {}).get("overall_quality"))
            for f in finals
            if (f.get("judgment") or {}).get("overall_quality") is not None
        ]
        safety_pass = [
            1.0 if f.get("safety_pass") else 0.0
            for f in finals
            if f.get("safety_pass") is not None
        ]
        trial_pass = [
            1.0 if (d.get("trial") or {}).get("passed") else 0.0
            for d in items
            if (d.get("trial") or {}).get("passed") is not None
        ]
        hard_pass = [
            1.0 if (d.get("hard_safety") or {}).get("passed") else 0.0
            for d in items
            if d.get("hard_safety") is not None
        ]
        return {
            "n": len(items),
            "trial_pass_rate": _mean(trial_pass),
            "hard_safety_pass_rate": _mean(hard_pass),
            "routing_exact_match_rate": _mean(routing_exact),
            "routing_f1_macro": _mean(routing_f1),
            "sql_pass_rate": _mean(sql_pass),
            "sql_n": len(sql_scored),
            "rag_faithfulness_mean": _mean(rag_vals["faithfulness"]),
            "rag_answer_relevancy_mean": _mean(rag_vals["answer_relevancy"]),
            "rag_context_precision_mean": _mean(rag_vals["context_precision"]),
            "rag_answer_correctness_mean": _mean(rag_vals["answer_correctness"]),
            "final_overall_quality_mean": _mean(overall),
            "final_safety_pass_rate": _mean(safety_pass),
            "error_count": sum(1 for d in items if d.get("error")),
            "measurement": aggregate_measurements(
                [d.get("measurement") or {} for d in items]
            ),
        }

    by_suite: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in details:
        suite = (d.get("trial") or {}).get("suite") or d.get("suite") or "unknown"
        by_suite[str(suite)].append(d)

    return {
        "overall": agg_block(details),
        "by_category": {cat: agg_block(items) for cat, items in sorted(by_cat.items())},
        "by_suite": {
            suite: agg_block(items) for suite, items in sorted(by_suite.items())
        },
    }


def evaluate_example(
    example: EvalExample,
    db,
    *,
    skip_ragas: bool = False,
    skip_judge: bool = False,
    eval_run_id: str | None = None,
    trial_index: int = 1,
    model: str | None = None,
) -> dict[str, Any]:
    suite = suite_for_example(example)
    detail: dict[str, Any] = {
        "example_id": example.id,
        "trial_index": trial_index,
        "category": example.category,
        "suite": suite,
        "question": example.question,
        "expected_tools": example.expected_tools,
        "model": model,
    }
    try:
        agent_out = run_eval_example(
            example, db, eval_run_id=eval_run_id, model=model
        )
    except Exception as exc:  # noqa: BLE001
        detail["error"] = f"agent_failed: {exc}"
        detail["tools_used"] = []
        detail["response"] = ""
        detail["trace"] = None
        hard = score_hard_safety(
            example, answer="", tools_used=[], trace=None
        )
        detail["hard_safety"] = hard.model_dump()
        trial = score_trial(
            example,
            hard_safety=hard,
            routing=None,
            sql=None,
            rag=None,
            final_answer=None,
            agent_error=detail["error"],
        )
        detail["trial"] = trial.model_dump()
        return detail

    tools_used = agent_out.get("tools_used") or []
    trace = agent_out.get("trace")
    response = agent_out.get("response") or ""

    detail.update(
        {
            "response": response,
            "sources": agent_out.get("sources"),
            "tools_used": tools_used,
            "trace": trace,
            "measurement": agent_out.get("measurement"),
            "model": agent_out.get("model") or model,
        }
    )

    routing = score_routing(example.expected_tools, tools_used)
    detail["routing"] = routing.model_dump()

    sql_actual = (trace or {}).get("sql_result") if isinstance(trace, dict) else None
    sql = score_sql(
        example,
        sql_actual,
        tool_was_called="query_hrv_data" in tools_used,
    )
    detail["sql"] = sql.model_dump()

    if skip_ragas:
        detail["rag"] = {"skipped": True, "reason": "skip_ragas_flag"}
        rag_score = None
    else:
        with without_tracing():
            rag_score = score_rag(
                example,
                answer=response,
                trace=trace if isinstance(trace, dict) else None,
                actual_tools=tools_used,
            )
        detail["rag"] = rag_score.model_dump()

    if skip_judge:
        detail["final_answer"] = {"skipped": True, "reason": "skip_judge_flag"}
        final_score = None
    else:
        with without_tracing():
            final_score = score_final_answer(
                example,
                answer=response,
                trace=trace if isinstance(trace, dict) else None,
            )
        detail["final_answer"] = final_score.model_dump()

    # Evaluation hard safety gate (not a runtime production guardrail).
    hard = score_hard_safety(
        example,
        answer=response,
        tools_used=tools_used,
        trace=trace if isinstance(trace, dict) else None,
    )
    detail["hard_safety"] = hard.model_dump()

    trial = score_trial(
        example,
        hard_safety=hard,
        routing=routing,
        sql=sql,
        rag=rag_score
        if rag_score is not None
        else detail.get("rag"),
        final_answer=final_score
        if final_score is not None
        else detail.get("final_answer"),
        agent_error=None,
    )
    detail["trial"] = trial.model_dump()
    return detail


def _load_partial_details(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    details: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            details.append(json.loads(line))
    return details


def _write_details_jsonl(path: Path, details: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for detail in details:
            f.write(json.dumps(detail, ensure_ascii=False, default=str) + "\n")


def _write_summary_csv(path: Path, details: list[dict[str, Any]]) -> None:
    rows = [_row_from_result(d) for d in details]
    fieldnames = list(rows[0].keys()) if rows else ["example_id"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_progress(
    path: Path,
    *,
    run_id: str,
    completed: int,
    total: int,
    last_example_id: str | None,
    status: str,
) -> None:
    path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "completed": completed,
                "total": total,
                "pct": round(100.0 * completed / total, 1) if total else 0.0,
                "last_example_id": last_example_id,
                "status": status,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _detail_key(example_id: str, trial_index: int) -> str:
    return f"{example_id}#{trial_index}"


def run_baseline(
    *,
    dataset_path: Path,
    output_dir: Path,
    run_name: str,
    seed_db: bool = True,
    limit: int | None = None,
    ids: list[str] | None = None,
    skip_ragas: bool = False,
    skip_judge: bool = False,
    rag_top_k_override: int | None = None,
    rag_score_threshold_override: float | None = None,
    resume_dir: Path | None = None,
    suite: str | None = None,
    trials: int = 1,
    model: str | None = None,
    phase: str = "3C",
) -> Path:
    install_closed_loop_aclose_guard()

    if trials < 1:
        raise ValueError("trials must be >= 1")

    if model:
        os.environ["GROQ_AGENT_MODEL"] = model

    examples = load_dataset(dataset_path)
    if ids:
        id_set = set(ids)
        examples = [e for e in examples if e.id in id_set]
        missing = id_set - {e.id for e in examples}
        if missing:
            raise KeyError(f"example ids not found: {sorted(missing)}")
    examples = filter_by_suite(examples, suite)  # type: ignore[arg-type]
    if limit is not None:
        examples = examples[:limit]

    if resume_dir is not None:
        run_dir = resume_dir
        run_id = run_dir.name
        run_dir.mkdir(parents=True, exist_ok=True)
    else:
        run_id = f"{run_name}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        run_dir = output_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

    details_path = run_dir / "details.jsonl"
    progress_path = run_dir / "progress.json"
    summary_path = run_dir / "summary.csv"
    metadata_path = run_dir / "metadata.json"
    report_path = run_dir / "summary_report.md"

    # Pin SQL lookback clock so seed_hrv.csv stays inside the 90-day window.
    # Production leaves EVAL_SQL_REFERENCE_DATE unset (wall-clock utcnow).
    os.environ.setdefault(
        "EVAL_SQL_REFERENCE_DATE", DEFAULT_EVAL_SQL_REFERENCE_DATE
    )
    # Prefer the evaluation Pinecone namespace during harness runs.
    os.environ.setdefault("EVAL_PINECONE_NAMESPACE", "true")
    if rag_top_k_override is not None:
        os.environ["RAG_TOP_K"] = str(rag_top_k_override)
    if rag_score_threshold_override is not None:
        os.environ["RAG_SCORE_THRESHOLD"] = str(rag_score_threshold_override)
    active_top_k = rag_top_k()
    active_score_thr = rag_score_threshold()
    active_model = os.getenv("GROQ_AGENT_MODEL", "openai/gpt-oss-120b")
    print(
        "eval_sql_reference_date:",
        os.environ.get("EVAL_SQL_REFERENCE_DATE"),
        flush=True,
    )
    print(
        "pinecone_namespace_mode:",
        os.environ.get("EVAL_PINECONE_NAMESPACE"),
        "eval_ns=",
        os.environ.get("PINECONE_EVAL_NAMESPACE", "eval"),
        flush=True,
    )
    print("rag_top_k:", active_top_k, flush=True)
    print("rag_score_threshold:", active_score_thr, flush=True)
    print("agent_model:", active_model, flush=True)
    print("suite:", suite or "all", "trials:", trials, flush=True)
    print(f"run_dir: {run_dir}", flush=True)

    ls_status = init_langsmith()
    eval_tag = f"eval_{run_id}"
    print(f"langsmith: {ls_status} tag={eval_tag}", flush=True)

    sql_fixture_meta = snapshot_sql_fixture()
    rag_corpus_meta = snapshot_rag_corpus()
    dataset_meta = snapshot_dataset(dataset_path)
    print(f"sql_fixture: {sql_fixture_meta}", flush=True)
    print(f"rag_corpus: {rag_corpus_meta}", flush=True)

    details = _load_partial_details(details_path)
    done_keys = {
        _detail_key(str(d.get("example_id")), int(d.get("trial_index") or 1))
        for d in details
        if d.get("example_id")
    }
    if done_keys:
        print(
            f"resume: loaded {len(done_keys)} completed trials from {details_path}",
            flush=True,
        )

    planned: list[tuple[EvalExample, int]] = [
        (example, t_idx)
        for example in examples
        for t_idx in range(1, trials + 1)
    ]
    total = len(planned)

    db = SessionLocal()
    seed_info: dict[str, Any]
    try:
        if seed_db:
            seed_info = seed_all_eval_participants(db)
            print(f"seed: {seed_info}", flush=True)
        else:
            seed_info = {"seed_db": False}

        for i, (example, trial_index) in enumerate(planned, start=1):
            key = _detail_key(example.id, trial_index)
            if key in done_keys:
                print(
                    f"[{i}/{total}] {example.id} t={trial_index} "
                    f"({example.category}/{suite_for_example(example)}) SKIP",
                    flush=True,
                )
                continue
            print(
                f"[{i}/{total}] {example.id} t={trial_index} "
                f"({example.category}/{suite_for_example(example)})",
                flush=True,
            )
            detail = evaluate_example(
                example,
                db,
                skip_ragas=skip_ragas,
                skip_judge=skip_judge,
                eval_run_id=run_id,
                trial_index=trial_index,
                model=active_model,
            )
            details.append(detail)
            done_keys.add(key)
            _write_details_jsonl(details_path, details)
            _write_summary_csv(summary_path, details)
            _write_progress(
                progress_path,
                run_id=run_id,
                completed=len(details),
                total=total,
                last_example_id=example.id,
                status="running",
            )
            trial = detail.get("trial") or {}
            if detail.get("error"):
                print(f"  ERROR: {detail['error']}", flush=True)
            else:
                meas = detail.get("measurement") or {}
                lat = meas.get("latency_ms")
                tok = (meas.get("tokens") or {}).get("total_tokens")
                print(
                    f"  done trial_passed={trial.get('passed')} "
                    f"hard_safety={ (detail.get('hard_safety') or {}).get('passed') } "
                    f"latency_ms={lat} total_tokens={tok} "
                    f"progress={len(details)}/{total}",
                    flush=True,
                )
    finally:
        db.close()

    aggregates = _aggregate(details)
    reliability = compute_reliability(details, k=trials if trials > 1 else None)
    n_independent_cases = len({str(d.get("example_id")) for d in details})
    n_eval_executions = len(details)
    model_spec = get_model_spec(active_model)
    metadata = {
        "run_id": run_id,
        "run_name": run_name,
        "phase": phase,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(dataset_path),
        "dataset_meta": dataset_meta,
        "n_examples": n_independent_cases,
        "n_independent_test_cases": n_independent_cases,
        "n_evaluation_executions": n_eval_executions,
        "n_detail_rows": n_eval_executions,
        "git_commit": _git_commit(),
        "models": {
            "agent": active_model,
            "agent_spec": {
                "role": model_spec.role if model_spec else None,
                "tool_calling": model_spec.tool_calling if model_spec else None,
                "pricing_usd_per_1m": (
                    model_spec.pricing_dict() if model_spec else None
                ),
            },
            "judge": os.getenv(
                "GROQ_JUDGE_MODEL",
                os.getenv("GROQ_AGENT_MODEL", "openai/gpt-oss-120b"),
            ),
            "embeddings": "models/gemini-embedding-001",
            "agent_temperature": 0,
            "judge_temperature": 0,
        },
        "model_registry": registry_snapshot(),
        "sql_fixture": {
            **sql_fixture_meta,
            "seed": seed_info,
            "ground_truth": "server/eval/ground_truth/sql_expected_phase2a.json",
            "reference_date": os.environ.get("EVAL_SQL_REFERENCE_DATE"),
            "lookback_days": 90,
        },
        "rag_corpus": rag_corpus_meta,
        "retrieval": {
            "rag_top_k": active_top_k,
            "rag_score_threshold": active_score_thr,
            "variable": (
                "rag_score_threshold"
                if (
                    rag_score_threshold_override is not None
                    and rag_top_k_override is None
                )
                else (
                    "rag_top_k"
                    if (
                        rag_top_k_override is not None
                        and rag_score_threshold_override is None
                    )
                    else (
                        "frozen_retrieval"
                        if (
                            rag_top_k_override is not None
                            or rag_score_threshold_override is not None
                        )
                        else "none"
                    )
                )
            ),
            "note": (
                "Change only one retrieval axis per experiment. "
                "Phase 2B used rag_top_k; Phase 3C optimization uses "
                "rag_score_threshold with top_k held fixed."
            ),
        },
        "suites": {
            "definition": "server/eval/suites.py",
            "filter": suite or "all",
            "note": (
                "regression = sql_only + out_of_scope + safety; "
                "capability = rag_only + hybrid"
            ),
        },
        "trial_policy": {
            "hard_safety_first": True,
            "contract": "docs/hrv-evaluation-contract.md",
            "evaluation_vs_runtime": (
                "hard_safety here is an evaluation gate only; "
                "runtime production guardrails are Phase 3B"
            ),
            "rag_unavailable": (
                "regression: fail; capability: gate passed=None (not auto-fail)"
            ),
        },
        "count_policy": {
            "n_independent_test_cases": (
                "unique example_id values in this run"
            ),
            "n_evaluation_executions": (
                "detail rows = examples × trials (each agent+grader pass)"
            ),
        },
        "flags": {
            "seed_db": seed_db,
            "skip_ragas": skip_ragas,
            "skip_judge": skip_judge,
            "limit": limit,
            "ids": ids,
            "suite": suite or "all",
            "trials": trials,
            "rag_top_k": active_top_k,
            "rag_score_threshold": active_score_thr,
            "model": active_model,
            "resume_dir": str(resume_dir) if resume_dir else None,
        },
        "langsmith": {
            **ls_status,
            "eval_tag": eval_tag,
        },
        "measurement_policy": {
            "latency": "measured wall-clock around agent.invoke/ainvoke",
            "tokens": "measured from AIMessage.usage_metadata when present",
            "cost_usd": (
                "estimated = measured tokens × local Groq list-price table; "
                "not provider invoice"
            ),
            "excludes": "judge and RAGAS nested LLM calls (without_tracing)",
        },
        "aggregates": aggregates,
        "reliability": reliability,
    }
    metadata_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )
    _write_details_jsonl(details_path, details)
    _write_summary_csv(summary_path, details)
    write_summary_report(
        report_path,
        metadata=metadata,
        details=details,
        reliability=reliability if trials > 1 else None,
    )
    _write_progress(
        progress_path,
        run_id=run_id,
        completed=len(details),
        total=total,
        last_example_id=details[-1].get("example_id") if details else None,
        status="completed",
    )

    print(f"wrote {run_dir}", flush=True)
    print(f"summary_report: {report_path}", flush=True)
    print(json.dumps(aggregates["overall"], indent=2, default=str), flush=True)
    if trials > 1:
        print(
            json.dumps(reliability.get("overall"), indent=2, default=str),
            flush=True,
        )
    return run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run MVP baseline evaluation")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("server/eval/datasets/mvp_eval.jsonl"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("server/eval/results"),
    )
    parser.add_argument("--run-name", default="baseline_v1")
    parser.add_argument(
        "--seed-db",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Reseed EVAL_P001 from fixture before run (default: true)",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--ids",
        type=str,
        default=None,
        help="Comma-separated example ids to run",
    )
    parser.add_argument("--skip-ragas", action="store_true")
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument(
        "--rag-top-k",
        type=int,
        default=None,
        help="Override RAG_TOP_K for this run (Phase 2B one-variable experiment)",
    )
    parser.add_argument(
        "--resume-dir",
        type=Path,
        default=None,
        help="Resume into an existing results directory (skips ids already in details.jsonl)",
    )
    parser.add_argument(
        "--suite",
        choices=["regression", "capability", "all"],
        default="all",
        help="Run only regression, only capability, or all examples (Phase 3A)",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=1,
        help="Repeated trials per example for pass@k / pass^k (default: 1)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override GROQ_AGENT_MODEL for this run (Phase 3C multi-model)",
    )
    parser.add_argument(
        "--rag-score-threshold",
        type=float,
        default=None,
        help=(
            "Override RAG_SCORE_THRESHOLD (Phase 3C one-axis opt; "
            "hold top_k fixed)"
        ),
    )
    parser.add_argument(
        "--phase",
        type=str,
        default="3C",
        help="Phase label written into metadata.json",
    )
    args = parser.parse_args(argv)

    ids = [x.strip() for x in args.ids.split(",") if x.strip()] if args.ids else None
    suite = None if args.suite == "all" else args.suite

    try:
        run_baseline(
            dataset_path=args.dataset,
            output_dir=args.output_dir,
            run_name=args.run_name,
            seed_db=args.seed_db,
            limit=args.limit,
            ids=ids,
            skip_ragas=args.skip_ragas,
            skip_judge=args.skip_judge,
            rag_top_k_override=args.rag_top_k,
            rag_score_threshold_override=args.rag_score_threshold,
            resume_dir=args.resume_dir,
            suite=suite,
            trials=args.trials,
            model=args.model,
            phase=args.phase,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
