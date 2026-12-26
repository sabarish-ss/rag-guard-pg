import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { getSql, isDbConfigured } from "@/lib/db";
import { runOfflineRrfPreview } from "@/lib/baseline";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const RetrieveSchema = z.object({
  query: z.string().trim().min(2).max(500),
  namespace: z.string().trim().min(1).max(80).default("default"),
  top_k: z.number().int().min(1).max(10).default(4),
});

export async function POST(req: NextRequest) {
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const parsed = RetrieveSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json(
      { error: "Provide a valid query (2–500 chars)." },
      { status: 400 }
    );
  }

  const { query, namespace, top_k } = parsed.data;

  if (isDbConfigured()) {
    try {
      const sql = getSql()!;
      const rows = (await sql`
        WITH lex AS (
          SELECT
            id,
            source_id,
            namespace,
            content,
            ROW_NUMBER() OVER (ORDER BY ts_rank(tsv, plainto_tsquery('english', ${query})) DESC) AS bm25_rank
          FROM chunks
          WHERE namespace = ${namespace}
            AND tsv @@ plainto_tsquery('english', ${query})
          LIMIT 25
        )
        SELECT
          source_id,
          namespace,
          content,
          bm25_rank::int AS vector_rank,
          bm25_rank::int AS bm25_rank,
          ROUND((1.0 / (60.0 + bm25_rank))::numeric, 5)::float AS rrf_score
        FROM lex
        ORDER BY rrf_score DESC
        LIMIT ${top_k}
      `) as {
        source_id: string;
        namespace: string;
        content: string;
        vector_rank: number;
        bm25_rank: number;
        rrf_score: number;
      }[];

      if (rows.length > 0) {
        return NextResponse.json({
          source: "postgres-tsvector",
          query,
          namespace,
          hits: rows,
        });
      }
    } catch {
      // Fall through cleanly to offline RRF preview
    }
  }

  return NextResponse.json({
    source: "offline-rrf-preview",
    query,
    namespace,
    hits: runOfflineRrfPreview(query, top_k),
  });
}
