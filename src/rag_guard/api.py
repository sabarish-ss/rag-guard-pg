"""OPTIONAL thin FastAPI HTTP/SSE adapter for non-MCP web/mobile frontends."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from rag_guard.agent import ask_guarded
from rag_guard.config import Settings
from rag_guard.db import PostgresStore
from rag_guard.ingest import ingest_bytes
from rag_guard.llm import build_embedder, build_llm
from rag_guard.retriever import retrieve_hybrid

_settings = Settings()
_store = PostgresStore(_settings.database_url)
_embedder = build_embedder(_settings)
_llm = build_llm(_settings)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    await _store.open()
    schema_path = Path(__file__).resolve().parents[2] / "sql" / "schema.sql"
    if schema_path.exists():
        await _store.init_schema(schema_path)
    try:
        yield
    finally:
        await _store.close()


app = FastAPI(title="rag-guard-pg", version="0.1.0", lifespan=_lifespan)


class IngestRequest(BaseModel):
    namespace: str = Field(min_length=1, max_length=128)
    source_id: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrieveRequest(BaseModel):
    namespace: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=6, ge=1, le=50)
    filters: dict[str, Any] | None = None


@app.get("/health")
async def health() -> dict[str, Any]:
    ok = await _store.healthcheck()
    return {"status": "ok" if ok else "degraded"}


@app.post("/v1/ingest")
async def v1_ingest(req: IngestRequest) -> dict[str, Any]:
    summary = await ingest_bytes(
        namespace=req.namespace,
        source_id=req.source_id,
        data=req.content.encode("utf-8"),
        store=_store,
        embedder=_embedder,
        settings=_settings,
        extra_metadata=req.metadata,
    )
    return summary.model_dump()


@app.post("/v1/retrieve")
async def v1_retrieve(req: RetrieveRequest) -> list[dict[str, Any]]:
    chunks = await retrieve_hybrid(
        namespace=req.namespace,
        query=req.query,
        store=_store,
        embedder=_embedder,
        top_k=req.top_k,
        filters=req.filters,
        rrf_k=_settings.rrf_k,
    )
    return [c.model_dump() for c in chunks]


def _sse(event: str, payload: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@app.post("/v1/ask")
async def v1_ask_sse(req: RetrieveRequest) -> StreamingResponse:
    async def _stream() -> AsyncIterator[str]:
        yield _sse("status", {"stage": "retrieving_and_grading"})
        result = await ask_guarded(
            namespace=req.namespace,
            query=req.query,
            store=_store,
            embedder=_embedder,
            llm=_llm,
            settings=_settings,
            top_k=req.top_k,
            filters=req.filters,
        )
        for step in result.trace:
            yield _sse("trace", step)
        yield _sse("citations", [c.model_dump() for c in result.citations])
        yield _sse(
            "answer",
            {
                "answer": result.answer,
                "refused": result.refused,
                "rewrites_used": result.rewrites_used,
                "latency_ms": result.latency_ms,
            },
        )
        yield _sse("done", {"ok": True})

    return StreamingResponse(_stream(), media_type="text/event-stream")


def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run("rag_guard.api:app", host="127.0.0.1", port=8000, reload=False)
