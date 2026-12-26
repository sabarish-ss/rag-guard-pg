import { NextResponse } from "next/server";
import { getSql, isDbConfigured } from "@/lib/db";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  if (!isDbConfigured()) {
    return NextResponse.json({
      source: "disconnected",
      rows: [],
    });
  }
  try {
    const sql = getSql()!;
    const rows = await sql`
      SELECT id, namespace, source_id, file_format, error_stage, error_msg, retryable, created_at
      FROM ingestion_dlq
      ORDER BY created_at DESC
      LIMIT 25
    `;
    return NextResponse.json({ source: "postgres", rows });
  } catch {
    return NextResponse.json({ source: "disconnected", rows: [] });
  }
}
