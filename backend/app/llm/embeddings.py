from __future__ import annotations

import hashlib
import math
import re
from typing import Sequence

import httpx
import numpy as np

from app.config import Settings, get_settings

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

# Lightweight domain concept expansion for deterministic local dense vectors
CONCEPT_CLUSTERS: dict[str, tuple[str, ...]] = {
    "rate_limit": ("429", "rate", "limit", "quota", "burst", "throttle", "batch", "retry_after"),
    "webhook_auth": ("401", "webhook", "hmac", "signature", "mismatch", "sha256", "timestamp", "raw_body", "express"),
    "oauth_session": ("409", "oauth", "refresh", "token", "logout", "concurrent", "tab", "sdk", "session", "login"),
    "csv_export": ("504", "export", "csv", "timeout", "gateway", "async_cursor", "rows", "stream"),
    "billing_lock": ("423", "billing", "invoice", "charge", "stripe", "lock", "redis", "idempotency", "duplicate"),
}


def tokenize_for_code_and_text(text: str) -> list[str]:
    """Tokenize text preserving error codes, snake_case parts, camelCase parts, and paths."""
    raw_tokens = TOKEN_RE.findall(text)
    tokens: list[str] = []
    for tok in raw_tokens:
        lower = tok.lower()
        tokens.append(lower)
        # Split snake_case and camelCase into sub-tokens while preserving exact code token
        for part in CAMEL_SPLIT_RE.sub(" ", tok).replace("_", " ").split():
            p = part.lower()
            if p and p != lower:
                tokens.append(p)
    return tokens


class EmbeddingProvider:
    """Provides dense vector embeddings with OpenAI/Gemini support and deterministic local fallback."""

    def __init__(self, settings: Settings | None = None, dim: int = 384) -> None:
        self.settings = settings or get_settings()
        self.dim = dim

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.settings.openai_api_key.strip() and self.settings.llm_provider in ("auto", "openai"):
            try:
                return self._embed_openai(texts)
            except Exception:
                pass
        return [self._local_semantic_hash_embedding(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]

    def _embed_openai(self, texts: Sequence[str]) -> list[list[float]]:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{self.settings.openai_base_url.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                json={"model": "text-embedding-3-small", "input": list(texts)},
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            vecs = [item["embedding"][: self.dim] for item in data]
            return vecs

    def _local_semantic_hash_embedding(self, text: str) -> list[float]:
        """Deterministic 384-d unit vector combining sub-tokens, char 3-grams, and concept clusters."""
        vec = np.zeros(self.dim, dtype=np.float32)
        tokens = tokenize_for_code_and_text(text)

        for idx, tok in enumerate(tokens):
            weight = 1.6 if "_" in tok or tok.isdigit() else 1.0
            self._accumulate_feature(vec, f"tok:{tok}", weight)
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    self._accumulate_feature(vec, f"tri:{tok[i:i+3]}", 0.35)
            if idx + 1 < len(tokens):
                self._accumulate_feature(vec, f"bi:{tok}_{tokens[idx + 1]}", 0.7)

        token_set = set(tokens)
        for cluster_name, keywords in CONCEPT_CLUSTERS.items():
            hits = sum(1 for kw in keywords if kw in token_set)
            if hits:
                self._accumulate_feature(vec, f"cluster:{cluster_name}", 1.5 * math.sqrt(hits))

        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        else:
            vec[0] = 1.0
        return vec.tolist()

    def _accumulate_feature(self, vec: np.ndarray, key: str, weight: float) -> None:
        digest = hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % self.dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign * weight
