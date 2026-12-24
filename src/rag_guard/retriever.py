"""Hybrid SQL retriever combining pgvector cosine distance + tsvector rank via RRF."""

from __future__ import annotations

from typing import Any

from rag_guard.db import Store
from rag_guard.llm import EmbeddingProvider
from rag_guard.models import RetrievedChunk


async def retrieve_hybrid(
    *,
    namespace: str,
    query: str,
    store: Store,
    embedder: EmbeddingProvider,
    top_k: int = 6,
    filters: dict[str, Any] | None = None,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    query_vec = (await embedder.embed([query]))[0]
    return await store.hybrid_search(
        namespace=namespace,
        query_text=query,
        query_embedding=query_vec,
        top_k=top_k,
        filters=filters,
        rrf_k=rrf_k,
    )
