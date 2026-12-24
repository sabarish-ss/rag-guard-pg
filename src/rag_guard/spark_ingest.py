"""PySpark batch extraction engine sharing the exact NormalizedDocument contract.

- `process_partition_records(...)` is pure Python (unit-testable without Java/Spark).
- `run_spark_ingest(...)` runs `spark.read.binaryFile` + `mapPartitions` for bulk backfills.
  Install optional extra: `uv pip install -e ".[spark]"` (requires Java 17+).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from rag_guard.chunker import chunk_document
from rag_guard.extractors import ExtractionError, extract_bytes


def process_partition_records(
    records: Iterable[tuple[str, bytes]],
    *,
    namespace: str,
    chunk_size_chars: int = 1200,
    chunk_overlap_chars: int = 180,
) -> Iterator[dict[str, Any]]:
    """Transform `(source_path, raw_bytes)` records into chunk or DLQ dicts inside a Spark partition."""
    for source_path, raw_bytes in records:
        source_id = Path(source_path).name
        try:
            doc = extract_bytes(namespace=namespace, source_id=source_id, data=raw_bytes)
            for chunk in chunk_document(
                doc,
                chunk_size_chars=chunk_size_chars,
                chunk_overlap_chars=chunk_overlap_chars,
            ):
                yield {
                    "record_type": "chunk",
                    "namespace": chunk.namespace,
                    "source_id": chunk.source_id,
                    "content_hash": chunk.content_hash,
                    "chunk_index": chunk.chunk_index,
                    "content": chunk.content,
                    "metadata_json": json.dumps(chunk.metadata),
                }
        except ExtractionError as exc:
            yield {
                "record_type": "dlq",
                "namespace": namespace,
                "source_id": source_id,
                "file_format": Path(source_id).suffix.lstrip(".").lower() or "unknown",
                "error_stage": exc.stage,
                "error_msg": str(exc)[:1000],
                "retryable": exc.retryable,
            }


def run_spark_ingest(
    *,
    input_glob: str,
    namespace: str,
    output_parquet: str,
    dlq_parquet: str,
    chunk_size_chars: int = 1200,
    chunk_overlap_chars: int = 180,
) -> None:
    """Distributed PySpark batch extraction entrypoint writing chunks + DLQ Parquet datasets."""
    try:
        from pyspark.sql import SparkSession
    except ImportError as exc:
        raise RuntimeError(
            "PySpark is not installed. Run: uv pip install -e '.[spark]'"
        ) from exc

    spark = SparkSession.builder.appName("rag-guard-pg-spark-ingest").getOrCreate()
    try:
        raw_df = spark.read.format("binaryFile").load(input_glob).select("path", "content")

        def _mapper(partition: Iterable[Any]) -> Iterator[dict[str, Any]]:
            pairs = ((row.path, bytes(row.content)) for row in partition)
            yield from process_partition_records(
                pairs,
                namespace=namespace,
                chunk_size_chars=chunk_size_chars,
                chunk_overlap_chars=chunk_overlap_chars,
            )

        out_df = spark.createDataFrame(raw_df.rdd.mapPartitions(_mapper))
        out_df.filter(out_df.record_type == "chunk").drop("record_type").write.mode(
            "overwrite"
        ).parquet(output_parquet)
        out_df.filter(out_df.record_type == "dlq").drop("record_type").write.mode(
            "overwrite"
        ).parquet(dlq_parquet)
    finally:
        spark.stop()
