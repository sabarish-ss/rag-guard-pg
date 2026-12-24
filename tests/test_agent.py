"""Offline tests for cyclic Agentic RAG loop, rewrite retries, refusal, and max_tokens guard."""

from __future__ import annotations

from rag_guard import REFUSAL_MESSAGE
from rag_guard.agent import ask_guarded
from rag_guard.config import Settings
from rag_guard.db import InMemoryStore
from rag_guard.ingest import ingest_bytes
from rag_guard.llm import FakeLLM, HashEmbedder, LLMResponse


async def _make_store() -> tuple[InMemoryStore, HashEmbedder, Settings]:
    store = InMemoryStore()
    embedder = HashEmbedder(dim=64)
    settings = Settings(embed_dim=64, max_rewrites=2)
    await ingest_bytes(
        namespace="kb",
        source_id="rag.md",
        data=b"# Hybrid RAG\nDefault RRF constant k is 60 with HNSW cosine distance.",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    return store, embedder, settings


async def test_ask_succeeds_with_citations_on_first_pass() -> None:
    store, embedder, settings = await _make_store()
    llm = FakeLLM(
        [
            '{"is_sufficient": true, "confidence": 0.95, "missing_info": ""}',
            "The default RRF constant k is 60 [rag.md#0].",
        ]
    )
    res = await ask_guarded(
        namespace="kb",
        query="What is the default RRF constant?",
        store=store,
        embedder=embedder,
        llm=llm,
        settings=settings,
    )
    assert res.refused is False
    assert res.rewrites_used == 0
    assert "60" in res.answer
    assert res.citations[0].source_id == "rag.md"


async def test_ask_rewrites_once_then_answers() -> None:
    store, embedder, settings = await _make_store()
    llm = FakeLLM(
        [
            '{"is_sufficient": false, "confidence": 0.2, "missing_info": "RRF constant value"}',
            '{"query": "RRF constant k 60 HNSW"}',
            '{"is_sufficient": true, "confidence": 0.9, "missing_info": ""}',
            "RRF uses k=60 [rag.md#0].",
        ]
    )
    res = await ask_guarded(
        namespace="kb",
        query="What constant does fusion use?",
        store=store,
        embedder=embedder,
        llm=llm,
        settings=settings,
    )
    assert res.refused is False
    assert res.rewrites_used == 1
    assert res.final_query == "RRF constant k 60 HNSW"


async def test_ask_exhausts_rewrites_and_refuses_verbatim() -> None:
    store, embedder, settings = await _make_store()
    llm = FakeLLM(
        [
            '{"is_sufficient": false, "confidence": 0.1, "missing_info": "absent"}',
            '{"query": "retry 1"}',
            '{"is_sufficient": false, "confidence": 0.1, "missing_info": "absent"}',
            '{"query": "retry 2"}',
            '{"is_sufficient": false, "confidence": 0.05, "missing_info": "absent"}',
        ]
    )
    res = await ask_guarded(
        namespace="kb",
        query="What is the Kafka topic name?",
        store=store,
        embedder=embedder,
        llm=llm,
        settings=settings,
    )
    assert res.refused is True
    assert res.rewrites_used == 2
    assert res.answer == REFUSAL_MESSAGE
    assert res.citations == []


async def test_max_tokens_truncation_triggers_safe_refusal() -> None:
    store, embedder, settings = await _make_store()
    llm = FakeLLM(
        [
            '{"is_sufficient": true, "confidence": 0.9, "missing_info": ""}',
            LLMResponse(text="Truncated partial answer...", stop_reason="max_tokens"),
        ]
    )
    res = await ask_guarded(
        namespace="kb",
        query="What is the default RRF constant?",
        store=store,
        embedder=embedder,
        llm=llm,
        settings=settings,
    )
    assert res.refused is True
    assert res.answer == REFUSAL_MESSAGE
