"""Shared Pydantic contracts and internal frozen dataclasses."""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

FileFormat = Literal["md", "txt", "pdf", "docx", "html", "csv", "json", "jsonl"]
ErrorStage = Literal["extract", "chunk", "embed", "db"]
EvalCategory = Literal["direct_fact", "multi_hop", "unanswerable", "prompt_injection"]


@dataclass(frozen=True)
class DocumentSection:
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedDocument:
    """Single contract shared by both local generator and Spark batch extractors."""

    namespace: str
    source_id: str
    file_format: FileFormat
    content_hash: str
    sections: tuple[DocumentSection, ...]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChunkRecord:
    namespace: str
    source_id: str
    content_hash: str
    chunk_index: int
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


class RetrievedChunk(BaseModel):
    id: int
    namespace: str
    source_id: str
    chunk_index: int
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    dense_score: float = 0.0
    lexical_score: float = 0.0
    rrf_score: float = 0.0


class GradeResult(BaseModel):
    """Structured grader output guiding the cyclic retry / refusal loop."""

    is_sufficient: bool = Field(
        description="True ONLY if the provided chunks contain enough facts to answer the query."
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence between 0.0 and 1.0 that the chunks ground an accurate answer.",
    )
    missing_info: str = Field(
        default="",
        description="Short phrase describing what fact is missing when is_sufficient is False.",
    )


class RewrittenQuery(BaseModel):
    """Structured query rewrite output for weak-context retries."""

    query: str = Field(description="Sharper search query using exact keywords and synonyms.")


class AskResult(BaseModel):
    query: str
    final_query: str
    answer: str
    refused: bool
    rewrites_used: int
    citations: list[RetrievedChunk] = Field(default_factory=list)
    trace: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float


class IngestSummary(BaseModel):
    namespace: str
    ingested: int = 0
    skipped_unchanged: int = 0
    quarantined: int = 0
    chunks_written: int = 0
    errors: list[dict[str, Any]] = Field(default_factory=list)


class DLQRecord(BaseModel):
    namespace: str
    source_id: str
    file_format: str
    error_stage: ErrorStage
    error_msg: str
    retryable: bool = False


class EvalCategoryResult(BaseModel):
    run_tag: str
    category: EvalCategory
    total_cases: int
    recall_at_k: float
    faithfulness: float
    refusal_acc: float
    avg_retries: float
    avg_latency_ms: float
