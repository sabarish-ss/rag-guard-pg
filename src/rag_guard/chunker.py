"""Lazy generator-based, format-aware document chunker."""

from collections.abc import Iterator

from rag_guard.models import ChunkRecord, NormalizedDocument


def _split_with_overlap(text: str, chunk_size: int, overlap: int) -> Iterator[str]:
    cleaned = text.strip()
    if not cleaned:
        return
    if len(cleaned) <= chunk_size:
        yield cleaned
        return

    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_size)
        slice_text = cleaned[start:end]
        if end < len(cleaned):
            # Prefer snapping back to a paragraph or whitespace boundary.
            para_break = slice_text.rfind("\n\n")
            space_break = slice_text.rfind(" ")
            cut = para_break if para_break > chunk_size // 2 else space_break
            if cut > chunk_size // 2:
                slice_text = slice_text[:cut]
                end = start + cut
        piece = slice_text.strip()
        if piece:
            yield piece
        if end >= len(cleaned):
            break
        start += max(1, len(slice_text) - overlap)


def chunk_document(
    doc: NormalizedDocument,
    *,
    chunk_size_chars: int = 1200,
    chunk_overlap_chars: int = 180,
) -> Iterator[ChunkRecord]:
    """Yield ChunkRecord items without materializing the entire corpus in memory."""
    chunk_index = 0
    for section in doc.sections:
        merged_meta = {
            **doc.metadata,
            **section.metadata,
            "file_format": doc.file_format,
        }
        for piece in _split_with_overlap(section.text, chunk_size_chars, chunk_overlap_chars):
            yield ChunkRecord(
                namespace=doc.namespace,
                source_id=doc.source_id,
                content_hash=doc.content_hash,
                chunk_index=chunk_index,
                content=piece,
                metadata=merged_meta,
            )
            chunk_index += 1
