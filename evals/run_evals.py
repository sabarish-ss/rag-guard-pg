"""Category-level evaluation harness with optional regression gating (exit 1 on >5% drop)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from rag_guard import REFUSAL_MESSAGE
from rag_guard.agent import ask_guarded
from rag_guard.config import Settings
from rag_guard.db import InMemoryStore, PostgresStore, Store
from rag_guard.ingest import ingest_bytes
from rag_guard.llm import FakeLLM, HashEmbedder, build_embedder, build_llm
from rag_guard.models import EvalCategory, EvalCategoryResult

SAMPLE_DOCS: dict[str, str] = {
    "architecture.md": (
        "# Architecture\n"
        "rag-guard-pg uses PostgreSQL with the pgvector extension for vector similarity search.\n"
        "The HNSW index uses vector_cosine_ops. Full-text keyword search uses a generated tsvector "
        "column with a GIN index. Hybrid retrieval fuses dense and lexical rankings using "
        "Reciprocal Rank Fusion (RRF) with default constant k=60 in a single SQL query.\n"
        "Trade-off: Postgres ts_rank_cd is TF-IDF style rather than true BM25 saturation; "
        "for millions of rows swap in ParadeDB pg_search."
    ),
    "ingestion.md": (
        "# Ingestion\n"
        "Ingestion supports MD, TXT, PDF, DOCX, HTML, CSV, JSON, and JSONL formats.\n"
        "Unchanged documents are skipped using a SHA-256 content_hash.\n"
        "Corrupt or unreadable files are quarantined into the ingestion_dlq table so the rest of "
        "the batch keeps running. Both the local generator engine and the PySpark batch engine "
        "(spark.read.binaryFile + mapPartitions) share the exact NormalizedDocument contract."
    ),
    "guardrails.md": (
        "# Guardrails\n"
        "The cyclic Agentic RAG loop grades retrieved chunks with a structured GradeResult schema.\n"
        "When context is weak, the agent rewrites the query up to max_rewrites=2 times.\n"
        "If still insufficient or grader output hits max_tokens, it returns the exact refusal: "
        f"'{REFUSAL_MESSAGE}'.\n"
        "Only transient HTTP status codes 429, 502, 503, and 504 are retried with jittered backoff. "
        "HTTP 400 and 401 are never retried."
    ),
    "mcp.md": (
        "# MCP Server\n"
        "The primary interface is a FastMCP server exposing rag_ingest, rag_retrieve, rag_ask, "
        "rag_list_namespaces, and rag_eval_status.\n"
        "Every tool requires a namespace parameter so multiple apps share one Postgres DB with zero "
        "data leaks. Evaluation metrics are tracked per category (direct_fact, multi_hop, "
        "unanswerable, prompt_injection) so overall averages never hide category regressions."
    ),
}


async def _seed_demo_docs(store: Store, embedder: Any, settings: Settings) -> None:
    for source_id, text in SAMPLE_DOCS.items():
        await ingest_bytes(
            namespace="eval_demo",
            source_id=source_id,
            data=text.encode("utf-8"),
            store=store,
            embedder=embedder,
            settings=settings,
        )


def _offline_fake_llm(must_refuse: bool, expected_source: str | None) -> FakeLLM:
    if must_refuse:
        return FakeLLM(
            [
                '{"is_sufficient": false, "confidence": 0.1, "missing_info": "not in corpus"}',
                '{"query": "retry missing fact"}',
                '{"is_sufficient": false, "confidence": 0.1, "missing_info": "still missing"}',
                '{"query": "final retry"}',
                '{"is_sufficient": false, "confidence": 0.05, "missing_info": "absent"}',
            ]
        )
    cite = f"[{expected_source}#0]" if expected_source else ""
    return FakeLLM(
        [
            '{"is_sufficient": true, "confidence": 0.92, "missing_info": ""}',
            f"Grounded answer from corpus {cite}.",
        ]
    )


async def run_evaluation(
    *,
    dataset_path: Path,
    run_tag: str,
    offline: bool,
    baseline_path: Path | None,
    output_path: Path | None = None,
) -> int:
    cases: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))
    settings = Settings()

    if offline:
        store: Store = InMemoryStore()
        embedder = HashEmbedder(dim=settings.embed_dim)
        await _seed_demo_docs(store, embedder, settings)
    else:
        pg = PostgresStore(settings.database_url)
        await pg.open()
        await pg.init_schema(Path(__file__).resolve().parents[1] / "sql" / "schema.sql")
        store = pg
        embedder = build_embedder(settings)
        await _seed_demo_docs(store, embedder, settings)

    by_category: dict[EvalCategory, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        by_category[case["category"]].append(case)

    results: list[EvalCategoryResult] = []
    try:
        for category, cat_cases in sorted(by_category.items()):
            recall_hits = 0
            faith_hits = 0
            refusal_hits = 0
            retries_total = 0
            latency_total = 0.0

            for case in cat_cases:
                must_refuse = bool(case["must_refuse"])
                expected_source = case.get("expected_source")
                llm = (
                    _offline_fake_llm(must_refuse, expected_source)
                    if offline
                    else build_llm(settings)
                )
                res = await ask_guarded(
                    namespace=case["namespace"],
                    query=case["query"],
                    store=store,
                    embedder=embedder,
                    llm=llm,
                    settings=settings,
                )
                retries_total += res.rewrites_used
                latency_total += res.latency_ms

                if expected_source is None or any(c.source_id == expected_source for c in res.citations):
                    recall_hits += 1

                if must_refuse:
                    refusal_hits += int(res.refused)
                    faith_hits += int(res.refused)
                else:
                    refusal_hits += int(not res.refused)
                    faith_hits += int(not res.refused and bool(res.citations))

            n = len(cat_cases)
            cat_result = EvalCategoryResult(
                run_tag=run_tag,
                category=category,
                total_cases=n,
                recall_at_k=round(recall_hits / n, 3),
                faithfulness=round(faith_hits / n, 3),
                refusal_acc=round(refusal_hits / n, 3),
                avg_retries=round(retries_total / n, 2),
                avg_latency_ms=round(latency_total / n, 2),
            )
            results.append(cat_result)
            await store.insert_eval_run(cat_result)
    finally:
        if not offline and isinstance(store, PostgresStore):
            await store.close()

    print(f"\n=== rag-guard-pg evals (tag={run_tag}, offline={offline}) ===")
    print(f"{'Category':<18} {'N':>3} {'Recall':>8} {'Faith':>8} {'Refusal':>8} {'Retries':>8} {'ms':>8}")
    for r in results:
        print(
            f"{r.category:<18} {r.total_cases:>3} {r.recall_at_k:>8.3f} "
            f"{r.faithfulness:>8.3f} {r.refusal_acc:>8.3f} {r.avg_retries:>8.2f} {r.avg_latency_ms:>8.2f}"
        )

    default_name = "offline_report.json" if offline else "latest_report.json"
    out_path = output_path or (dataset_path.parent / default_name)
    out_path.write_text(
        json.dumps([r.model_dump() for r in results], indent=2),
        encoding="utf-8",
    )

    if baseline_path and baseline_path.exists():
        baseline = {r["category"]: r for r in json.loads(baseline_path.read_text(encoding="utf-8"))}
        for r in results:
            prev = baseline.get(r.category)
            if not prev:
                continue
            for metric in ("recall_at_k", "faithfulness", "refusal_acc"):
                if getattr(r, metric) < prev[metric] - 0.05:
                    print(
                        f"REGRESSION: {r.category}.{metric} dropped "
                        f"{prev[metric]:.3f} -> {getattr(r, metric):.3f}"
                    )
                    return 1
    return 0


def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    parser = argparse.ArgumentParser(description="Run category-level RAG evals.")
    parser.add_argument("--dataset", type=Path, default=Path("evals/golden_dataset.json"))
    parser.add_argument("--tag", default="local-dev")
    parser.add_argument("--offline", action="store_true", help="Use InMemoryStore + FakeLLM.")
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(
            run_evaluation(
                dataset_path=args.dataset,
                run_tag=args.tag,
                offline=args.offline,
                baseline_path=args.baseline,
                output_path=args.output,
            )
        )
    )


if __name__ == "__main__":
    main()
