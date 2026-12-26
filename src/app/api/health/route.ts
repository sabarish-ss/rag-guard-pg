import { NextResponse } from "next/server";
import { getSql, isDbConfigured } from "@/lib/db";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  if (!isDbConfigured()) {
    return NextResponse.json({
      status: "ok",
      mode: "snapshot",
      postgres: {
        connected: false,
        reason: "DATABASE_URL not attached yet. Connect Neon Postgres via Vercel Marketplace.",
      },
    });
  }

  try {
    const sql = getSql()!;
    const rows = (await sql`SELECT count(*)::int AS chunks FROM chunks`) as { chunks: number }[];
    return NextResponse.json({
      status: "ok",
      mode: "live-postgres",
      postgres: {
        connected: true,
        chunks: rows[0]?.chunks ?? 0,
      },
    });
  } catch (err) {
    return NextResponse.json(
      {
        status: "degraded",
        mode: "snapshot",
        postgres: {
          connected: false,
          reason: err instanceof Error ? err.message : "Database query failed.",
        },
      },
      { status: 200 }
    );
  }
}
