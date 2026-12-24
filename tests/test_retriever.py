"""Offline tests for hybrid RRF ranking, namespace isolation, and JSONB metadata filters."""

from __future__ import annotations

from rag_guard.config import Settings
from rag_guard.db import InMemoryStore
from rag_guard.ingest import ingest_bytes
from rag_guard.llm import HashEmbedder
from rag_guard.retriever import retrieve_hybrid


async def test_namespace_isolation_prevents_cross_app_bleed() -> None:
    store = InMemoryStore()
    embedder = HashEmbedder(dim=64)
    settings = Settings(embed_dim=64)

    await ingest_bytes(
        namespace="app_hr",
        source_id="hr.md",
        data=b"# Policy\nAnnual leave policy is 24 days.",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    await ingest_bytes(
        namespace="app_eng",
        source_id="eng.md",
        data=b"# Runbook\nPostgres pgvector HNSW index rebuild steps.",
        store=store,
        embedder=embedder,
        settings=settings,
    )

    hr_hits = await retrieve_hybrid(
        namespace="app_hr",
        query="pgvector HNSW",
        store=store,
        embedder=embedder,
    )
    assert all(c.namespace == "app_hr" for c in hr_hits)
    assert all(c.source_id != "eng.md" for c in hr_hits)

    namespaces = await store.list_namespaces()
    assert [n["namespace"] for n in namespaces] == ["app_eng", "app_hr"]


async def test_metadata_filter_narrows_results() -> None:
    store = InMemoryStore()
    embedder = HashEmbedder(dim=64)
    settings = Settings(embed_dim=64)

    await ingest_bytes(
        namespace="docs",
        source_id="v1.md",
        data=b"Deployment guide for version one.",
        store=store,
        embedder=embedder,
        settings=settings,
        extra_metadata={"version": "v1"},
    )
    await ingest_bytes(
        namespace="docs",
        source_id="v2.md",
        data=b"Deployment guide for version two.",
        store=store,
        embedder=embedder,
        settings=settings,
        extra_metadata={"version": "v2"},
    )

    hits = await retrieve_hybrid(
        namespace="docs",
        query="deployment guide",
        store=store,
        embedder=embedder,
        filters={"version": "v2"},
    )
    assert len(hits) == 1
    assert hits[0].source_id == "v2.md"
