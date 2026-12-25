# `rag-guard-pg`

An **MCP-first**, self-correcting **Hybrid RAG Retrieval Accelerator** powered by **PostgreSQL + `pgvector`** — built so AI agents and apps (Claude, Cursor, Antigravity, LangGraph, Pydantic AI, or web frontends) plug straight in via a single standard tool contract.

---

## Architecture

```text
Any Agent / Client App (MCP stdio or Streamable HTTP | optional FastAPI SSE)
  ├── rag_ingest          (idempotent: SHA-256 skip, atomic swap, DLQ quarantine)
  ├── rag_retrieve        (hybrid pgvector HNSW + tsvector GIN fused via RRF SQL)
  ├── rag_ask             (retrieve -> typed grade -> rewrite max 2 -> answer or refusal)
  ├── rag_list_namespaces (multi-app isolation stats)
  └── rag_eval_status     (latest per-category metrics from eval_runs)
```

---

## 0. One-Click Windows Scripts (`.bit_scripts/*.bat`)

Double-click `.bit_scripts\00_menu.bat` for the interactive launcher, or run any script directly:

| Script | Action |
| :--- | :--- |
| `.bit_scripts\00_menu.bat` | Interactive control menu for all actions below |
| `.bit_scripts\01_setup.bat` | Create `uv venv`, install `.[dev]`, copy `.env.example` → `.env` |
| `.bit_scripts\02_start_db.bat` | Start Docker Desktop (if needed) + `pgvector/pgvector:pg17` + wait healthy |
| `.bit_scripts\03_start_mcp_stdio.bat` | Launch MCP server (`stdio` transport) |
| `.bit_scripts\04_start_mcp_http.bat` | Launch MCP server (Streamable HTTP on `:8001`, or pass custom port) |
| `.bit_scripts\05_start_api.bat` | Launch optional FastAPI HTTP/SSE adapter (`:8000`, `/docs`) |
| `.bit_scripts\06_start_adminer.bat` | Launch Adminer Web UI on `http://localhost:8080` |
| `.bit_scripts\07_stop_db.bat` | Stop Adminer + Postgres containers (preserves data volume) |
| `.bit_scripts\08_reset_db.bat` | Wipe `pgvector_data` volume (prompts `YES` confirmation) |
| `.bit_scripts\09_kill_ports.bat` | Force-kill listeners on ports `8000`, `8001`, `8080` (or pass custom ports) |
| `.bit_scripts\10_stop_all.bat` | Kill ports + stop Adminer + stop Postgres |
| `.bit_scripts\11_run_tests.bat` | Run offline unit tests (`pytest -v`) |
| `.bit_scripts\12_run_evals.bat` | Run 40 golden evals (offline; pass `--live` or `--gate`) |
| `.bit_scripts\13_lint.bat` | Run `ruff check` (pass `--fix` to auto-fix) |
| `.bit_scripts\14_db_status.bat` | Show container health, namespace counts, DLQ summary & latest evals |

---

## 1. Setup (`uv venv` + `.env`)

### Windows (PowerShell)
```powershell
cd "db\08_projects\01_active\rag-guard-pg"

uv venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

Copy-Item .env.example .env
```

### macOS / Linux
```bash
cd rag-guard-pg

uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

cp .env.example .env
```

*(Optional Spark batch extra — requires Java 17+)*:
```bash
uv pip install -e ".[spark]"
```

---

## 2. Database Commands (PostgreSQL 17 + `pgvector`)

```bash
# Start Postgres + pgvector (auto-runs sql/schema.sql on first boot)
docker compose up -d

# Check container health & logs
docker compose ps
docker compose logs -f postgres

# Open psql shell inside the container
docker compose exec postgres psql -U ragguard -d ragguard

# Inspect tables, row counts, and DLQ errors
docker compose exec postgres psql -U ragguard -d ragguard -c "\dt"
docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT namespace, COUNT(*) FROM chunks GROUP BY namespace;"
docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT * FROM ingestion_dlq ORDER BY created_at DESC LIMIT 10;"
docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT 10;"

# Stop DB (keep data)
docker compose down

# Stop DB and wipe volume (fresh reset)
docker compose down -v
```

### Browse Saved Chunks Visually (GUI / Web UI)

1. **Adminer Web UI (lightweight, ~30 secs):**
   ```bash
   docker run -d --name rag-guard-adminer --network rag-guard-pg_default -p 8080:8080 adminer
   ```
   Open **http://localhost:8080** and log in with:
   * **System:** `PostgreSQL`
   * **Server:** `rag-guard-pg-db`
   * **Username:** `ragguard`
   * **Password:** `ragguard`
   * **Database:** `ragguard`

   Click `chunks` → `Select data` (also `ingestion_dlq` and `eval_runs`).

2. **Desktop / IDE GUI (DBeaver or VS Code PostgreSQL extension):**
   Connect to `postgresql://ragguard:ragguard@localhost:5432/ragguard`.

3. **Quick Terminal Peek:**
   ```bash
   docker compose exec postgres psql -U ragguard -d ragguard -c "SELECT id, namespace, source_id, chunk_index, left(content, 80) AS snippet FROM chunks LIMIT 10;"
   ```

---

## 3. Run the MCP Server (Primary Interface)

### `stdio` mode (Claude Desktop, Cursor, Antigravity)
```bash
rag-guard-mcp
# or without activating venv:
uv run rag-guard-mcp
```

Add to your MCP client config JSON:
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

### Streamable HTTP mode (remote / multi-app clients)
```bash
rag-guard-mcp --transport http --host 127.0.0.1 --port 8001
```

### Exposed MCP Tools
| Tool | Purpose |
| :--- | :--- |
| `rag_ingest` | Idempotently ingest a local `path` (file/folder) or inline `source_id` + `content` |
| `rag_retrieve` | Return raw hybrid-ranked chunks (`pgvector` HNSW + `tsvector` GIN + RRF) |
| `rag_ask` | Cyclic retrieve → grade → rewrite (max 2) → grounded answer or verbatim refusal |
| `rag_list_namespaces` | List active app namespaces with document & chunk counts |
| `rag_eval_status` | Return latest per-category eval metrics from `eval_runs` |

---

## 4. Run the Optional FastAPI HTTP/SSE Adapter

```bash
rag-guard-api
# serves http://127.0.0.1:8000 (Swagger docs at /docs)
```

### `curl` / HTTP Examples
```bash
# Health check
curl http://127.0.0.1:8000/health

# Ingest a document into namespace "demo"
curl -X POST http://127.0.0.1:8000/v1/ingest \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","source_id":"notes.md","content":"# RRF\nDefault RRF constant k is 60."}'

# Raw hybrid retrieve (bring your own LLM)
curl -X POST http://127.0.0.1:8000/v1/retrieve \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","query":"RRF constant","top_k":3}'

# Grounded ask (SSE stream)
curl -N -X POST http://127.0.0.1:8000/v1/ask \
  -H "Content-Type: application/json" \
  -d '{"namespace":"demo","query":"What is the default RRF constant?"}'
```

---

## 5. Run Tests, Linting & Evals

### Offline Unit Tests (Zero API Cost, Zero Docker Needed)
```powershell
.venv\Scripts\python.exe -m pytest -v
```
```bash
# macOS / Linux (or activated venv)
python -m pytest -v
```

### Linting
```powershell
.venv\Scripts\ruff.exe check src tests evals
.venv\Scripts\ruff.exe check --fix src tests evals
```

### Category-Level Evaluation Harness (40 Golden Cases)
```powershell
# Offline run (InMemoryStore + FakeLLM) — writes evals/latest_report.json
.venv\Scripts\python.exe evals\run_evals.py --offline --tag baseline

# Regression gate (exits 1 if any category drops >5%)
.venv\Scripts\python.exe evals\run_evals.py --offline --tag candidate --baseline evals\latest_report.json

# Live run against Docker Postgres + configured LLM (.env)
.venv\Scripts\python.exe evals\run_evals.py --tag v1-live
```

---

## 6. Supported Formats & Dual Extraction

| Format | Notes |
| :--- | :--- |
| `.md`, `.txt` | Preserves `heading_path` & `line_range` |
| `.pdf` | `pymupdf` per-page extraction + `needs_ocr` detection |
| `.docx` | Heading sections + tables converted to Markdown |
| `.html`, `.htm` | Strips `<script>`, `<style>`, `<nav>`, `<footer>` |
| `.csv`, `.json`, `.jsonl` | Row/record grouping + `schema_keys` metadata |

* **Local mode (`src/rag_guard/ingest.py`):** Lazy Python generators for live MCP ingestion.
* **Spark mode (`src/rag_guard/spark_ingest.py`):** `spark.read.binaryFile` + `mapPartitions` sharing the exact `NormalizedDocument` contract (writes chunk + DLQ Parquet datasets).

---

## 7. Key Design Trade-offs

* **Postgres `ts_rank_cd` vs. true BM25:** `ts_rank_cd` is TF-IDF style without BM25 saturation. At millions of rows, swap in ParadeDB `pg_search` without changing the MCP contract.
* **Category-level Evals:** Tracks `direct_fact`, `multi_hop`, `unanswerable`, and `prompt_injection` separately so overall averages never hide refusal or safety regressions.
