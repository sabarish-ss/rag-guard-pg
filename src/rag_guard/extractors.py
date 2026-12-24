"""Format-aware document extraction registry returning NormalizedDocument."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Callable

from bs4 import BeautifulSoup

from rag_guard.models import DocumentSection, ErrorStage, FileFormat, NormalizedDocument

MIN_PDF_TEXT_CHARS = 25

EXT_TO_FORMAT: dict[str, FileFormat] = {
    ".md": "md",
    ".markdown": "md",
    ".txt": "txt",
    ".pdf": "pdf",
    ".docx": "docx",
    ".html": "html",
    ".htm": "html",
    ".csv": "csv",
    ".json": "json",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
}


class ExtractionError(Exception):
    """Structured extraction failure routed to ingestion_dlq."""

    def __init__(
        self,
        message: str,
        *,
        stage: ErrorStage = "extract",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.stage = stage
        self.retryable = retryable


def detect_format(source_id: str) -> FileFormat:
    suffix = Path(source_id).suffix.lower()
    fmt = EXT_TO_FORMAT.get(suffix)
    if fmt is None:
        supported = ", ".join(sorted(EXT_TO_FORMAT))
        raise ExtractionError(f"Unsupported extension '{suffix}'. Supported: {supported}")
    return fmt


def compute_content_hash(sections: tuple[DocumentSection, ...]) -> str:
    hasher = hashlib.sha256()
    for section in sections:
        hasher.update(section.text.encode("utf-8", errors="ignore"))
        hasher.update(b"\n---\n")
    return hasher.hexdigest()


# -------------------- FORMAT EXTRACTORS --------------------


def _decode_utf8(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ExtractionError(f"Invalid UTF-8 encoding: {exc}") from exc


def _extract_markdown(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    text = _decode_utf8(data)
    sections: list[DocumentSection] = []
    heading_stack: list[str] = []
    buffer: list[str] = []
    start_line = 1

    def flush(end_line: int) -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append(
                DocumentSection(
                    text=body,
                    metadata={
                        "heading_path": " > ".join(heading_stack) if heading_stack else "",
                        "line_range": f"{start_line}-{end_line}",
                    },
                )
            )
        buffer.clear()

    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            hashes = len(stripped) - len(stripped.lstrip("#"))
            if 1 <= hashes <= 6 and (len(stripped) == hashes or stripped[hashes] == " "):
                flush(max(start_line, line_no - 1))
                title = stripped[hashes:].strip()
                heading_stack = heading_stack[: hashes - 1]
                heading_stack.append(title)
                start_line = line_no
                buffer.append(line)
                continue
        buffer.append(line)

    flush(max(start_line, len(text.splitlines())))
    return tuple(sections), {"format": "md"}


def _extract_text(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    text = _decode_utf8(data).strip()
    if not text:
        raise ExtractionError("Text document is empty.")
    return (DocumentSection(text=text, metadata={"line_range": f"1-{len(text.splitlines())}"}),), {
        "format": "txt"
    }


def _extract_pdf(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    try:
        import pymupdf
    except ImportError as exc:
        raise ExtractionError("pymupdf is not installed.", retryable=False) from exc

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtractionError(f"Corrupt or unreadable PDF: {exc}") from exc

    try:
        if doc.needs_pass:
            raise ExtractionError("PDF is password-protected.")
        total_pages = doc.page_count
        sections: list[DocumentSection] = []
        total_chars = 0
        for idx, page in enumerate(doc, start=1):
            page_text = (page.get_text("text") or "").strip()
            total_chars += len(page_text)
            if page_text:
                sections.append(
                    DocumentSection(
                        text=page_text,
                        metadata={"page_num": idx, "total_pages": total_pages},
                    )
                )
        needs_ocr = total_chars < MIN_PDF_TEXT_CHARS
        if not sections:
            raise ExtractionError("PDF contains no extractable text (needs_ocr=true).")
        return tuple(sections), {
            "format": "pdf",
            "total_pages": total_pages,
            "needs_ocr": needs_ocr,
        }
    finally:
        doc.close()


def _table_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    header = " | ".join(rows[0])
    sep = " | ".join("---" for _ in rows[0])
    body = [" | ".join(r) for r in rows[1:]]
    return "\n".join([f"| {header} |", f"| {sep} |", *(f"| {line} |" for line in body)])


def _extract_docx(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    try:
        import docx
    except ImportError as exc:
        raise ExtractionError("python-docx is not installed.") from exc

    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Corrupt or unreadable DOCX: {exc}") from exc

    sections: list[DocumentSection] = []
    current_title = ""
    buf: list[str] = []

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            sections.append(DocumentSection(text=text, metadata={"section_title": current_title}))
        buf.clear()

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        if "heading" in style_name:
            flush()
            current_title = text
        buf.append(text)
    flush()

    for table_idx, table in enumerate(doc.tables, start=1):
        rows = [[cell.text.replace("\n", " ").strip() for cell in row.cells] for row in table.rows]
        md_table = _table_to_markdown(rows)
        if md_table:
            sections.append(
                DocumentSection(
                    text=md_table,
                    metadata={"section_title": current_title, "table_index": table_idx},
                )
            )

    if not sections:
        raise ExtractionError("DOCX contains no extractable text.")
    return tuple(sections), {"format": "docx"}


def _extract_html(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    raw = _decode_utf8(data)
    soup = BeautifulSoup(raw, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside"]):
        tag.decompose()
    text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    if not text:
        raise ExtractionError("HTML contains no readable body text.")
    return (DocumentSection(text=text, metadata={"title": title}),), {
        "format": "html",
        "title": title,
    }


def _extract_csv(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    text = _decode_utf8(data)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ExtractionError("CSV has no header row.")
    rows = list(reader)
    if not rows:
        raise ExtractionError("CSV has no data rows.")
    sections: list[DocumentSection] = []
    batch_size = 10
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        lines = [" | ".join(f"{k}: {v}" for k, v in row.items()) for row in batch]
        sections.append(
            DocumentSection(
                text="\n".join(lines),
                metadata={
                    "row_range": f"{start + 1}-{start + len(batch)}",
                    "schema_keys": list(reader.fieldnames),
                },
            )
        )
    return tuple(sections), {"format": "csv", "row_count": len(rows)}


def _extract_json(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    raw = _decode_utf8(data)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Invalid JSON: {exc}") from exc

    if isinstance(parsed, list):
        sections = [
            DocumentSection(
                text=json.dumps(item, ensure_ascii=False),
                metadata={
                    "row_range": f"{idx}-{idx}",
                    "schema_keys": list(item.keys()) if isinstance(item, dict) else [],
                },
            )
            for idx, item in enumerate(parsed, start=1)
        ]
        if not sections:
            raise ExtractionError("JSON array is empty.")
        return tuple(sections), {"format": "json", "record_count": len(sections)}

    schema_keys = list(parsed.keys()) if isinstance(parsed, dict) else []
    return (
        DocumentSection(
            text=json.dumps(parsed, ensure_ascii=False, indent=2),
            metadata={"schema_keys": schema_keys},
        ),
    ), {"format": "json", "record_count": 1}


def _extract_jsonl(data: bytes) -> tuple[tuple[DocumentSection, ...], dict[str, Any]]:
    raw = _decode_utf8(data)
    sections: list[DocumentSection] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ExtractionError(f"Invalid JSONL at line {line_no}: {exc}") from exc
        sections.append(
            DocumentSection(
                text=json.dumps(obj, ensure_ascii=False),
                metadata={
                    "row_range": f"{line_no}-{line_no}",
                    "schema_keys": list(obj.keys()) if isinstance(obj, dict) else [],
                },
            )
        )
    if not sections:
        raise ExtractionError("JSONL contains no records.")
    return tuple(sections), {"format": "jsonl", "record_count": len(sections)}


ExtractorFn = Callable[[bytes], tuple[tuple[DocumentSection, ...], dict[str, Any]]]

EXTRACTORS: dict[FileFormat, ExtractorFn] = {
    "md": _extract_markdown,
    "txt": _extract_text,
    "pdf": _extract_pdf,
    "docx": _extract_docx,
    "html": _extract_html,
    "csv": _extract_csv,
    "json": _extract_json,
    "jsonl": _extract_jsonl,
}


# -------------------- PUBLIC API --------------------


def extract_bytes(
    *,
    namespace: str,
    source_id: str,
    data: bytes,
    extra_metadata: dict[str, Any] | None = None,
) -> NormalizedDocument:
    """Parse raw file bytes into a canonical NormalizedDocument."""
    file_format = detect_format(source_id)
    extractor = EXTRACTORS[file_format]
    sections, fmt_meta = extractor(data)
    if not sections:
        raise ExtractionError(f"No content extracted from '{source_id}'.")

    merged_meta = {**fmt_meta, **(extra_metadata or {})}
    return NormalizedDocument(
        namespace=namespace,
        source_id=source_id,
        file_format=file_format,
        content_hash=compute_content_hash(sections),
        sections=sections,
        metadata=merged_meta,
    )


def extract_file(
    *,
    namespace: str,
    file_path: Path,
    source_id: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> NormalizedDocument:
    resolved_id = source_id or file_path.name
    try:
        data = file_path.read_bytes()
    except OSError as exc:
        raise ExtractionError(f"Could not read '{file_path}': {exc}", retryable=True) from exc
    return extract_bytes(
        namespace=namespace,
        source_id=resolved_id,
        data=data,
        extra_metadata=extra_metadata,
    )
