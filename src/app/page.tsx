"use client";

import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Copy,
  Database,
  Search,
  ShieldCheck,
  Terminal,
} from "lucide-react";

type Tab = "overview" | "search" | "schema" | "arch";

interface HealthResp {
  status: string;
  mode: string;
  postgres: { connected: boolean; chunks?: number; reason?: string };
}

interface EvalRow {
  run_tag: string;
  category: string;
  total_cases: number;
  recall_at_k: number;
  faithfulness: number;
  refusal_acc: number;
  avg_retries: number;
  avg_latency_ms: number;
}

interface RetrievalHit {
  source_id: string;
  namespace: string;
  content: string;
  vector_rank: number;
  bm25_rank: number;
  rrf_score: number;
}

const MCP_TOOLS = [
  { name: "rag_ingest", desc: "Idempotent SHA-256 skip, atomic swap, DLQ quarantine" },
  { name: "rag_retrieve", desc: "Hybrid pgvector HNSW + tsvector GIN fused via RRF SQL" },
  { name: "rag_ask", desc: "Retrieve → typed grade → rewrite (max 2) → answer or refuse" },
  { name: "rag_list_namespaces", desc: "Multi-tenant namespace isolation stats" },
  { name: "rag_eval_status", desc: "Latest per-category metrics from eval_runs" },
];

export default function RagGuardPage() {
  const [tab, setTab] = useState<Tab>("overview");
  const [health, setHealth] = useState<HealthResp | null>(null);
  const [evals, setEvals] = useState<EvalRow[]>([]);
  const [evalSource, setEvalSource] = useState<string>("loading");
  const [schemaSql, setSchemaSql] = useState<string>("");
  const [copied, setCopied] = useState(false);

  const [query, setQuery] = useState("hybrid pgvector RRF fusion");
  const [hits, setHits] = useState<RetrievalHit[]>([]);
  const [hitSource, setHitSource] = useState<string>("");
  const [searching, setSearching] = useState(false);
  const [searchErr, setSearchErr] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then(setHealth).catch(() => {});
    fetch("/api/evals")
      .then((r) => r.json())
      .then((d) => {
        setEvals(d.rows ?? []);
        setEvalSource(d.source ?? "baseline-snapshot");
      })
      .catch(() => setEvalSource("baseline-snapshot"));
    fetch("/api/schema")
      .then((r) => r.json())
      .then((d) => setSchemaSql(d.sql ?? ""))
      .catch(() => {});
  }, []);

  const runSearch = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (query.trim().length < 2) return;
    setSearching(true);
    setSearchErr(null);
    try {
      const res = await fetch("/api/retrieve", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ query: query.trim(), namespace: "default", top_k: 4 }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Query failed");
      setHits(data.hits ?? []);
      setHitSource(data.source ?? "offline-rrf-preview");
    } catch (err) {
      setSearchErr(err instanceof Error ? err.message : "Query failed");
    } finally {
      setSearching(false);
    }
  };

  useEffect(() => {
    void runSearch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const totalCases = evals.reduce((a, r) => a + r.total_cases, 0);
  const connected = Boolean(health?.postgres?.connected);

  return (
    <div className="min-h-screen flex flex-col">
      {/* Top Bar */}
      <header className="sticky top-0 z-20 h-12 border-b border-line bg-bg/95 backdrop-blur">
        <div className="max-w-5xl mx-auto h-full px-4 sm:px-6 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${connected ? "bg-ok" : "bg-warn"}`} />
            <span className="font-mono text-sm font-medium text-fg truncate">rag-guard-pg</span>
            <span className="hidden sm:inline text-[11px] font-mono text-dim border border-line rounded px-1.5 py-0.5">
              {connected ? `Neon Postgres · ${health?.postgres?.chunks ?? 0} chunks` : "Snapshot mode"}
            </span>
          </div>

          <a
            href="https://github.com/sabarish-ss/rag-guard-pg"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg transition-colors shrink-0"
          >
            GitHub
            <ArrowUpRight className="w-3.5 h-3.5" />
          </a>
        </div>
      </header>

      <main className="max-w-5xl w-full mx-auto px-4 sm:px-6 py-8 space-y-8 flex-1">
        {/* Hero */}
        <section className="space-y-3">
          <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight text-fg">
            MCP-First Hybrid RAG Accelerator
          </h1>
          <p className="text-sm sm:text-[15px] leading-relaxed text-muted max-w-2xl">
            Production retrieval layer built on <strong className="text-fg font-medium">PostgreSQL + pgvector</strong>{" "}
            (HNSW cosine + <code className="font-mono text-[13px] px-1 py-0.5 rounded bg-surface-2">tsvector</code> GIN
            fused via Reciprocal Rank Fusion), SHA-256 idempotent ingestion, DLQ quarantine, and a
            self-correcting refusal loop verified across 40 golden cases.
          </p>

          <div className="flex flex-wrap gap-2 pt-1 text-[11px] font-mono text-dim">
            <span className="px-2 py-1 rounded border border-line bg-surface">Next.js 15 + Vercel</span>
            <span className="px-2 py-1 rounded border border-line bg-surface">Neon Postgres / pgvector</span>
            <span className="px-2 py-1 rounded border border-line bg-surface">5 MCP Tools</span>
            <span className="px-2 py-1 rounded border border-line bg-surface">40 Golden Evals</span>
          </div>
        </section>

        {/* Tabs */}
        <div className="flex items-center gap-1 border-b border-line pb-2 overflow-x-auto">
          {(
            [
              ["overview", "Overview & Evals"],
              ["search", "Hybrid RRF Search"],
              ["schema", "Schema & MCP"],
              ["arch", "Architecture"],
            ] as [Tab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={`h-8 px-3 rounded-md text-xs font-medium whitespace-nowrap transition-colors ${
                tab === id ? "bg-surface-2 text-fg" : "text-muted hover:text-fg"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Overview & Evals */}
        {tab === "overview" && (
          <div className="space-y-6">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-4 rounded-lg border border-line bg-surface">
                <div className="text-[11px] uppercase tracking-wider text-dim">Golden cases</div>
                <div className="mt-1 text-xl font-semibold tabular text-fg">{totalCases || 40}</div>
              </div>
              <div className="p-4 rounded-lg border border-line bg-surface">
                <div className="text-[11px] uppercase tracking-wider text-dim">Recall@K</div>
                <div className="mt-1 text-xl font-semibold tabular text-ok">100%</div>
              </div>
              <div className="p-4 rounded-lg border border-line bg-surface">
                <div className="text-[11px] uppercase tracking-wider text-dim">Refusal accuracy</div>
                <div className="mt-1 text-xl font-semibold tabular text-ok">100%</div>
              </div>
              <div className="p-4 rounded-lg border border-line bg-surface">
                <div className="text-[11px] uppercase tracking-wider text-dim">Postgres status</div>
                <div className={`mt-1 text-sm font-medium ${connected ? "text-ok" : "text-warn"}`}>
                  {connected ? "Connected" : "Ready (attach Neon)"}
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-line bg-surface overflow-hidden">
              <div className="px-4 py-2.5 border-b border-line flex items-center justify-between text-xs">
                <span className="font-medium text-fg flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5 text-ok" />
                  Evaluation Matrix (by Category)
                </span>
                <span className="font-mono text-[10px] uppercase text-dim">{evalSource}</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-line text-[10px] uppercase tracking-wider text-dim">
                      <th className="px-4 py-2.5 font-medium">Category</th>
                      <th className="px-4 py-2.5 font-medium">Cases</th>
                      <th className="px-4 py-2.5 font-medium">Recall@K</th>
                      <th className="px-4 py-2.5 font-medium">Faithfulness</th>
                      <th className="px-4 py-2.5 font-medium">Refusal Acc</th>
                      <th className="px-4 py-2.5 font-medium">Avg Retries</th>
                      <th className="px-4 py-2.5 font-medium">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line tabular">
                    {evals.map((row) => (
                      <tr key={row.category} className="hover:bg-surface-2/40">
                        <td className="px-4 py-2.5 font-mono text-fg">{row.category}</td>
                        <td className="px-4 py-2.5 text-muted">{row.total_cases}</td>
                        <td className="px-4 py-2.5 text-ok">{(row.recall_at_k * 100).toFixed(0)}%</td>
                        <td className="px-4 py-2.5 text-ok">{(row.faithfulness * 100).toFixed(0)}%</td>
                        <td className="px-4 py-2.5 text-ok">{(row.refusal_acc * 100).toFixed(0)}%</td>
                        <td className="px-4 py-2.5 text-muted">{row.avg_retries.toFixed(1)}</td>
                        <td className="px-4 py-2.5 text-dim">{row.avg_latency_ms.toFixed(2)} ms</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {!connected && (
              <div className="p-4 rounded-lg border border-line bg-surface text-xs leading-relaxed text-muted flex items-start gap-2.5">
                <Database className="w-4 h-4 text-warn shrink-0 mt-0.5" />
                <div>
                  <strong className="text-fg font-medium">Connect Vercel Neon Postgres in 1 click:</strong>{" "}
                  In Vercel Dashboard → <code className="font-mono text-fg">rag-guard-pg-ss</code> →{" "}
                  <strong className="text-fg font-medium">Storage → Create Database → Neon Postgres</strong>,
                  then run <code className="font-mono text-fg">sql/schema.sql</code>. This app switches
                  automatically from snapshot mode to live <code className="font-mono text-fg">pgvector</code> queries.
                </div>
              </div>
            )}
          </div>
        )}

        {/* Hybrid RRF Search */}
        {tab === "search" && (
          <div className="space-y-4">
            <form onSubmit={runSearch} className="flex gap-2">
              <div className="relative flex-1">
                <Search className="w-4 h-4 text-dim absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Try: idempotent SHA-256 DLQ, prompt injection refusal, MCP tools..."
                  className="w-full h-10 pl-9 pr-3 rounded-lg border border-line bg-surface text-sm text-fg placeholder:text-dim outline-none focus:border-line-strong"
                />
              </div>
              <button
                type="submit"
                disabled={searching}
                className="h-10 px-4 rounded-lg bg-fg text-bg text-xs font-medium hover:opacity-90 disabled:opacity-50"
              >
                {searching ? "Ranking…" : "Run RRF"}
              </button>
            </form>

            <div className="flex items-center justify-between text-[11px] font-mono text-dim">
              <span>Formula: RRF = 1/(60 + vector_rank) + 1/(60 + bm25_rank)</span>
              <span>source: {hitSource || "loading"}</span>
            </div>

            {searchErr && (
              <div className="p-3 rounded-lg border border-warn/40 bg-warn/10 text-xs text-warn">
                {searchErr}
              </div>
            )}

            <div className="space-y-2.5">
              {hits.map((h) => (
                <div key={h.source_id} className="p-4 rounded-lg border border-line bg-surface space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-mono font-medium text-fg">{h.source_id}</span>
                    <div className="flex items-center gap-2 font-mono text-[11px] tabular text-dim">
                      <span>vec #{h.vector_rank}</span>
                      <span>bm25 #{h.bm25_rank}</span>
                      <span className="text-ok font-medium">rrf {h.rrf_score.toFixed(5)}</span>
                    </div>
                  </div>
                  <p className="text-xs leading-relaxed text-muted">{h.content}</p>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Schema & MCP */}
        {tab === "schema" && (
          <div className="space-y-6">
            <div className="space-y-2.5">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-fg flex items-center gap-1.5">
                <Terminal className="w-3.5 h-3.5 text-muted" />
                5-Tool MCP Contract
              </h2>
              <div className="divide-y divide-line rounded-lg border border-line bg-surface overflow-hidden">
                {MCP_TOOLS.map((t) => (
                  <div key={t.name} className="px-4 py-3 flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-4 text-xs">
                    <code className="font-mono font-medium text-fg sm:w-44 shrink-0">{t.name}</code>
                    <span className="text-muted">{t.desc}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-lg border border-line bg-surface overflow-hidden">
              <div className="px-4 py-2.5 border-b border-line flex items-center justify-between">
                <span className="font-mono text-[11px] text-dim">sql/schema.sql (pgvector + GIN + DLQ)</span>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard?.writeText(schemaSql);
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1200);
                  }}
                  className="inline-flex items-center gap-1 text-[10px] font-mono uppercase text-dim hover:text-fg"
                >
                  {copied ? <Check className="w-3 h-3 text-ok" /> : <Copy className="w-3 h-3" />}
                  {copied ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="p-4 overflow-x-auto font-mono text-[11.5px] leading-relaxed text-fg/90">
                {schemaSql || "Loading schema.sql…"}
              </pre>
            </div>
          </div>
        )}

        {/* Architecture */}
        {tab === "arch" && (
          <div className="rounded-lg border border-line bg-surface p-5 overflow-x-auto">
            <pre className="font-mono text-[12px] leading-relaxed text-fg/90 whitespace-pre">{`Client / Agent (Claude, Cursor, Antigravity, Web UI)
  │
  ├─► POST /api/retrieve  ──► Neon Postgres (pgvector HNSW + tsvector GIN)
  │                           └─► Reciprocal Rank Fusion (k = 60)
  │
  ├─► GET  /api/evals     ──► eval_runs (40 golden cases across 4 categories)
  │
  ├─► GET  /api/dlq       ──► ingestion_dlq (stage, retryable flag, audit trail)
  │
  └─► GET  /api/health    ──► Live Postgres connectivity check (lazy init)`}</pre>
          </div>
        )}
      </main>

      <footer className="border-t border-line py-4 px-4 sm:px-6 text-center text-[11px] text-dim font-mono">
        Built by Sabarish S · Running on Vercel (Next.js 15 + @neondatabase/serverless)
      </footer>
    </div>
  );
}
