"""Hybrid retrieval: Reciprocal Rank Fusion (RRF) of BM25 and dense-vector rankings.

RRF score = sum over rankers of 1 / (k + rank). It needs no score calibration between BM25 (unbounded)
and cosine similarity, which is why it is the usual default for hybrid search. Without an embedder
(no API key) the retriever degrades to BM25 and says so in `mode_used`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from rag.bm25 import BM25
from rag.index import RagIndex
from rag.store import VectorStore

RRF_K = 60
CANDIDATES = 40
MODES = ("bm25", "vector", "hybrid")


@dataclass
class Hit:
    chunk: Dict[str, Optional[str]]
    score: float
    bm25_rank: Optional[int] = None
    vector_rank: Optional[int] = None
    source: Dict[str, str] = field(default_factory=dict)

    def to_citation(self) -> Dict[str, object]:
        return {
            "chunk_id": self.chunk["chunk_id"], "citation": self.chunk["citation"],
            "doc_title": self.source.get("title"), "doc_number": self.source.get("doc_number"),
            "issuer": self.source.get("issuer"), "url": self.source.get("url"), "accessed": self.source.get("accessed"),
            "status_note": self.source.get("status_note"), "score": round(self.score, 4),
            "bm25_rank": self.bm25_rank, "vector_rank": self.vector_rank,
        }


class HybridRetriever:
    def __init__(self, index: RagIndex, embed_query: Optional[Callable[..., np.ndarray]] = None,
                 store: Optional[VectorStore] = None) -> None:
        self.index = index
        self.bm25 = BM25([c["text"] or "" for c in index.chunks])
        self.embed_query = embed_query
        self.store = store if store is not None else (
            VectorStore(index.vectors, index.chunks) if index.has_vectors else None)

    @property
    def vector_ready(self) -> bool:
        return self.store is not None and self.embed_query is not None

    def _hit(self, i: int, score: float, br: Optional[int], vr: Optional[int]) -> Hit:
        ch = self.index.chunks[i]
        return Hit(ch, score, br, vr, self.index.sources.get(str(ch["doc_id"]), {}))

    def search(self, query: str, k: int = 5, mode: str = "hybrid", query_vector: Optional[np.ndarray] = None,
               doc_ids: Optional[Sequence[str]] = None, deadline: Optional[float] = None) -> Dict[str, object]:
        """`deadline` (`time.monotonic()` value) bounds the query embedding; past it the search uses BM25."""
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        allowed = set(doc_ids) if doc_ids else None
        bm = [(i, s) for i, s in self.bm25.top(query, CANDIDATES * 3)
              if allowed is None or self.index.chunks[i]["doc_id"] in allowed][:CANDIDATES]
        vec: List[tuple] = []
        mode_used = mode
        if mode in ("vector", "hybrid"):
            if query_vector is None and self.vector_ready:
                try:
                    query_vector = (self.embed_query(query) if deadline is None  # type: ignore[misc]
                                    else self.embed_query(query, deadline=deadline))  # type: ignore[misc]
                except Exception as exc:  # quota (429) / network: degrade to BM25 instead of failing the answer
                    mode_used = f"bm25 (vector unavailable: {type(exc).__name__})"
            if query_vector is not None and self.store is not None:
                vec = self.store.search(np.asarray(query_vector, dtype=np.float32), CANDIDATES, doc_ids)
            elif mode_used == mode:
                mode_used = "bm25 (vector unavailable)"
        if mode == "bm25" or not vec:
            hits = [self._hit(i, s, r + 1, None) for r, (i, s) in enumerate(bm[:k])]
        elif mode == "vector":
            hits = [self._hit(i, s, None, r + 1) for r, (i, s) in enumerate(vec[:k])]
        else:
            fused: Dict[int, float] = {}
            br = {i: r + 1 for r, (i, _) in enumerate(bm)}
            vr = {i: r + 1 for r, (i, _) in enumerate(vec)}
            for i in set(br) | set(vr):
                fused[i] = sum(1.0 / (RRF_K + rank[i]) for rank in (br, vr) if i in rank)
            order = sorted(fused, key=lambda i: -fused[i])[:k]
            hits = [self._hit(i, fused[i], br.get(i), vr.get(i)) for i in order]
        return {"query": query, "mode": mode, "mode_used": mode_used, "hits": hits}
