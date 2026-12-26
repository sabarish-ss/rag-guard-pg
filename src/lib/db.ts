import { neon } from "@neondatabase/serverless";

export type SqlClient = ReturnType<typeof neon>;

let _sql: SqlClient | null = null;

export function isDbConfigured(): boolean {
  return Boolean(process.env.DATABASE_URL?.trim());
}

/** Lazy Neon Postgres client — safe during Next.js build when DATABASE_URL is absent. */
export function getSql(): SqlClient | null {
  const url = process.env.DATABASE_URL?.trim();
  if (!url) return null;
  if (!_sql) {
    _sql = neon(url);
  }
  return _sql;
}
