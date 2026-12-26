# `rag-guard-pg`

An **MCP-first**, self-correcting **hybrid RAG retrieval engine** backed by **PostgreSQL 17 + `pgvector`** — giving agents and apps a single namespace-isolated tool contract over dense vector search, full-text lexical search, atomic idempotent ingestion, DLQ quarantine, and bounded refusal guardrails.

> **Branch note:** This `main` branch contains the Python MCP server, optional FastAPI SSE adapter, PySpark batch extractor, SQL schema, unit tests, and eval harness. A separate `vercel-app` branch holds a standalone Next.js + Neon Postgres workbench prototype (`b5fe465`, `10f58ee`).

---

## Problem

Most agentic RAG prototypes break in the same four places:

1. **Duplicate / partial re-ingestion** leaves stale chunks or kills an entire batch on one corrupt PDF.
2. **Dense-only retrieval** misses exact IDs, acronyms, and config keys.
3. **No namespace boundary** leaks one app's corpus into another.
4. **Silent hallucination** answers off weak context or truncated grader output instead of refusing.

`rag-guard-pg` pushes hybrid fusion, isolation, and quarantine into **PostgreSQL**, exposes **MCP** as the primary contract, and enforces a typed **retrieve → grade → rewrite → answer-or-refuse** loop.

---

## Architecture

```text
Agent / Client App
  │  MCP (stdio | Streamable HTTP :8001)   ← primary interface (src/rag_guard/mcp_server.py)
  │  FastAPI HTTP / SSE (:8000)            ← optional adapter  (src/rag_guard/api.py)
  ▼
rag-guard-pg
  ├── rag_ingest          SHA-256 skip → chunk → bounded async embed → atomic swap / DLQ
  ├── rag_retrieve        single-SQL hybrid search (pgvector HNSW + tsvector GIN + RRF)
  ├── rag_ask             retrieve → GradeResult → rewrite (max 2) → cited answer or refusal
  ├── rag_list_namespaces per-namespace document & chunk counts
  └── rag_eval_status     latest per-category metrics from eval_runs
  ▼
PostgreSQL 17 + pgvector (sql/schema.sql)
  ├── chunks              vector(384) HNSW (cosine) + generated tsvector GIN + JSONB metadata GIN
  ├── ingestion_dlq       quarantined failures by stage ('extract' | 'chunk' | 'embed' | 'db')
  └── eval_runs           per-category recall_at_k, faithfulness, refusal_acc, retries, latency
```

### Hybrid Retrieval SQL (`src/rag_guard/db.py`)

`HYBRID_RRF_SQL` filters by `namespace` and optional JSONB containment (`metadata @> filters`), pulls `max(top_k * 3, 15)` candidates from each branch, and fuses ranks in one query using **Reciprocal Rank Fusion (RRF)**:

- **Dense branch:** `embedding <=> query_embedding` over `idx_chunks_embedding` (`hnsw`, `vector_cosine_ops`).
- **Lexical branch:** `ts_rank_cd(tsv, plainto_tsquery('english', query_text))` over `idx_chunks_tsv` (`gin` on generated `tsv`).
- **Fusion:** `1 / (rrf_k + dense_rank) + 1 / (rrf_k + lexical_rank)` with default `rrf_k = 60`.

### Guarded Cyclic Loop (`src/rag_guard/agent.py`)

1. Retrieve hybrid chunks for `namespace` + `query`.
2. Grade sufficiency with a static, cacheable `GRADER_SYSTEM_PROMPT` validated into Pydantic `GradeResult`.
3. If insufficient and retries remain (`MAX_REWRITES=2`), rewrite the query into `RewrittenQuery` and retry.
4. On final exhaustion, `stop_reason == "max_tokens"`, empty output, or invalid evidence, return the exact refusal:
   `"I don't know based on the provided information."`
5. Transient HTTP errors (`429`, `502`, `503`, `504`) plus connect/read timeouts retry up to 3 times with jittered backoff and `Retry-After` handling (`src/rag_guard/llm.py`).

---

## Local Quickstart

Verified against `pyproject.toml` (`requires-python >=3.10`), `docker-compose.yml` (`pgvector/pgvector:pg17`), and `.env.example`.

### 1. Install dependencies & configure `.env`

**macOS / Linux:**
```bash
git clone https://github.com/sabarish-ss/rag-guard-pg.git
cd rag-guard-pg

uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

cp .env.example .env
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/sabarish-ss/rag-guard-pg.git
cd rag-guard-pg

uv venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

Copy-Item .env.example .env
```

Optional PySpark batch ingestion extra (requires Java 17+):
```bash
uv pip install -e ".[spark]"
```

> **Provider config:** `.env.example` defaults to local **Ollama** (`LLM_PROVIDER=ollama`, `EMBED_PROVIDER=ollama`, `llama3.2:3b`, `nomic-embed-text`). To use Gemini instead, set `LLM_PROVIDER=gemini`, `EMBED_PROVIDER=gemini`, and `GEMINI_API_KEY`. When no `.env` is present, `Settings` defaults to `embed_provider="hash"` (zero-download deterministic bag-of-tokens embedder).

### 2. Start PostgreSQL 17 + `pgvector`

```bash
docker compose up -d
docker compose ps
```

On first boot, `docker-compose.yml` mounts `sql/schema.sql` into `/docker-entrypoint-initdb.d/01_schema.sql` and initializes `chunks`, `ingestion_dlq`, and `eval_runs` with user/db/password `ragguard` on port `5432` (override via `.env`). Both the MCP server and FastAPI adapter also run `init_schema` idempotently during startup lifespan.

Useful DB checks:
```bash
docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT namespace, COUNT(*) FROM chunks GROUP BY namespace;"
docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT source_id, error_stage, retryable, left(error_msg, 80) FROM ingestion_dlq ORDER BY created_at DESC LIMIT 10;"
docker compose down      # stop, keep pgvector_data volume
docker compose down -v   # stop and wipe volume
```

### 3. Run the MCP Server (Primary Interface)

**`stdio` mode (Claude Desktop, Cursor, Antigravity):**
```bash
rag-guard-mcp
# or without activating the venv:
uv run rag-guard-mcp
```

Client config snippet:
```json
{
  "mcpServers": {
    "rag-guard-pg": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/rag-guard-pg", "rag-guard-mcp"]
    }
  }
}
```

**Streamable HTTP mode:**
```bash
rag-guard-mcp --transport http --host 127.0.0.1 --port 8001
```

| MCP Tool | Purpose |
| :--- | :--- |
| `rag_ingest` | Idempotently ingest a local `path` (file or directory; skips `.git`, `.venv`, `__pycache__`, `node_modules`) or inline `source_id` + `content` |
| `rag_retrieve` | Return raw hybrid-ranked chunks (`pgvector` HNSW + `tsvector` GIN + RRF) |
| `rag_ask` | Run cyclic retrieve → grade → rewrite (max 2) → cited answer or verbatim refusal |
| `rag_list_namespaces` | List active namespaces with document and chunk counts |
| `rag_eval_status` | Return latest per-category eval metrics from `eval_runs` |

### 4. Run the Optional FastAPI HTTP / SSE Adapter

```bash
rag-guard-api
# listens on http://127.0.0.1:8000 (Swagger UI at /docs)
```

```bash
curl http://127.0.0.1:8000/health

curl -X POST http://127.0.0.1:8000/v1/ingest \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","source_id":"notes.md","content":"# RRF\nDefault RRF constant k is 60."}'

curl -X POST http://127.0.0.1:8000/v1/retrieve \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","query":"RRF constant","top_k":3}'

# SSE events: status -> trace -> citations -> answer -> done
curl -N -X POST http://127.0.0.1:8000/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","query":"What is the default RRF constant?"}'
```

*(Windows users can also launch everything via the interactive menu in `.bit_scripts\00_menu.bat`.)*

---

## Tests, Linting & Evals

All **15 unit tests** (`tests/test_agent.py`, `tests/test_eval_gate.py`, `tests/test_extractors.py`, `tests/test_retriever.py`) run offline with `InMemoryStore` and `FakeLLM` — zero Docker or API keys needed.

```bash
pytest -v
ruff check src tests evals
```

The eval harness (`evals/run_evals.py`) runs **40 golden cases** across 4 balanced categories (`direct_fact`, `multi_hop`, `unanswerable`, `prompt_injection` — 10 each) and exits `1` if any category metric drops by more than `0.05` against a baseline file (covered by CI in `.github/workflows/ci.yml`):

```bash
# Offline pipeline check (writes evals/offline_report.json, never overwrites live report)
python evals/run_evals.py --offline --tag baseline

# Regression gate against offline baseline
python evals/run_evals.py --offline --tag candidate --baseline evals/offline_report.json

# Live run against Docker Postgres + configured LLM/embedder (.env)
python evals/run_evals.py --tag v1-live --output evals/latest_report.json
```

---

## Supported Ingestion Formats

| Format | Extraction Behavior |
| :--- | :--- |
| `.md`, `.txt` | Preserves `heading_path` & `line_range` |
| `.pdf` | `pymupdf` per-page extraction + `needs_ocr` detection |
| `.docx` | Heading sections + tables converted to Markdown |
| `.html`, `.htm` | Strips `<script>`, `<style>`, `<nav>`, `<footer>` |
| `.csv`, `.json`, `.jsonl` | Row/record grouping + `schema_keys` metadata |

Both the local generator engine (`src/rag_guard/ingest.py`) and the PySpark batch engine (`src/rag_guard/spark_ingest.py`) emit the shared `NormalizedDocument` contract (`src/rag_guard/models.py`).

---

## Repository Layout

```text
rag-guard-pg/
├── sql/schema.sql              # pgvector HNSW, tsvector GIN, JSONB GIN, DLQ, eval_runs
├── docker-compose.yml          # PostgreSQL 17 + pgvector local container
├── pyproject.toml              # uv/hatchling package, rag-guard-mcp & rag-guard-api scripts
├── .env.example                # DB, Ollama, Gemini, chunking, concurrency & guardrail env vars
├── .bit_scripts/               # Optional Windows .bat launchers (00_menu.bat .. 14_db_status.bat)
├── src/rag_guard/
│   ├── mcp_server.py           # Primary FastMCP server (stdio & Streamable HTTP)
│   ├── api.py                  # Optional FastAPI HTTP/SSE adapter
│   ├── db.py                   # PostgresStore (HYBRID_RRF_SQL) + InMemoryStore fake
│   ├── retriever.py            # Hybrid retrieval entrypoint
│   ├── agent.py                # Cyclic retrieve -> grade -> rewrite -> answer/refuse loop
│   ├── ingest.py               # Async SHA-256 skip, bounded embed semaphore, atomic swap, DLQ
│   ├── spark_ingest.py         # PySpark batch ingestion (binaryFile + mapPartitions)
│   ├── extractors.py           # Format extractors (MD/TXT/PDF/DOCX/HTML/CSV/JSON/JSONL)
│   ├── chunker.py              # Character-window chunker with overlap
│   ├── llm.py                  # Ollama, Gemini, HashEmbedder, FakeLLM + transient retries
│   ├── config.py               # pydantic-settings fail-fast config (SecretStr for API keys)
│   └── models.py               # Pydantic boundaries & frozen dataclasses
├── evals/
│   ├── golden_dataset.json     # 40 cases (10 per category)
│   └── run_evals.py            # Offline & live eval runner with >5% regression gate
├── .github/workflows/ci.yml    # Offline CI: ruff, pytest (15 tests), and eval runner
└── tests/                      # 15 offline pytest tests (agent, eval_gate, extractors, retriever)
```

---

## Scope & Honest Limits

- **No hosted demo on `main`:** `main` is a local/self-hosted MCP + Postgres engine. A separate `vercel-app` branch contains a Next.js + Neon prototype, not deployed from this branch.
- **No tracked live eval numbers:** No `evals/latest_report.json` or live LLM benchmark scores are committed; `--offline` verifies the control loop and regression gate deterministically, not real LLM faithfulness.
- **`ts_rank_cd` ≠ BM25:** Postgres `ts_rank_cd` is TF-IDF style without BM25 saturation. At millions of rows, swap in ParadeDB `pg_search` without changing the MCP contract.
- **Fixed `vector(384)` schema:** `sql/schema.sql` fixes embeddings to 384 dimensions. Models with larger outputs (such as 768-dim `nomic-embed-text`) are truncated/padded by `_fit_dim` in `src/rag_guard/llm.py`; for production semantic quality, match `sql/schema.sql` `vector(N)` and `EMBED_DIM` to the native model dimension.
- **No authentication layer built in:** Intended to run locally (`stdio` / `127.0.0.1`) or behind your own reverse proxy / auth middleware before exposing HTTP publicly.
- **Windows `psycopg3` event loop:** Both `mcp_server.py`, `api.py`, and `evals/run_evals.py` explicitly set `WindowsSelectorEventLoopPolicy()` on `win32` for async `psycopg3` compatibility.
