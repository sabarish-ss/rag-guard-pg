"""PRIMARY interface: FastMCP server exposing rag-guard-pg tools over stdio or Streamable HTTP."""

from __future__ import annotations

import argparse
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from rag_guard.agent import ask_guarded
from rag_guard.config import Settings
from rag_guard.db import PostgresStore
from rag_guard.ingest import ingest_bytes, ingest_paths
from rag_guard.llm import build_embedder, build_llm
from rag_guard.retriever import retrieve_hybrid

_settings = Settings()
_store = PostgresStore(_settings.database_url)
_embedder = build_embedder(_settings)
_llm = build_llm(_settings)


@asynccontextmanager
async def _lifespan(_: FastMCP):
    await _store.open()
    schema_path = Path(__file__).resolve().parents[2] / "sql" / "schema.sql"
    if schema_path.exists():
        await _store.init_schema(schema_path)
    try:
        yield
    finally:
        await _store.close()


mcp = FastMCP(
    name="rag-guard-pg",
    instructions=(
        "MCP-first hybrid RAG retrieval accelerator backed by PostgreSQL + pgvector. "
        "Always pass a `namespace` to isolate data between apps/agents."
    ),
    lifespan=_lifespan,
)


@mcp.tool()
async def rag_ingest(
    namespace: str,
    path: str | None = None,
    source_id: str | None = None,
    content: str | None = None,
) -> dict[str, Any]:
    """Ingest a local file/directory path OR inline text/markdown into a namespace (idempotent)."""
    if content is not None:
        if not source_id:
            raise ValueError("source_id (e.g. 'notes.md') is required when passing inline content.")
        summary = await ingest_bytes(
            namespace=namespace,
            source_id=source_id,
            data=content.encode("utf-8"),
            store=_store,
            embedder=_embedder,
            settings=_settings,
        )
        return summary.model_dump()

    if not path:
        raise ValueError("Provide either `path` or (`source_id` + `content`).")

    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")

    skip_dirs = {".git", ".venv", "__pycache__", "node_modules"}
    paths = (
        [target]
        if target.is_file()
        else sorted(
            p
            for p in target.rglob("*")
            if p.is_file() and not any(part in skip_dirs for part in p.relative_to(target).parts)
        )
    )
    summary = await ingest_paths(
        namespace=namespace,
        paths=paths,
        store=_store,
        embedder=_embedder,
        settings=_settings,
    )
    return summary.model_dump()


@mcp.tool()
async def rag_retrieve(
    namespace: str,
    query: str,
    top_k: int = 6,
    filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return raw hybrid-ranked chunks (pgvector HNSW + tsvector GIN fused via RRF)."""
    chunks = await retrieve_hybrid(
        namespace=namespace,
        query=query,
        store=_store,
        embedder=_embedder,
        top_k=top_k,
        filters=filters,
        rrf_k=_settings.rrf_k,
    )
    return [c.model_dump() for c in chunks]


@mcp.tool()
async def rag_ask(
    namespace: str,
    query: str,
    top_k: int = 6,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run self-correcting RAG: hybrid retrieve -> grade -> rewrite (max 2) -> grounded answer or refusal."""
    result = await ask_guarded(
        namespace=namespace,
        query=query,
        store=_store,
        embedder=_embedder,
        llm=_llm,
        settings=_settings,
        top_k=top_k,
        filters=filters,
    )
    return result.model_dump()


@mcp.tool()
async def rag_list_namespaces() -> list[dict[str, Any]]:
    """List isolated app namespaces with document and chunk counts."""
    return await _store.list_namespaces()


@mcp.tool()
async def rag_eval_status() -> list[dict[str, Any]]:
    """Return the latest per-category evaluation metrics stored in `eval_runs`."""
    return await _store.get_latest_eval_status()


def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    parser = argparse.ArgumentParser(description="Run rag-guard-pg MCP server.")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()

    if args.transport == "http":
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
