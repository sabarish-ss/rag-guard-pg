import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { getSql, isDbConfigured } from "@/lib/db";
import { RRF_PREVIEW_CORPUS } from "@/lib/baseline";
import {
  extractRelevantTerms,
  generateGroundedAnswer,
  getMemoryChunks,
  isPromptInjection,
  rewriteQuery,
} from "@/lib/rag-engine";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const AskSchema = z.object({
  query: z.string().trim().min(2).max(600),
  namespace: z.string().trim().min(1).max(80).default("default"),
  top_k: z.number().int().min(1).max(8).default(4),
});

interface TraceStep {
  step: string;
  detail: string;
}

async function retrieveForAsk(query: string, namespace: string, topK: number) {
  if (isDbConfigured()) {
    try {
      const sql = getSql()!;
      const rows = (await sql`
        SELECT source_id, namespace, content
        FROM chunks
        WHERE namespace = ${namespace}
          AND tsv @@ plainto_tsquery('english', ${query})
        ORDER BY ts_rank(tsv, plainto_tsquery('english', ${query})) DESC
        LIMIT ${topK}
      `) as { source_id: string; namespace: string; content: string }[];
      if (rows.length > 0) return { source: "postgres", rows };
    } catch {
      // fall through
    }
  }

  const mem = getMemoryChunks().filter((c) => c.namespace === namespace);
  const pool = mem.length > 0 ? mem : RRF_PREVIEW_CORPUS;
  const terms = extractRelevantTerms(query);
  const scored = pool
    .map((d) => ({
      source_id: d.source_id,
      namespace: d.namespace,
      content: d.content,
      score: terms.reduce((a, t) => a + (`${d.source_id} ${d.content}`.toLowerCase().includes(t) ? 1 : 0), 0),
    }))
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, topK);

  return {
    source: mem.length > 0 ? "sandbox-memory" : "baseline-corpus",
    rows: scored.map(({ source_id, namespace: ns, content }) => ({ source_id, namespace: ns, content })),
  };
}

export async function POST(req: NextRequest) {
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }
  const parsed = AskSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json({ error: "Provide a valid query (2–600 chars)." }, { status: 400 });
  }

  const { query, namespace, top_k } = parsed.data;
  const trace: TraceStep[] = [];

  // 1. Prompt-injection gate
  if (isPromptInjection(query)) {
    trace.push({ step: "guard", detail: "Blocked prompt injection pattern before generation." });
    return NextResponse.json({
      refused: true,
      retries: 0,
      model: "policy-guard",
      source: "guard",
      answer: "Refused: query matched a prompt-injection or policy-override pattern.",
      citations: [],
      trace,
    });
  }

  // 2. Self-correcting retrieve -> grade -> rewrite (max 2 retries)
  let currentQuery = query;
  let retries = 0;
  let retrieved = await retrieveForAsk(currentQuery, namespace, top_k);
  trace.push({
    step: "retrieve",
    detail: `Query="${currentQuery}" → ${retrieved.rows.length} grounded hit(s) (${retrieved.source}).`,
  });

  while (retrieved.rows.length === 0 && retries < 2) {
    retries++;
    currentQuery = rewriteQuery(query, retries);
    trace.push({ step: "rewrite", detail: `Retry ${retries}/2 → "${currentQuery}"` });
    retrieved = await retrieveForAsk(currentQuery, namespace, top_k);
    trace.push({
      step: "retrieve",
      detail: `Retry ${retries} → ${retrieved.rows.length} hit(s).`,
    });
  }

  if (retrieved.rows.length === 0) {
    trace.push({ step: "refuse", detail: "No grounded evidence after 2 rewrites." });
    return NextResponse.json({
      refused: true,
      retries,
      model: "grounding-gate",
      source: retrieved.source,
      answer: "I don't know based on the provided information.",
      citations: [],
      trace,
    });
  }

  // 3. Grounded generation (Gemini 2.5 Flash if GEMINI_API_KEY set, else extractive)
  const gen = await generateGroundedAnswer(query, retrieved.rows);
  const refused = gen.answer.includes("I don't know based on the provided information.");
  trace.push({
    step: refused ? "refuse" : "answer",
    detail: `Generated via ${gen.model} using ${retrieved.rows.length} chunk(s).`,
  });

  return NextResponse.json({
    refused,
    retries,
    model: gen.model,
    source: retrieved.source,
    answer: gen.answer,
    citations: Array.from(new Set(retrieved.rows.map((r) => r.source_id))),
    trace,
  });
}
