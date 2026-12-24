CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS chunks (
    id           BIGSERIAL PRIMARY KEY,
    namespace    TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    chunk_index  INT  NOT NULL,
    content      TEXT NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding    vector(384) NOT NULL,
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chunks_ns_source ON chunks (namespace, source_id);
CREATE INDEX IF NOT EXISTS idx_chunks_ns_hash   ON chunks (namespace, source_id, content_hash);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv       ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_metadata  ON chunks USING gin (metadata);

CREATE TABLE IF NOT EXISTS ingestion_dlq (
    id           BIGSERIAL PRIMARY KEY,
    namespace    TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    file_format  TEXT NOT NULL,
    error_stage  TEXT NOT NULL CHECK (error_stage IN ('extract', 'chunk', 'embed', 'db')),
    error_msg    TEXT NOT NULL,
    retryable    BOOLEAN NOT NULL DEFAULT false,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dlq_ns_created ON ingestion_dlq (namespace, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_runs (
    id              BIGSERIAL PRIMARY KEY,
    run_tag         TEXT NOT NULL,
    category        TEXT NOT NULL,
    total_cases     INT  NOT NULL,
    recall_at_k     REAL NOT NULL,
    faithfulness    REAL NOT NULL,
    refusal_acc     REAL NOT NULL,
    avg_retries     REAL NOT NULL,
    avg_latency_ms  REAL NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_eval_runs_cat_created ON eval_runs (category, created_at DESC);
