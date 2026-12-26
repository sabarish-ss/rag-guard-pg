import { NextResponse } from "next/server";
import { getSql, isDbConfigured } from "@/lib/db";
import { getMemoryChunks } from "@/lib/rag-engine";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  if (isDbConfigured()) {
    try {
      const sql = getSql()!;
      const rows = (await sql`
        SELECT
          namespace,
          COUNT(*)::int AS chunks,
          COUNT(DISTINCT source_id)::int AS sources,
          MAX(created_at) AS last_ingested
        FROM chunks
        GROUP BY namespace
        ORDER BY last_ingested DESC
      `) as { namespace: string; chunks: number; sources: number; last_ingested: string }[];
      return NextResponse.json({ storage: "postgres", namespaces: rows });
    } catch {
      // fall through
    }
  }

  const mem = getMemoryChunks();
  const map = new Map<string, { chunks: number; sources: Set<string>; last_ingested: string }>();
  for (const c of mem) {
    const cur = map.get(c.namespace) ?? { chunks: 0, sources: new Set<string>(), last_ingested: c.created_at };
    cur.chunks++;
    cur.sources.add(c.source_id);
    if (c.created_at > cur.last_ingested) cur.last_ingested = c.created_at;
    map.set(c.namespace, cur);
  }
  const namespaces = Array.from(map.entries()).map(([namespace, v]) => ({
    namespace,
    chunks: v.chunks,
    sources: v.sources.size,
    last_ingested: v.last_ingested,
  }));
  return NextResponse.json({ storage: "sandbox-memory", namespaces });
}
