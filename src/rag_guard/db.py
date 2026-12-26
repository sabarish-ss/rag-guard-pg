"""Database layer: PostgreSQL + pgvector hybrid RRF store and in-memory test fake."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from rag_guard.models import (
    ChunkRecord,
    DLQRecord,
    EvalCategoryResult,
    RetrievedChunk,
)

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool


class Store(Protocol):
    async def get_content_hash(self, namespace: str, source_id: str) -> str | None: ...
    async def atomic_swap_chunks(
        self,
        namespace: str,
        source_id: str,
        chunks: list[ChunkRecord],
        embeddings: list[list[float]],
    ) -> int: ...
    async def insert_dlq(self, record: DLQRecord) -> None: ...
    async def hybrid_search(
        self,
        *,
        namespace: str,
        query_text: str,
        query_embedding: list[float],
        top_k: int,
        filters: dict[str, Any] | None = None,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]: ...
    async def list_namespaces(self) -> list[dict[str, Any]]: ...
    async def insert_eval_run(self, result: EvalCategoryResult) -> None: ...
    async def get_latest_eval_status(self) -> list[dict[str, Any]]: ...


# -------------------- POSTGRES + PGVECTOR STORE --------------------

HYBRID_RRF_SQL = """
WITH filtered AS (
    SELECT id, namespace, source_id, chunk_index, content, metadata, embedding, tsv
    FROM chunks
    WHERE namespace = %(namespace)s
      AND (%(filters)s::jsonb IS NULL OR metadata @> %(filters)s::jsonb)
),
dense AS (
    SELECT
        id,
        1.0 - (embedding <=> %(query_embedding)s::vector) AS dense_score,
        ROW_NUMBER() OVER (ORDER BY embedding <=> %(query_embedding)s::vector) AS r
    FROM filtered
    ORDER BY embedding <=> %(query_embedding)s::vector
    LIMIT %(candidate_k)s
),
lexical AS (
    SELECT
        id,
        ts_rank_cd(tsv, plainto_tsquery('english', %(query_text)s)) AS lexical_score,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(tsv, plainto_tsquery('english', %(query_text)s)) DESC
        ) AS r
    FROM filtered
    WHERE tsv @@ plainto_tsquery('english', %(query_text)s)
    ORDER BY lexical_score DESC
    LIMIT %(candidate_k)s
),
fused AS (
    SELECT
        COALESCE(d.id, l.id) AS id,
        COALESCE(d.dense_score, 0.0) AS dense_score,
        COALESCE(l.lexical_score, 0.0) AS lexical_score,
        COALESCE(1.0 / (%(rrf_k)s + d.r), 0.0)
            + COALESCE(1.0 / (%(rrf_k)s + l.r), 0.0) AS rrf_score
    FROM dense d
    FULL OUTER JOIN lexical l ON d.id = l.id
)
SELECT
    f.id,
    f.namespace,
    f.source_id,
    f.chunk_index,
    f.content,
    f.metadata,
    fused.dense_score,
    fused.lexical_score,
    fused.rrf_score
FROM fused
JOIN filtered f ON f.id = fused.id
ORDER BY fused.rrf_score DESC
LIMIT %(top_k)s;
"""


class PostgresStore:
    """Async psycopg3 pool backed by PostgreSQL + pgvector."""

    def __init__(self, database_url: str, *, min_size: int = 1, max_size: int = 8) -> None:
        self._database_url = database_url
        self._pool: AsyncConnectionPool | None = None
        self._min_size = min_size
        self._max_size = max_size

    async def open(self) -> None:
        from pgvector.psycopg import register_vector_async
        from psycopg_pool import AsyncConnectionPool

        async def _configure(conn: Any) -> None:
            await register_vector_async(conn)

        self._pool = AsyncConnectionPool(
            conninfo=self._database_url,
            min_size=self._min_size,
            max_size=self._max_size,
            configure=_configure,
            open=False,
        )
        await self._pool.open()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("PostgresStore is not open. Call await store.open() first.")
        return self._pool

    async def init_schema(self, schema_path: Path) -> None:
        sql = schema_path.read_text(encoding="utf-8")
        async with self.pool.connection() as conn:
            await conn.execute(sql)

    async def healthcheck(self) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute("SELECT 1;")
            row = await cur.fetchone()
            return bool(row and row[0] == 1)

    async def get_content_hash(self, namespace: str, source_id: str) -> str | None:
        sql = """
            SELECT content_hash FROM chunks
            WHERE namespace = %s AND source_id = %s
            LIMIT 1;
        """
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, (namespace, source_id))
            row = await cur.fetchone()
            return str(row[0]) if row else None

    async def atomic_swap_chunks(
        self,
        namespace: str,
        source_id: str,
        chunks: list[ChunkRecord],
        embeddings: list[list[float]],
    ) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings lengths must match.")
        if not chunks:
            return 0

        async with self.pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        "DELETE FROM chunks WHERE namespace = %s AND source_id = %s;",
                        (namespace, source_id),
                    )
                    rows = [
                        (
                            c.namespace,
                            c.source_id,
                            c.content_hash,
                            c.chunk_index,
                            c.content,
                            json.dumps(c.metadata),
                            emb,
                        )
                        for c, emb in zip(chunks, embeddings, strict=True)
                    ]
                    await cur.executemany(
                        """
                        INSERT INTO chunks
                            (namespace, source_id, content_hash, chunk_index, content, metadata, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s);
                        """,
                        rows,
                    )
        return len(chunks)

    async def insert_dlq(self, record: DLQRecord) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO ingestion_dlq
                    (namespace, source_id, file_format, error_stage, error_msg, retryable)
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                (
                    record.namespace,
                    record.source_id,
                    record.file_format,
                    record.error_stage,
                    record.error_msg[:1000],
                    record.retryable,
                ),
            )

    async def hybrid_search(
        self,
        *,
        namespace: str,
        query_text: str,
        query_embedding: list[float],
        top_k: int,
        filters: dict[str, Any] | None = None,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        params = {
            "namespace": namespace,
            "query_text": query_text,
            "query_embedding": query_embedding,
            "filters": json.dumps(filters) if filters else None,
            "candidate_k": max(top_k * 3, 15),
            "top_k": top_k,
            "rrf_k": rrf_k,
        }
        from psycopg.rows import dict_row

        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(HYBRID_RRF_SQL, params)
            rows = await cur.fetchall()
        return [RetrievedChunk.model_validate(row) for row in rows]

    async def list_namespaces(self) -> list[dict[str, Any]]:
        sql = """
            SELECT
                namespace,
                COUNT(DISTINCT source_id) AS documents,
                COUNT(*) AS chunks,
                MAX(created_at)::text AS last_ingested_at
            FROM chunks
            GROUP BY namespace
            ORDER BY namespace;
        """
        from psycopg.rows import dict_row

        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql)
            return list(await cur.fetchall())

    async def insert_eval_run(self, result: EvalCategoryResult) -> None:
        async with self.pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO eval_runs
                    (run_tag, category, total_cases, recall_at_k, faithfulness,
                     refusal_acc, avg_retries, avg_latency_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    result.run_tag,
                    result.category,
                    result.total_cases,
                    result.recall_at_k,
                    result.faithfulness,
                    result.refusal_acc,
                    result.avg_retries,
                    result.avg_latency_ms,
                ),
            )

    async def get_latest_eval_status(self) -> list[dict[str, Any]]:
        sql = """
            SELECT DISTINCT ON (category)
                run_tag, category, total_cases, recall_at_k, faithfulness,
                refusal_acc, avg_retries, avg_latency_ms, created_at::text
            FROM eval_runs
            ORDER BY category, created_at DESC;
        """
        from psycopg.rows import dict_row

        async with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql)
            return list(await cur.fetchall())


# -------------------- IN-MEMORY STORE (OFFLINE TESTS) --------------------


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class InMemoryStore:
    """Deterministic in-memory Store fake matching Postgres hybrid RRF semantics."""

    def __init__(self) -> None:
        self._chunks: list[tuple[int, ChunkRecord, list[float]]] = []
        self._next_id = 1
        self.dlq: list[DLQRecord] = []
        self.eval_runs: list[EvalCategoryResult] = []

    async def get_content_hash(self, namespace: str, source_id: str) -> str | None:
        for _, chunk, _ in self._chunks:
            if chunk.namespace == namespace and chunk.source_id == source_id:
                return chunk.content_hash
        return None

    async def atomic_swap_chunks(
        self,
        namespace: str,
        source_id: str,
        chunks: list[ChunkRecord],
        embeddings: list[list[float]],
    ) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings lengths must match.")
        if not chunks:
            return 0
        self._chunks = [
            item
            for item in self._chunks
            if not (item[1].namespace == namespace and item[1].source_id == source_id)
        ]
        for chunk, emb in zip(chunks, embeddings, strict=True):
            self._chunks.append((self._next_id, chunk, emb))
            self._next_id += 1
        return len(chunks)

    async def insert_dlq(self, record: DLQRecord) -> None:
        self.dlq.append(record)

    async def hybrid_search(
        self,
        *,
        namespace: str,
        query_text: str,
        query_embedding: list[float],
        top_k: int,
        filters: dict[str, Any] | None = None,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        candidates = [
            item
            for item in self._chunks
            if item[1].namespace == namespace
            and (
                not filters
                or all(item[1].metadata.get(k) == v for k, v in filters.items())
            )
        ]
        if not candidates:
            return []

        query_terms = {t.lower().strip(".,?!:;()") for t in query_text.split() if len(t) > 1}
        dense_ranked = sorted(
            ((cid, chunk, _cosine_similarity(emb, query_embedding)) for cid, chunk, emb in candidates),
            key=lambda x: x[2],
            reverse=True,
        )
        lex_ranked = sorted(
            (
                (
                    cid,
                    chunk,
                    float(sum(1 for t in query_terms if t in chunk.content.lower())),
                )
                for cid, chunk, _ in candidates
            ),
            key=lambda x: x[2],
            reverse=True,
        )

        rrf_scores: dict[int, float] = {}
        dense_scores: dict[int, float] = {}
        lex_scores: dict[int, float] = {}
        chunk_map: dict[int, ChunkRecord] = {}

        for rank, (cid, chunk, score) in enumerate(dense_ranked[: max(top_k * 3, 15)], start=1):
            chunk_map[cid] = chunk
            dense_scores[cid] = score
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)

        for rank, (cid, chunk, score) in enumerate(lex_ranked[: max(top_k * 3, 15)], start=1):
            if score <= 0:
                continue
            chunk_map[cid] = chunk
            lex_scores[cid] = score
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)

        top_ids = sorted(rrf_scores, key=lambda cid: rrf_scores[cid], reverse=True)[:top_k]
        return [
            RetrievedChunk(
                id=cid,
                namespace=chunk_map[cid].namespace,
                source_id=chunk_map[cid].source_id,
                chunk_index=chunk_map[cid].chunk_index,
                content=chunk_map[cid].content,
                metadata=chunk_map[cid].metadata,
                dense_score=dense_scores.get(cid, 0.0),
                lexical_score=lex_scores.get(cid, 0.0),
                rrf_score=rrf_scores[cid],
            )
            for cid in top_ids
        ]

    async def list_namespaces(self) -> list[dict[str, Any]]:
        grouped: dict[str, set[str]] = {}
        counts: dict[str, int] = {}
        for _, chunk, _ in self._chunks:
            grouped.setdefault(chunk.namespace, set()).add(chunk.source_id)
            counts[chunk.namespace] = counts.get(chunk.namespace, 0) + 1
        return [
            {"namespace": ns, "documents": len(grouped[ns]), "chunks": counts[ns]}
            for ns in sorted(grouped)
        ]

    async def insert_eval_run(self, result: EvalCategoryResult) -> None:
        self.eval_runs.append(result)

    async def get_latest_eval_status(self) -> list[dict[str, Any]]:
        latest: dict[str, EvalCategoryResult] = {}
        for run in self.eval_runs:
            latest[run.category] = run
        return [r.model_dump() for r in latest.values()]
