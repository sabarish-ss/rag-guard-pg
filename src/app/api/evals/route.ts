import { NextResponse } from "next/server";
import { getSql, isDbConfigured } from "@/lib/db";
import { readBaselineEvals, type EvalRow } from "@/lib/baseline";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  if (isDbConfigured()) {
    try {
      const sql = getSql()!;
      const rows = (await sql`
        SELECT DISTINCT ON (category)
          run_tag, category, total_cases, recall_at_k, faithfulness, refusal_acc, avg_retries, avg_latency_ms
        FROM eval_runs
        ORDER BY category, created_at DESC
      `) as EvalRow[];
      if (rows.length > 0) {
        return NextResponse.json({ source: "postgres", rows });
      }
    } catch {
      // Fall through cleanly to verified baseline snapshot
    }
  }
  return NextResponse.json({
    source: "baseline-snapshot",
    rows: readBaselineEvals(),
  });
}
