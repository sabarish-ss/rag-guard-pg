"""LLM and embedding provider adapters with bounded transient retries + offline fakes."""

from __future__ import annotations

import asyncio
import hashlib
import math
import random
import re
from dataclasses import dataclass
from typing import Protocol

import httpx

from rag_guard.config import Settings

RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class LLMResponse:
    text: str
    stop_reason: str = "stop"


class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class LLMProvider(Protocol):
    async def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse: ...


async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    json_payload: dict,
    headers: dict[str, str] | None = None,
    max_attempts: int = 3,
) -> dict:
    """Retry only transient HTTP errors (429/502/503/504) with full-jitter backoff."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            resp = await client.post(url, json=json_payload, headers=headers)
            if resp.status_code in RETRYABLE_STATUS_CODES:
                retry_after = resp.headers.get("Retry-After")
                wait = (
                    float(retry_after)
                    if retry_after and retry_after.isdigit()
                    else random.uniform(0.2, 0.5 * (2**attempt))
                )
                last_exc = httpx.HTTPStatusError(
                    f"Transient HTTP {resp.status_code}",
                    request=resp.request,
                    response=resp,
                )
                if attempt < max_attempts - 1:
                    await asyncio.sleep(wait)
                    continue
                raise last_exc
            resp.raise_for_status()
            return resp.json()
        except (httpx.ConnectError, httpx.ReadTimeout) as exc:
            last_exc = exc
            if attempt < max_attempts - 1:
                await asyncio.sleep(random.uniform(0.2, 0.5 * (2**attempt)))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Unexpected retry exit.")


def _fit_dim(vector: list[float], target_dim: int) -> list[float]:
    if len(vector) == target_dim:
        return vector
    if len(vector) > target_dim:
        return vector[:target_dim]
    return vector + [0.0] * (target_dim - len(vector))


# -------------------- EMBEDDING PROVIDERS --------------------


class HashEmbedder:
    """Zero-download deterministic bag-of-tokens embedder for local offline tests."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            tokens = re.findall(r"[a-z0-9]+", text.lower())
            for tok in tokens:
                digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest()
                idx = int.from_bytes(digest, "big") % self.dim
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 0.0:
                vec = [v / norm for v in vec]
            vectors.append(vec)
        return vectors


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str, dim: int, timeout: float = 30.0) -> None:
        self._url = f"{base_url.rstrip('/')}/api/embed"
        self._model = model
        self._dim = dim
        self._timeout = timeout

    async def embed(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            data = await _post_with_retry(
                client,
                self._url,
                json_payload={"model": self._model, "input": texts},
            )
        return [_fit_dim(list(map(float, emb)), self._dim) for emb in data["embeddings"]]


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str, dim: int, timeout: float = 30.0) -> None:
        self._model = model
        self._api_key = api_key
        self._dim = dim
        self._timeout = timeout
        self._url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": t}]},
                    "outputDimensionality": self._dim,
                }
                for t in texts
            ]
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            data = await _post_with_retry(
                client,
                self._url,
                json_payload=payload,
                headers={"x-goog-api-key": self._api_key},
            )
        return [_fit_dim(list(map(float, e["values"])), self._dim) for e in data["embeddings"]]


# -------------------- LLM PROVIDERS --------------------


class OllamaLLM:
    def __init__(self, base_url: str, model: str, timeout: float = 30.0) -> None:
        self._url = f"{base_url.rstrip('/')}/api/chat"
        self._model = model
        self._timeout = timeout

    async def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        payload = {
            "model": self._model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            data = await _post_with_retry(client, self._url, json_payload=payload)
        done_reason = str(data.get("done_reason") or "stop")
        return LLMResponse(
            text=str(data.get("message", {}).get("content", "")),
            stop_reason="max_tokens" if done_reason == "length" else done_reason,
        )


class GeminiLLM:
    def __init__(self, api_key: str, model: str, timeout: float = 30.0) -> None:
        self._api_key = api_key
        self._timeout = timeout
        self._url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    async def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            data = await _post_with_retry(
                client,
                self._url,
                json_payload=payload,
                headers={"x-goog-api-key": self._api_key},
            )
        candidate = (data.get("candidates") or [{}])[0]
        parts = candidate.get("content", {}).get("parts", [])
        text = "".join(str(p.get("text", "")) for p in parts)
        finish = str(candidate.get("finishReason") or "STOP")
        return LLMResponse(
            text=text,
            stop_reason="max_tokens" if finish == "MAX_TOKENS" else "stop",
        )


class FakeLLM:
    """Deterministic scripted LLM test double — zero external API calls."""

    def __init__(self, responses: list[str | LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    async def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls.append((system_prompt, user_prompt))
        if not self._responses:
            raise AssertionError("FakeLLM ran out of scripted responses.")
        item = self._responses.pop(0)
        return item if isinstance(item, LLMResponse) else LLMResponse(text=item)


# -------------------- FACTORY --------------------


def build_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embed_provider == "hash":
        return HashEmbedder(dim=settings.embed_dim)
    if settings.embed_provider == "ollama":
        return OllamaEmbedder(
            base_url=settings.ollama_base_url,
            model=settings.ollama_embed_model,
            dim=settings.embed_dim,
            timeout=settings.request_timeout_sec,
        )
    if settings.embed_provider == "gemini":
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required when EMBED_PROVIDER=gemini.")
        return GeminiEmbedder(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_embed_model,
            dim=settings.embed_dim,
            timeout=settings.request_timeout_sec,
        )
    raise ValueError(f"Unsupported embed_provider: {settings.embed_provider}")


def build_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "ollama":
        return OllamaLLM(
            base_url=settings.ollama_base_url,
            model=settings.ollama_llm_model,
            timeout=settings.request_timeout_sec,
        )
    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini.")
        return GeminiLLM(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_llm_model,
            timeout=settings.request_timeout_sec,
        )
    return FakeLLM([])
