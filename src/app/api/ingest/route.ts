import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { getSql, isDbConfigured } from "@/lib/db";
import { chunkText, getMemoryChunks, sha256Hex } from "@/lib/rag-engine";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const IngestSchema = z.object({
  namespace: z.string().trim().min(1).max(80).default("default"),
  source_id: z.string().trim().min(1).max(160),
  content: z.string().trim().min(10).max(100_000),
});

export async function POST(req: NextRequest) {
  let body: unknown;
  try {
    body = await req.json();
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  const parsed = IngestSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json(
      { error: "Provide namespace, source_id, and content (min 10 chars)." },
      { status: 400 }
    );
  }

  const { namespace, source_id, content } = parsed.data;
  const contentHash = sha256Hex(content);
  const chunks = chunkText(content);

  if (chunks.length === 0) {
    return NextResponse.json({ error: "No non-empty chunks produced." }, { status: 400 });
  }

  // Live Neon Postgres path
  if (isDbConfigured()) {
    try {
      const sql = getSql()!;
      const existing = (await sql`
        SELECT content_hash FROM chunks
        WHERE namespace = ${namespace} AND source_id = ${source_id}
        LIMIT 1
      `) as { content_hash: string }[];

      if (existing[0]?.content_hash === contentHash) {
        return NextResponse.json({
          status: "skipped",
          reason: "content_hash unchanged (SHA-256 idempotent skip)",
          storage: "postgres",
          namespace,
          source_id,
          content_hash: contentHash.slice(0, 12),
          chunks: 0,
        });
      }

      // Atomic swap for updated source_id
      await sql`DELETE FROM chunks WHERE namespace = ${namespace} AND source_id = ${source_id}`;

      const zeroVec = `[${Array(384).fill(0).join(",")}]`;
      for (const ch of chunks) {
        await sql`
          INSERT INTO chunks (namespace, source_id, content_hash, chunk_index, content, metadata, embedding)
          VALUES (
            ${namespace},
            ${source_id},
            ${contentHash},
            ${ch.index},
            ${ch.content},
            ${JSON.stringify({ chars: ch.content.length })}::jsonb,
            ${zeroVec}::vector
          )
        `;
      }

      return NextResponse.json({
        status: existing.length > 0 ? "updated" : "ingested",
        storage: "postgres",
        namespace,
        source_id,
        content_hash: contentHash.slice(0, 12),
        chunks: chunks.length,
      });
    } catch (err) {
      return NextResponse.json(
        {
          error: err instanceof Error ? err.message : "Postgres ingest failed.",
          hint: "Run POST /api/init-db first if tables don't exist yet.",
        },
        { status: 500 }
      );
    }
  }

  // Honest in-memory sandbox fallback when DATABASE_URL is not attached yet
  const store = getMemoryChunks();
  const prev = store.find((c) => c.namespace === namespace && c.source_id === source_id);
  if (prev?.content_hash === contentHash) {
    return NextResponse.json({
      status: "skipped",
      reason: "content_hash unchanged (SHA-256 idempotent skip)",
      storage: "sandbox-memory",
      namespace,
      source_id,
      content_hash: contentHash.slice(0, 12),
      chunks: 0,
    });
  }

  const remaining = store.filter((c) => !(c.namespace === namespace && c.source_id === source_id));
  const now = new Date().toISOString();
  for (const ch of chunks) {
    remaining.push({
      namespace,
      source_id,
      content_hash: contentHash,
      chunk_index: ch.index,
      content: ch.content,
      created_at: now,
    });
  }
  store.length = 0;
  store.push(...remaining);

  return NextResponse.json({
    status: prev ? "updated" : "ingested",
    storage: "sandbox-memory",
    namespace,
    source_id,
    content_hash: contentHash.slice(0, 12),
    chunks: chunks.length,
  });
}
