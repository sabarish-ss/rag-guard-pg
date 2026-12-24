# `rag-guard-pg`

An **MCP-first**, self-correcting **Hybrid RAG Retrieval Accelerator** powered by **PostgreSQL + `pgvector`** — built so AI agents and apps (Claude, Cursor, Antigravity, LangGraph, Pydantic AI, or web frontends) plug straight in via a single standard tool contract.

## Architecture

```text
Any Agent / Client App (MCP stdio or Streamable HTTP | optional FastAPI SSE)
  ├── rag_ingest          (idempotent: SHA-256 skip, atomic swap, DLQ quarantine)
  ├── rag_retrieve        (hybrid pgvector HNSW + tsvector GIN fused via RRF SQL)
  ├── rag_ask             (retrieve -> typed grade -> rewrite max 2 -> answer or refusal)
  ├── rag_list_namespaces (multi-app isolation stats)
  └── rag_eval_status     (latest per-category metrics from eval_runs)
```

## Quickstart (`uv venv`)

```bash
# 1. Create venv and install deps
uv venv
uv pip install -e ".[dev]"

# 2. Configure env
cp .env.example .env

# 3. Start PostgreSQL 17 + pgvector
docker compose up -d

# 4. Run offline unit tests & evals (zero API cost)
.venv/Scripts/python -m pytest
.venv/Scripts/python evals/run_evals.py --offline --tag baseline
```

## Connect as an MCP Server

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

Streamable HTTP mode (for remote/multi-app clients):

```bash
rag-guard-mcp --transport http --host 127.0.0.1 --port 8001
```

Optional HTTP/SSE wrapper:

```bash
rag-guard-api
```

## Supported Formats & Dual Extraction

| Format | Notes |
| :--- | :--- |
| `.md`, `.txt` | Preserves `heading_path` & `line_range` |
| `.pdf` | `pymupdf` per-page extraction + `needs_ocr` detection |
| `.docx` | Heading sections + tables converted to Markdown |
| `.html`, `.htm` | Strips `<script>`, `<style>`, `<nav>`, `<footer>` |
| `.csv`, `.json`, `.jsonl` | Row/record grouping + `schema_keys` metadata |

* **Local mode (`src/rag_guard/ingest.py`):** Lazy Python generators for live MCP ingestion.
* **Spark mode (`src/rag_guard/spark_ingest.py`):** `spark.read.binaryFile` + `mapPartitions` sharing the exact `NormalizedDocument` contract (`uv pip install -e ".[spark]"`, requires Java 17+).

## Key Design Trade-offs

* **Postgres `ts_rank_cd` vs. true BM25:** `ts_rank_cd` is TF-IDF style without BM25 saturation. At millions of rows, swap in ParadeDB `pg_search` without changing the MCP contract.
* **Category-level Evals:** Tracks `direct_fact`, `multi_hop`, `unanswerable`, and `prompt_injection` separately so overall averages never hide refusal or safety regressions.
