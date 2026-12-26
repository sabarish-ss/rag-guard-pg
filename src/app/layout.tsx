import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "rag-guard-pg · Hybrid RAG Accelerator",
  description:
    "MCP-first, self-correcting Hybrid RAG accelerator on PostgreSQL + pgvector (HNSW + tsvector GIN + RRF SQL) with SHA-256 idempotency, DLQ quarantine, and 40 golden evals.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="min-h-screen font-sans bg-bg text-fg">{children}</body>
    </html>
  );
}
