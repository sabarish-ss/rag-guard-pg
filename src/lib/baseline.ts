import fs from "node:fs";
import path from "node:path";

export interface EvalRow {
  run_tag: string;
  category: string;
  total_cases: number;
  recall_at_k: number;
  faithfulness: number;
  refusal_acc: number;
  avg_retries: number;
  avg_latency_ms: number;
}

export interface RetrievalHit {
  source_id: string;
  namespace: string;
  content: string;
  vector_rank: number;
  bm25_rank: number;
  rrf_score: number;
}

export function readBaselineEvals(): EvalRow[] {
  try {
    const full = path.join(process.cwd(), "evals", "latest_report.json");
    return JSON.parse(fs.readFileSync(full, "utf8")) as EvalRow[];
  } catch {
    return [];
  }
}

export function readSchemaSql(): string {
  try {
    const full = path.join(process.cwd(), "sql", "schema.sql");
    return fs.readFileSync(full, "utf8");
  } catch {
    return "";
  }
}

export const RRF_PREVIEW_CORPUS: { source_id: string; namespace: string; content: string }[] = [
  {
    source_id: "arch/hybrid-rrf.md",
    namespace: "rag-guard-core",
    content:
      "Hybrid retrieval fuses pgvector HNSW cosine similarity with PostgreSQL tsvector GIN lexical ranking using Reciprocal Rank Fusion (RRF, k=60) in a single SQL query.",
  },
  {
    source_id: "arch/ingestion-idempotency.md",
    namespace: "rag-guard-core",
    content:
      "Idempotent ingestion hashes every document with SHA-256. Unchanged content_hash values skip re-embedding; failed files are quarantined in ingestion_dlq with stage and retryable flag.",
  },
  {
    source_id: "arch/self-correction.md",
    namespace: "rag-guard-core",
    content:
      "The rag_ask loop retrieves chunks, grades relevance with a typed schema, rewrites weak queries up to 2 times, and refuses cleanly on prompt injection or unanswerable inputs.",
  },
  {
    source_id: "arch/mcp-contract.md",
    namespace: "rag-guard-core",
    content:
      "Five MCP tools expose the accelerator to any agent host: rag_ingest, rag_retrieve, rag_ask, rag_list_namespaces, and rag_eval_status.",
  },
  {
    source_id: "evals/golden-40.md",
    namespace: "rag-guard-evals",
    content:
      "40 golden cases split across direct_fact, multi_hop, prompt_injection, and unanswerable categories. Baseline achieves 1.0 Recall@K and 1.0 refusal accuracy with avg_retries=2.0 on adversarial cases.",
  },
];

/** Deterministic offline RRF preview (used only when DATABASE_URL is not attached). */
export function runOfflineRrfPreview(query: string, topK = 4): RetrievalHit[] {
  const terms = query
    .toLowerCase()
    .split(/[^a-z0-9_]+/)
    .filter((t) => t.length > 1);

  const scoredLex = RRF_PREVIEW_CORPUS.map((doc, idx) => {
    const lower = `${doc.source_id} ${doc.content}`.toLowerCase();
    const hits = terms.reduce((acc, t) => acc + (lower.includes(t) ? 1 : 0), 0);
    return { doc, idx, lex: hits };
  });

  const lexOrder = [...scoredLex]
    .sort((a, b) => b.lex - a.lex || a.idx - b.idx)
    .map((x) => x.doc.source_id);

  // Soft semantic approximation using character bigram overlap
  const bigrams = (s: string) => {
    const set = new Set<string>();
    const clean = s.toLowerCase().replace(/[^a-z0-9]/g, "");
    for (let i = 0; i < clean.length - 1; i++) set.add(clean.slice(i, i + 2));
    return set;
  };
  const qBi = bigrams(query);
  const vecOrder = [...RRF_PREVIEW_CORPUS]
    .map((doc, idx) => {
      const dBi = bigrams(doc.content);
      let overlap = 0;
      for (const b of qBi) if (dBi.has(b)) overlap++;
      return { id: doc.source_id, idx, sim: overlap / Math.max(1, qBi.size) };
    })
    .sort((a, b) => b.sim - a.sim || a.idx - b.idx)
    .map((x) => x.id);

  const k = 60;
  return RRF_PREVIEW_CORPUS.map((doc) => {
    const vRank = vecOrder.indexOf(doc.source_id) + 1;
    const bRank = lexOrder.indexOf(doc.source_id) + 1;
    const rrf = 1 / (k + vRank) + 1 / (k + bRank);
    return {
      source_id: doc.source_id,
      namespace: doc.namespace,
      content: doc.content,
      vector_rank: vRank,
      bm25_rank: bRank,
      rrf_score: Number(rrf.toFixed(5)),
    };
  })
    .sort((a, b) => b.rrf_score - a.rrf_score)
    .slice(0, topK);
}
