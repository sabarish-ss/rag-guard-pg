"""Local streaming ingestion engine with SHA-256 skip, bounded embeds, atomic swap, and DLQ."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rag_guard.chunker import chunk_document
from rag_guard.config import Settings
from rag_guard.db import Store
from rag_guard.extractors import ExtractionError, extract_bytes, extract_file
from rag_guard.llm import EmbeddingProvider
from rag_guard.models import ChunkRecord, DLQRecord, IngestSummary, NormalizedDocument


async def _embed_bounded(
    chunks: list[ChunkRecord],
    embedder: EmbeddingProvider,
    *,
    batch_size: int,
    max_concurrency: int,
) -> list[list[float]]:
    batches = [chunks[i : i + batch_size] for i in range(0, len(chunks), batch_size)]
    sem = asyncio.Semaphore(max_concurrency)

    async def _run_batch(batch: list[ChunkRecord]) -> list[list[float]]:
        async with sem:
            return await embedder.embed([c.content for c in batch])

    results = await asyncio.gather(*(_run_batch(b) for b in batches))
    flat: list[list[float]] = []
    for group in results:
        flat.extend(group)
    return flat


async def _quarantine(
    store: Store,
    *,
    summary: IngestSummary,
    namespace: str,
    source_id: str,
    file_format: str,
    stage: str,
    error_msg: str,
    retryable: bool = False,
) -> None:
    record = DLQRecord(
        namespace=namespace,
        source_id=source_id,
        file_format=file_format,
        error_stage=stage,  # type: ignore[arg-type]
        error_msg=error_msg,
        retryable=retryable,
    )
    await store.insert_dlq(record)
    summary.quarantined += 1
    summary.errors.append(
        {"source_id": source_id, "stage": stage, "error": error_msg, "retryable": retryable}
    )


async def ingest_document(
    doc: NormalizedDocument,
    *,
    store: Store,
    embedder: EmbeddingProvider,
    settings: Settings,
    summary: IngestSummary,
) -> None:
    """Ingest a single NormalizedDocument idempotently into the store."""
    existing_hash = await store.get_content_hash(doc.namespace, doc.source_id)
    if existing_hash == doc.content_hash:
        summary.skipped_unchanged += 1
        return

    try:
        chunks = list(
            chunk_document(
                doc,
                chunk_size_chars=settings.chunk_size_chars,
                chunk_overlap_chars=settings.chunk_overlap_chars,
            )
        )
    except Exception as exc:
        await _quarantine(
            store,
            summary=summary,
            namespace=doc.namespace,
            source_id=doc.source_id,
            file_format=doc.file_format,
            stage="chunk",
            error_msg=str(exc),
        )
        return

    if not chunks:
        await _quarantine(
            store,
            summary=summary,
            namespace=doc.namespace,
            source_id=doc.source_id,
            file_format=doc.file_format,
            stage="chunk",
            error_msg="Document produced zero chunks.",
        )
        return

    try:
        embeddings = await _embed_bounded(
            chunks,
            embedder,
            batch_size=settings.embed_batch_size,
            max_concurrency=settings.embed_max_concurrency,
        )
    except Exception as exc:
        await _quarantine(
            store,
            summary=summary,
            namespace=doc.namespace,
            source_id=doc.source_id,
            file_format=doc.file_format,
            stage="embed",
            error_msg=str(exc),
            retryable=True,
        )
        return

    try:
        written = await store.atomic_swap_chunks(doc.namespace, doc.source_id, chunks, embeddings)
    except Exception as exc:
        await _quarantine(
            store,
            summary=summary,
            namespace=doc.namespace,
            source_id=doc.source_id,
            file_format=doc.file_format,
            stage="db",
            error_msg=str(exc),
            retryable=True,
        )
        return

    summary.ingested += 1
    summary.chunks_written += written


async def ingest_bytes(
    *,
    namespace: str,
    source_id: str,
    data: bytes,
    store: Store,
    embedder: EmbeddingProvider,
    settings: Settings,
    extra_metadata: dict[str, Any] | None = None,
) -> IngestSummary:
    summary = IngestSummary(namespace=namespace)
    try:
        doc = await asyncio.to_thread(
            extract_bytes,
            namespace=namespace,
            source_id=source_id,
            data=data,
            extra_metadata=extra_metadata,
        )
    except ExtractionError as exc:
        await _quarantine(
            store,
            summary=summary,
            namespace=namespace,
            source_id=source_id,
            file_format=Path(source_id).suffix.lstrip(".").lower() or "unknown",
            stage=exc.stage,
            error_msg=str(exc),
            retryable=exc.retryable,
        )
        return summary

    await ingest_document(doc, store=store, embedder=embedder, settings=settings, summary=summary)
    return summary


async def ingest_paths(
    *,
    namespace: str,
    paths: Iterable[Path],
    store: Store,
    embedder: EmbeddingProvider,
    settings: Settings,
) -> IngestSummary:
    summary = IngestSummary(namespace=namespace)
    for path in paths:
        if not path.is_file():
            continue
        try:
            doc = await asyncio.to_thread(extract_file, namespace=namespace, file_path=path)
        except ExtractionError as exc:
            await _quarantine(
                store,
                summary=summary,
                namespace=namespace,
                source_id=path.name,
                file_format=path.suffix.lstrip(".").lower() or "unknown",
                stage=exc.stage,
                error_msg=str(exc),
                retryable=exc.retryable,
            )
            continue

        await ingest_document(
            doc, store=store, embedder=embedder, settings=settings, summary=summary
        )
    return summary
