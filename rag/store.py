"""Vector store on Qdrant.

Default: in-process Qdrant (`QdrantClient(":memory:")`) loaded from the committed index at API start-up,
so the free Render instance needs no extra service. With `QDRANT_URL` set (docker-compose), the same
code talks to a Qdrant server. If qdrant-client is not installed, a NumPy dot-product fallback is used.
"""
from __future__ import annotations

import os
from typing import List, Optional, Sequence, Tuple

import numpy as np

COLLECTION = "vn_market_regulations"


class VectorStore:
    def __init__(self, vectors: np.ndarray, payloads: Sequence[dict], url: Optional[str] = None) -> None:
        self.backend = "numpy"
        self._vectors = vectors
        self._client = None
        try:
            from qdrant_client import QdrantClient, models
        except ImportError:  # pragma: no cover - exercised only when qdrant-client is absent
            return
        url = url if url is not None else os.getenv("QDRANT_URL", "").strip()
        self._client = QdrantClient(url=url, timeout=10) if url else QdrantClient(":memory:")
        self.backend = "qdrant-server" if url else "qdrant-memory"
        dim = int(vectors.shape[1])
        if self._client.collection_exists(COLLECTION):
            info = self._client.get_collection(COLLECTION)
            if info.points_count == len(vectors):
                return  # server already holds this index (docker-compose restart)
            self._client.delete_collection(COLLECTION)
        self._client.create_collection(COLLECTION, vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE))
        points = [models.PointStruct(id=i, vector=vectors[i].tolist(), payload={"chunk_id": p.get("chunk_id"), "doc_id": p.get("doc_id")})
                  for i, p in enumerate(payloads)]
        for start in range(0, len(points), 256):
            self._client.upsert(COLLECTION, points=points[start:start + 256], wait=True)

    def search(self, query_vector: np.ndarray, k: int, doc_ids: Optional[Sequence[str]] = None) -> List[Tuple[int, float]]:
        if self._client is not None:
            from qdrant_client import models

            flt = None
            if doc_ids:
                flt = models.Filter(must=[models.FieldCondition(key="doc_id", match=models.MatchAny(any=list(doc_ids)))])
            res = self._client.query_points(COLLECTION, query=query_vector.tolist(), limit=k, query_filter=flt)
            return [(int(p.id), float(p.score)) for p in res.points]
        sims = self._vectors @ query_vector
        order = np.argsort(-sims)[:k]
        return [(int(i), float(sims[i])) for i in order]
