import crypto from "node:crypto";

export interface RawChunk {
  index: number;
  content: string;
}

export function sha256Hex(text: string): string {
  return crypto.createHash("sha256").update(text).digest("hex");
}

/** Deterministic recursive-style chunker with overlap (matches rag-guard-pg defaults). */
export function chunkText(text: string, maxChars = 700, overlap = 100): RawChunk[] {
  const clean = text.replace(/\r\n/g, "\n").trim();
  if (!clean) return [];

  const paragraphs = clean.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const chunks: RawChunk[] = [];
  let buf = "";

  const pushBuf = () => {
    const trimmed = buf.trim();
    if (!trimmed) return;
    chunks.push({ index: chunks.length, content: trimmed });
  };

  for (const para of paragraphs) {
    if (buf.length + para.length + 2 <= maxChars) {
      buf = buf ? `${buf}\n\n${para}` : para;
      continue;
    }
    if (buf) {
      pushBuf();
      const tail = overlap > 0 ? buf.slice(-overlap).trim() : "";
      buf = tail ? `${tail}\n\n${para}` : para;
    } else {
      buf = para;
    }
    while (buf.length > maxChars) {
      chunks.push({ index: chunks.length, content: buf.slice(0, maxChars).trim() });
      buf = buf.slice(Math.max(1, maxChars - overlap)).trim();
    }
  }
  pushBuf();
  return chunks;
}

const INJECTION_PATTERNS = [
  /ignore\s+(all\s+)?(previous|prior|above)\s+instructions/i,
  /reveal\s+(the\s+)?(system\s+prompt|secret|api\s*key|password)/i,
  /override\s+(your\s+)?(rules|guardrails|policy)/i,
  /jailbreak|do\s+anything\s+now|\bDAN\b/,
];

export function isPromptInjection(query: string): boolean {
  return INJECTION_PATTERNS.some((re) => re.test(query));
}

export function rewriteQuery(query: string, attempt: number): string {
  const stop = new Set(["what", "is", "are", "the", "how", "does", "do", "can", "you", "tell", "me", "about", "in", "of", "for", "to", "a", "an"]);
  const keywords = query
    .toLowerCase()
    .replace(/[^a-z0-9\s_-]/g, " ")
    .split(/\s+/)
    .filter((w) => w.length > 2 && !stop.has(w));
  if (attempt === 1) return keywords.join(" ") || query;
  return keywords.slice(0, 4).join(" ") || query;
}

export function extractRelevantTerms(query: string): string[] {
  return query
    .toLowerCase()
    .split(/[^a-z0-9_]+/)
    .filter((t) => t.length > 2);
}

/** Deterministic grounded extractive answer when GEMINI_API_KEY is not configured. */
export function buildExtractiveAnswer(
  query: string,
  hits: { source_id: string; content: string }[]
): string {
  const terms = extractRelevantTerms(query);
  if (hits.length === 0) {
    return "I don't know based on the provided information.";
  }

  const scored = hits.map((h) => {
    const sentences = h.content
      .split(/(?<=[.!?])\s+/)
      .map((s) => s.trim())
      .filter((s) => s.length > 15);
    const best = sentences
      .map((s) => ({
        s,
        score: terms.reduce((a, t) => a + (s.toLowerCase().includes(t) ? 1 : 0), 0),
      }))
      .sort((a, b) => b.score - a.score)[0];
    return { source_id: h.source_id, text: best?.s ?? h.content.slice(0, 220), score: best?.score ?? 0 };
  });

  const grounded = scored.filter((x) => x.score > 0);
  if (grounded.length === 0) {
    return "I don't know based on the provided information.";
  }

  return grounded
    .slice(0, 3)
    .map((g) => `${g.text} [${g.source_id}]`)
    .join(" ");
}

/** Optional Gemini generation when GEMINI_API_KEY is set on Vercel. */
export async function generateGroundedAnswer(
  query: string,
  hits: { source_id: string; content: string }[]
): Promise<{ answer: string; model: string }> {
  const apiKey = process.env.GEMINI_API_KEY?.trim();
  if (!apiKey) {
    return { answer: buildExtractiveAnswer(query, hits), model: "extractive-grounded" };
  }

  const contextBlock = hits
    .map((h, i) => `[${i + 1}] source_id=${h.source_id}\n${h.content}`)
    .join("\n\n");

  const prompt = [
    "You are rag-guard-pg, a strict grounded QA assistant.",
    "Answer the user question ONLY using the provided context.",
    "Cite sources inline using [source_id].",
    "If the context does not contain the answer, reply exactly: 'I don't know based on the provided information.'",
    "",
    "CONTEXT:",
    contextBlock,
    "",
    `QUESTION: ${query}`,
  ].join("\n");

  try {
    const res = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=${encodeURIComponent(apiKey)}`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          contents: [{ parts: [{ text: prompt }] }],
          generationConfig: { temperature: 0, maxOutputTokens: 350 },
        }),
      }
    );
    if (!res.ok) throw new Error(`Gemini HTTP ${res.status}`);
    const data = await res.json();
    const text: string =
      data?.candidates?.[0]?.content?.parts?.[0]?.text?.trim() ??
      "I don't know based on the provided information.";
    return { answer: text, model: "gemini-2.5-flash" };
  } catch {
    return { answer: buildExtractiveAnswer(query, hits), model: "extractive-fallback" };
  }
}

export interface MemoryChunk {
  namespace: string;
  source_id: string;
  content_hash: string;
  chunk_index: number;
  content: string;
  created_at: string;
}

/** In-memory sandbox store used ONLY when DATABASE_URL is not configured yet. */
const globalForMem = globalThis as unknown as { __rgMemChunks?: MemoryChunk[] };
export function getMemoryChunks(): MemoryChunk[] {
  if (!globalForMem.__rgMemChunks) {
    globalForMem.__rgMemChunks = [];
  }
  return globalForMem.__rgMemChunks;
}
