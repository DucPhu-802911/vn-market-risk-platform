"""Gemini text embeddings (`gemini-embedding-001`, free tier) with batching, retry and L2 normalisation.

Matryoshka truncation to 768 dims keeps the committed index small (~0.6 MB as float16); truncated
vectors are not unit length, so they are re-normalised (cosine == dot product afterwards).
The key travels only in the `x-goog-api-key` header and never appears in errors or logs.
"""
from __future__ import annotations

import os
import time
from typing import List, Optional, Sequence

import numpy as np
import requests

EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = 768
_BATCH = 50
# Interactive callers (API, MCP): one quick retry inside this budget, then the retriever uses BM25.
QUERY_BUDGET_S = 5.0
_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"


class EmbeddingError(RuntimeError):
    pass


def l2_normalize(mat: np.ndarray) -> np.ndarray:
    mat = np.asarray(mat, dtype=np.float32)
    norms = np.linalg.norm(mat, axis=-1, keepdims=True)
    return mat / np.where(norms == 0, 1.0, norms)


def interactive_embedder(api_key: str) -> "GeminiEmbedder":
    """Embedder for a waiting user: bounded by `QUERY_BUDGET_S` instead of the 5/10/20 s quota back-off."""
    return GeminiEmbedder(api_key, max_retries=1, query_budget_s=QUERY_BUDGET_S)


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str = EMBED_MODEL, dim: int = EMBED_DIM, timeout: float = 30.0,
                 max_retries: int = 6, session: Optional[requests.Session] = None,
                 query_budget_s: Optional[float] = None) -> None:
        if not api_key:
            raise EmbeddingError("GEMINI_API_KEY is not configured")
        self._key = api_key
        self.model, self.dim, self.timeout, self.max_retries = model, dim, timeout, max_retries
        self._http = session or requests.Session()
        self.query_budget_s = query_budget_s  # None (index builds, evaluations) = patient free-tier back-off

    def _call(self, texts: Sequence[str], task: str, titles: Optional[Sequence[str]] = None,
              deadline: Optional[float] = None) -> np.ndarray:
        """``deadline`` (``time.monotonic()`` value) bounds requests and back-off sleeps: past it the call
        fails fast with ``EmbeddingError`` instead of retrying (callers then degrade to BM25)."""
        reqs = []
        for i, t in enumerate(texts):
            r = {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}, "taskType": task,
                 "outputDimensionality": self.dim}
            if titles and task == "RETRIEVAL_DOCUMENT":
                r["title"] = titles[i]
            reqs.append(r)
        delay = 5.0 if deadline is None or self.query_budget_s is None else 1.0
        for attempt in range(self.max_retries + 1):
            timeout = self.timeout
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise EmbeddingError("embedding time budget exhausted")
                timeout = min(timeout, remaining)
            resp = self._http.post(_ENDPOINT.format(model=self.model), headers={"x-goog-api-key": self._key},
                                   json={"requests": reqs}, timeout=timeout)
            if resp.status_code == 200:
                vecs = [e["values"] for e in resp.json()["embeddings"]]
                return l2_normalize(np.array(vecs, dtype=np.float32))
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                if deadline is not None and time.monotonic() + delay >= deadline:
                    raise EmbeddingError(f"embedding retry would exceed the time budget (HTTP {resp.status_code})")
                time.sleep(delay)  # free-tier per-minute quota: back off and retry
                delay = min(delay * 2, 60.0)
                continue
            msg = resp.text[:200].replace(self._key, "****")
            raise EmbeddingError(f"embedding request failed (HTTP {resp.status_code}): {msg}")
        raise EmbeddingError("embedding request failed after retries")

    def embed_documents(self, texts: Sequence[str], titles: Optional[Sequence[str]] = None,
                        progress: bool = False) -> np.ndarray:
        out: List[np.ndarray] = []
        for start in range(0, len(texts), _BATCH):
            part_titles = titles[start:start + _BATCH] if titles else None
            out.append(self._call(texts[start:start + _BATCH], "RETRIEVAL_DOCUMENT", part_titles))
            if progress:
                print(f"  embedded {min(start + _BATCH, len(texts))}/{len(texts)}", flush=True)
        return np.vstack(out) if out else np.zeros((0, self.dim), dtype=np.float32)

    def embed_query(self, text: str, deadline: Optional[float] = None) -> np.ndarray:
        if self.query_budget_s is not None:
            own = time.monotonic() + self.query_budget_s
            deadline = own if deadline is None else min(deadline, own)
        return self._call([text], "RETRIEVAL_QUERY", deadline=deadline)[0]

    def embed_queries(self, texts: Sequence[str]) -> np.ndarray:
        return np.vstack([self._call(texts[i:i + _BATCH], "RETRIEVAL_QUERY") for i in range(0, len(texts), _BATCH)])
