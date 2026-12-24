"""Offline tests for all 8 supported formats, DLQ quarantine, SHA-256 skip, and Spark partition."""

from __future__ import annotations

import io
import json

import docx
import pymupdf
import pytest

from rag_guard.config import Settings
from rag_guard.db import InMemoryStore
from rag_guard.extractors import ExtractionError, extract_bytes
from rag_guard.ingest import ingest_bytes
from rag_guard.llm import HashEmbedder
from rag_guard.spark_ingest import process_partition_records


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(heading: str, body: str) -> bytes:
    doc = docx.Document()
    doc.add_heading(heading, level=1)
    doc.add_paragraph(body)
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "Key"
    table.rows[0].cells[1].text = "Value"
    table.rows[1].cells[0].text = "engine"
    table.rows[1].cells[1].text = "pgvector"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_extract_markdown_preserves_heading_path() -> None:
    md = b"# Intro\nWelcome text.\n## Details\npgvector HNSW details."
    doc = extract_bytes(namespace="ns", source_id="guide.md", data=md)
    assert doc.file_format == "md"
    assert len(doc.sections) == 2
    assert doc.sections[1].metadata["heading_path"] == "Intro > Details"


def test_extract_txt() -> None:
    doc = extract_bytes(namespace="ns", source_id="note.txt", data=b"Hello hybrid search.")
    assert doc.file_format == "txt"
    assert "hybrid search" in doc.sections[0].text


def test_extract_pdf_and_empty_pdf_quarantine() -> None:
    pdf_bytes = _make_pdf_bytes("pgvector HNSW cosine distance allows fast ANN search.")
    doc = extract_bytes(namespace="ns", source_id="spec.pdf", data=pdf_bytes)
    assert doc.file_format == "pdf"
    assert doc.metadata["needs_ocr"] is False
    assert doc.sections[0].metadata["page_num"] == 1

    empty_pdf = _make_pdf_bytes("")
    with pytest.raises(ExtractionError, match="needs_ocr"):
        extract_bytes(namespace="ns", source_id="scan.pdf", data=empty_pdf)


def test_extract_docx_with_table_to_markdown() -> None:
    data = _make_docx_bytes("Overview", "RAG accelerator design notes.")
    doc = extract_bytes(namespace="ns", source_id="design.docx", data=data)
    assert doc.file_format == "docx"
    combined = "\n".join(s.text for s in doc.sections)
    assert "RAG accelerator" in combined
    assert "| engine | pgvector |" in combined


def test_extract_html_strips_scripts_and_nav() -> None:
    html = b"""
    <html>
      <head><title>Test Page</title><script>alert('bad')</script></head>
      <body>
        <nav>Home | About</nav>
        <main><p>Hybrid retrieval combines BM25 and dense vectors.</p></main>
        <footer>Copyright</footer>
      </body>
    </html>
    """
    doc = extract_bytes(namespace="ns", source_id="page.html", data=html)
    assert doc.file_format == "html"
    assert doc.metadata["title"] == "Test Page"
    assert "alert" not in doc.sections[0].text
    assert "Home | About" not in doc.sections[0].text
    assert "Hybrid retrieval" in doc.sections[0].text


def test_extract_csv_json_jsonl() -> None:
    csv_doc = extract_bytes(
        namespace="ns",
        source_id="items.csv",
        data=b"id,name\n1,alpha\n2,beta\n",
    )
    assert csv_doc.file_format == "csv"
    assert "alpha" in csv_doc.sections[0].text

    json_doc = extract_bytes(
        namespace="ns",
        source_id="items.json",
        data=json.dumps([{"k": "v1"}, {"k": "v2"}]).encode("utf-8"),
    )
    assert json_doc.file_format == "json"
    assert len(json_doc.sections) == 2

    jsonl_doc = extract_bytes(
        namespace="ns",
        source_id="events.jsonl",
        data=b'{"event": "a"}\n{"event": "b"}\n',
    )
    assert jsonl_doc.file_format == "jsonl"
    assert len(jsonl_doc.sections) == 2


async def test_ingest_idempotent_hash_skip_atomic_swap_and_dlq() -> None:
    store = InMemoryStore()
    embedder = HashEmbedder(dim=64)
    settings = Settings(embed_dim=64)

    first = await ingest_bytes(
        namespace="app_a",
        source_id="doc.md",
        data=b"# V1\nInitial content about pgvector.",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    assert first.ingested == 1
    assert first.skipped_unchanged == 0

    second = await ingest_bytes(
        namespace="app_a",
        source_id="doc.md",
        data=b"# V1\nInitial content about pgvector.",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    assert second.ingested == 0
    assert second.skipped_unchanged == 1

    updated = await ingest_bytes(
        namespace="app_a",
        source_id="doc.md",
        data=b"# V2\nUpdated content about HNSW.",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    assert updated.ingested == 1

    bad = await ingest_bytes(
        namespace="app_a",
        source_id="corrupt.pdf",
        data=b"not a real pdf",
        store=store,
        embedder=embedder,
        settings=settings,
    )
    assert bad.quarantined == 1
    assert len(store.dlq) == 1
    assert store.dlq[0].error_stage == "extract"


def test_spark_partition_processor_emits_chunks_and_dlq() -> None:
    outputs = list(
        process_partition_records(
            [
                ("/lake/a.md", b"# Spark\nBatch extraction works cleanly."),
                ("/lake/b.xyz", b"unsupported format"),
            ],
            namespace="bulk",
        )
    )
    chunk_rows = [r for r in outputs if r["record_type"] == "chunk"]
    dlq_rows = [r for r in outputs if r["record_type"] == "dlq"]
    assert len(chunk_rows) == 1
    assert len(dlq_rows) == 1
    assert dlq_rows[0]["source_id"] == "b.xyz"
