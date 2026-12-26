import { NextResponse } from "next/server";
import { readSchemaSql } from "@/lib/baseline";

export const runtime = "nodejs";

export async function GET() {
  return NextResponse.json({ sql: readSchemaSql() });
}
