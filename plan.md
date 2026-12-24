# `rag-guard-pg` — Build Plan

> **What it is:** An **MCP-first**, self-correcting **RAG Retrieval Accelerator** powered by **PostgreSQL + `pgvector`**, built so **AI agents & apps** (Claude, Cursor, Antigravity, LangGraph, Pydantic AI, or custom HTTP apps) plug straight in as an **MCP Server** instead of rebuilding retrieval, guardrails, and evals from scratch.

---

## 1. Core Design Goal

One local, Docker-runnable **MCP Server** (`FastMCP` over `stdio` + Streamable HTTP) backed by Postgres + `pgvector` that gives any connected agent or app:
1. **Standardized MCP tools** — `rag_ingest`, `rag_retrieve`, `rag_ask`, `rag_list_namespaces`, `rag_eval_status`.
2. **Isolated knowledge namespaces (`namespace`)** — one Postgres DB serves multiple apps/agents safely.
3. **Hybrid retrieval in one SQL query** — `pgvector` HNSW (semantic) + `tsvector` GIN (keyword) fused with Reciprocal Rank Fusion (RRF).
4. **Self-correcting grounding loop** — grades retrieved chunks, rewrites weak queries (max 2 retries), or refuses instead of hallucinating.
5. **Built-in eval harness** — category-level golden tests so prompt/retriever changes never silently regress.

### Explicit Non-Goals (YAGNI)
- No heavy frontend/React dashboard (a thin API + optional 1-file HTML test client only).
- No Kubernetes, Kafka, or distributed microservices.
- No fine-tuning or custom embedding training.

---

## 2. Architecture

```text
  Any Agent or Client App (Claude / Cursor / Antigravity / Pydantic AI / Web App)
                    │
                    ├── PRIMARY: MCP Server (`FastMCP` — stdio & Streamable HTTP)
                    │     • `rag_ingest`          (upsert docs into a namespace)
                    │     • `rag_retrieve`        (raw hybrid chunks + RRF scores)
                    │     • `rag_ask`             (hybrid → grade → rewrite → grounded answer)
                    │     • `rag_list_namespaces` (inspect active app namespaces)
                    │     • `rag_eval_status`     (latest regression metrics per category)
                    │
                    └── OPTIONAL: Thin FastAPI Wrapper (`/v1/ingest`, `/v1/retrieve`, `/v1/ask` SSE)
                          (for non-MCP web/mobile frontends)
                    │
                    ▼
          [Core Service Layer (`src/rag_guard/`)]
                    │
        ┌───────────┴───────────┐
        ▼                       ▼
[Hybrid SQL Retriever]    [Agentic Guardrail Loop]
 • pgvector (<=> HNSW)     • Pydantic GradeResult
 • tsvector (GIN)          • Max 2 query rewrites
 • RRF in SQL CTE          • Refusal: "I don't know based on
                             the provided information."
        │                       │
        └───────────┬───────────┘
                    ▼
       [PostgreSQL 17 + pgvector]
        • chunks (vector + tsv + metadata JSONB)
        • eval_runs (regression history)
```

---

## 3. Useful Accelerator Features (Keep It Simple)

| Feature | Why Other Apps Care | Endpoint / Module |
| :--- | :--- | :--- |
| **MCP-First Tools** | Any MCP client plugs in with 1 JSON config entry | `src/rag_guard/mcp_server.py` |
| **Multi-app Namespaces** | Multiple apps share one DB with zero data bleed | `namespace: str` on every tool |
| **Retrieve-Only Mode** | Host LLM uses just hybrid chunks + RRF scores | `rag_retrieve` tool |
| **Grounded Ask Mode** | Self-correcting RAG with citations + refusal | `rag_ask` tool |
| **Idempotent Ingest** | Re-pushing a doc replaces old chunks by `(namespace, source_id)` | `rag_ingest` tool |
| **Metadata Filtering** | Filter by `doc_type`, `tags`, or `date` via `JSONB` | `filters: dict` |
| **Pluggable Providers** | Swap Ollama (local \$0) / Gemini / OpenAI via `.env` | `src/rag_guard/llm.py` |
| **Safety Circuit Breakers** | Bounded retries (`max_rewrites=2`), timeout, `max_tokens` check | `src/rag_guard/agent.py` |
| **Thin HTTP/SSE Adapter** | Optional REST/SSE for non-MCP frontends | `src/rag_guard/api.py` |

---

## 4. Data Extraction & Ingestion System Design

Think of ingestion as a **decoupled, idempotent pipeline** with a single internal contract — so the same MCP server works for 1 uploaded PDF today and a 100GB Spark backfill tomorrow.

```text
Raw Sources (PDF / DOCX / HTML / MD / TXT / CSV / JSON / JSONL)
          │
          ▼
[Engine Selector — same NormalizedDocument contract]
  ├── Local Streaming Engine (default, MCP `rag_ingest`, generators + asyncio.to_thread)
  └── Spark Batch Engine (`src/rag_guard/spark_ingest.py`, PySpark UDF/mapPartitions)
          │
          ├── Parse OK ──► [SHA-256 Content Hash Check]
          │                    ├── Unchanged? ──► SKIP (0 re-embeds, 0 DB writes)
          │                    └── New/Changed ─► [Format-Aware Chunker]
          │                                          ├── Markdown/HTML: heading-aware split
          │                                          ├── PDF/DOCX: page/section + overlap
          │                                          └── CSV/JSON/JSONL: row/record grouping
          │                                                   │
          │                                                   ▼
          │                                       [Bounded Batch Embedder]
          │                                        (Semaphore + retry on 429/5xx only)
          │                                                   │
          │                                                   ▼
          │                                    [Atomic Tx Swap in Postgres]
          │                                     DELETE old (ns, source_id) + bulk COPY new
          │
          └── Parse Fail ──► [ingestion_dlq] (error_stage, error_msg, retryable flag)
```

### Supported Formats (Extractor Registry)
| Format | Library | What Gets Preserved in `metadata` JSONB |
| :--- | :--- | :--- |
| `.md`, `.txt` | stdlib | `heading_path`, `line_range` |
| `.pdf` | `pymupdf` (`fitz`) | `page_num`, `total_pages`, OCR-needed flag (empty text detection) |
| `.docx` | `python-docx` | `section_title`, table-to-markdown conversion |
| `.html` | `beautifulsoup4` / `trafilatura` | `title`, `url`, stripped boilerplate/nav/scripts |
| `.csv`, `.json`, `.jsonl` | stdlib / `pandas` | `row_range`, `schema_keys` |

### Dual-Mode Execution (Interview System-Design Edge)
* **Local mode (`ingest.py`):** Lazy Python generators (`yield`), low RAM, ideal for live MCP `rag_ingest` calls and dev laptops.
* **Spark mode (`spark_ingest.py`):** Partitioned PySpark job (`spark.read.binaryFile` + `mapPartitions`) for bulk backfills into Postgres via JDBC/COPY. Same `NormalizedDocument` schema, same chunker logic — *swap execution engine without changing retrieval or MCP contracts*.

### Ingestion Reliability Guarantees
1. **Idempotency:** SHA-256 `content_hash` skips unchanged files (saves embedding cost on re-runs).
2. **Atomic Swap:** Replace old chunks for `(namespace, source_id)` inside one DB transaction — readers never see half-ingested docs.
3. **Quarantine / DLQ:** Corrupt PDFs, encrypted files, or encoding errors never kill a batch; they log to `ingestion_dlq` with `error_stage` (`extract` | `chunk` | `embed` | `db`).
4. **Empty/Scanned PDF Guard:** Detects near-zero extracted text and flags `needs_ocr=true` instead of silently ingesting garbage chunks.
5. **Backpressure:** Bounded embedding batch size + `asyncio.Semaphore` + retry only on transient `429`/`5xx`.

---

## 5. Database Schema (Minimal, 3 Tables)

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE chunks (
    id           BIGSERIAL PRIMARY KEY,
    namespace    TEXT NOT NULL,
    source_id    TEXT NOT NULL,          -- e.g. filename or app record ID
    content_hash TEXT NOT NULL,          -- SHA-256 of normalized source doc (skip unchanged)
    chunk_index  INT  NOT NULL,
    content      TEXT NOT NULL,
    metadata     JSONB NOT NULL DEFAULT '{}',
    embedding    vector(384) NOT NULL,   -- match chosen embedding model
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_chunks_ns_source ON chunks (namespace, source_id);
CREATE INDEX idx_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX idx_chunks_tsv       ON chunks USING gin (tsv);
CREATE INDEX idx_chunks_metadata  ON chunks USING gin (metadata);

CREATE TABLE ingestion_dlq (
    id           BIGSERIAL PRIMARY KEY,
    namespace    TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    file_format  TEXT NOT NULL,
    error_stage  TEXT NOT NULL,          -- extract | chunk | embed | db
    error_msg    TEXT NOT NULL,
    retryable    BOOLEAN NOT NULL DEFAULT false,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE eval_runs (
    id              BIGSERIAL PRIMARY KEY,
    run_tag         TEXT NOT NULL,      -- git sha or prompt version
    category        TEXT NOT NULL,      -- direct_fact | multi_hop | unanswerable | prompt_injection
    total_cases     INT  NOT NULL,
    recall_at_k     REAL NOT NULL,
    faithfulness    REAL NOT NULL,
    refusal_acc     REAL NOT NULL,
    avg_retries     REAL NOT NULL,
    avg_latency_ms  REAL NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

---

## 6. Repo Layout (`uv` + `src/`)

```text
rag-guard-pg/
├── docker-compose.yml          # pgvector/pgvector:pg17 + healthcheck
├── pyproject.toml              # uv-managed dependencies (spark as optional extra)
├── .env.example                # DATABASE_URL, LLM_PROVIDER, EMBED_MODEL, API keys
├── plan.md                     # this file
├── sql/
│   └── schema.sql              # chunks + ingestion_dlq + eval_runs + HNSW/GIN indexes
├── src/rag_guard/
│   ├── config.py               # pydantic-settings (fail fast on startup)
│   ├── models.py               # Pydantic contracts (NormalizedDocument, GradeResult, etc.)
│   ├── db.py                   # async psycopg pool + schema init + atomic swap helper
│   ├── extractors.py           # format registry (MD/TXT, PDF, DOCX, HTML, CSV/JSON/JSONL)
│   ├── chunker.py              # format-aware chunking (heading/page/row + overlap)
│   ├── ingest.py               # local generator ingestion + content_hash skip + DLQ
│   ├── spark_ingest.py         # PySpark batch extractor sharing same NormalizedDocument contract
│   ├── retriever.py            # SQL hybrid search (dense + tsvector + RRF)
│   ├── llm.py                  # Ollama / Gemini adapter + FakeLLM for offline tests
│   ├── agent.py                # grader → rewriter (max 2) → grounded generator / refusal
│   ├── mcp_server.py           # PRIMARY: FastMCP server (stdio + Streamable HTTP)
│   └── api.py                  # OPTIONAL: thin FastAPI wrapper (/v1/* + SSE)
├── evals/
│   ├── golden_dataset.json     # 40 cases (10 per category)
│   └── run_evals.py            # logs to eval_runs, exits 1 on >5% category regression
└── tests/
    ├── test_extractors.py      # all formats + corrupt/empty PDF -> DLQ tests
    ├── test_retriever.py       # hybrid SQL & namespace isolation tests
    └── test_agent.py           # offline FakeLLM tests (retry loop, refusal, max_tokens)
```

---

## 7. Build Milestones (~9 Hours Total)

| Phase | Deliverable | Est. Time | Done When |
| :--- | :--- | :--- | :--- |
| **1. Foundation** | `docker-compose.yml`, `sql/schema.sql`, `pyproject.toml`, `config.py`, `db.py` | ~1 hr | Postgres + `pgvector` boots cleanly & DB healthcheck passes |
| **2. Extractors + Dual Ingest + Hybrid SQL** | `extractors.py`, `chunker.py`, `ingest.py`, `spark_ingest.py`, `retriever.py` + tests | ~2.5 hrs | All 5 format groups parse + hash-skip + DLQ tested; Spark job runs locally on sample folder; hybrid SQL returns ranked chunks with zero namespace bleed |
| **3. Guardrail Loop + MCP Server** | `llm.py`, `agent.py`, `mcp_server.py` (`stdio` + Streamable HTTP) | ~2.5 hrs | MCP Inspector / client calls `rag_ingest`, `rag_retrieve`, `rag_ask` with rewrite + refusal |
| **4. Eval Harness + Tests** | `FakeLLM` unit tests, `golden_dataset.json` (40 cases), `run_evals.py` | ~2 hrs | `pytest` passes offline; eval script writes per-category metrics to `eval_runs` |
| **5. HTTP Adapter & Polish** | Thin `api.py` (SSE), `.env.example`, `README.md` with MCP config snippet | ~1 hr | Any MCP client or curl caller plugs in with < 5 lines |

---

## 8. Interview Talking Points (Cheat Sheet)

1. **Why MCP-First?** *"MCP decouples retrieval, guardrails, and DB access from any specific LLM or agent framework — Claude, Cursor, Antigravity, or a Pydantic AI app all connect via one standard tool contract (`stdio` or Streamable HTTP)."*
2. **Why Postgres + `pgvector`?** *"One operational database handles HNSW vector search, GIN full-text search, JSONB filters, DLQ logs, and eval history — hybrid RRF runs in a single SQL round-trip."*
3. **Why Dual Extraction (Local + Spark)?** *"Same `NormalizedDocument` contract backs both a low-RAM streaming generator (live MCP ingestion) and a partitioned PySpark batch job (bulk backfills) — plus SHA-256 hash skip, atomic swaps, and a DLQ."*
4. **Known Trade-off (BM25):** *"Postgres `ts_rank_cd` isn't true BM25 saturation. At millions of rows, I'd swap in ParadeDB `pg_search` without changing the API contract."*
5. **Why Cyclic > Linear RAG?** *"If the typed grader flags weak context, the agent rewrites the query up to 2 times. If still weak, it refuses verbatim instead of hallucinating."*
6. **Why Category-Level Evals?** *"Overall averages hide regressions. Splitting 40 golden cases into 4 categories catches when a prompt tweak breaks `unanswerable` refusals or `prompt_injection` safety."*
