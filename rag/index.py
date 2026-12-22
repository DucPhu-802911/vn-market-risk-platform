"""Precomputed RAG index committed to git: chunks.jsonl + vectors.npy (float16) + manifest.json.

Building it calls the embedding API once (`scripts/build_rag_index.py`); serving and CI only load it,
so the API never re-embeds the corpus and the retrieval evaluation runs without network access.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from rag.chunking import MAX_CHARS, Chunk, chunk_document
from rag.corpus import RAG_DIR, load_sources, load_text

INDEX_DIR = RAG_DIR / "index"
CHUNKS_FILE = INDEX_DIR / "chunks.jsonl"
VECTORS_FILE = INDEX_DIR / "vectors.npy"
MANIFEST_FILE = INDEX_DIR / "manifest.json"


def build_chunks() -> List[Chunk]:
    sources = load_sources()
    chunks: List[Chunk] = []
    for doc_id, doc in sources.items():
        chunks.extend(chunk_document(doc, load_text(doc_id)))
    return chunks


def corpus_hash(chunks: List[Chunk]) -> str:
    h = hashlib.sha256()
    for c in chunks:
        h.update(c.chunk_id.encode("utf-8"))
        h.update(c.text.encode("utf-8"))
    return h.hexdigest()[:16]


@dataclass
class RagIndex:
    chunks: List[Dict[str, Optional[str]]]
    vectors: Optional[np.ndarray]          # (n, dim) float32, L2-normalised; None = BM25-only
    manifest: Dict[str, object]
    sources: Dict[str, Dict[str, str]]

    @property
    def has_vectors(self) -> bool:
        return self.vectors is not None and len(self.vectors) == len(self.chunks)


def save_index(chunks: List[Chunk], vectors: np.ndarray, model: str, dim: int, index_dir: Path = INDEX_DIR) -> None:
    index_dir.mkdir(parents=True, exist_ok=True)
    with (index_dir / CHUNKS_FILE.name).open("w", encoding="utf-8", newline="\n") as fh:
        for c in chunks:
            fh.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")
    np.save(index_dir / VECTORS_FILE.name, vectors.astype(np.float16))
    manifest = {
        "embedding_model": model, "dim": dim, "n_chunks": len(chunks), "corpus_hash": corpus_hash(chunks),
        "max_chunk_chars": MAX_CHARS, "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "docs": sorted({c.doc_id for c in chunks}), "dtype": "float16", "normalized": True,
    }
    (index_dir / MANIFEST_FILE.name).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def reusable_vectors(chunks: List[Chunk], model: str, dim: int,
                     index_dir: Path = INDEX_DIR) -> List[Optional[np.ndarray]]:
    """Vectors from the committed index for chunks it already embedded with the same model and dimension.

    A chunk is reused only when its id, text and citation (the embedding title) are all unchanged, so a
    rebuild after a small corpus edit re-embeds just the edited chunks. Anything else maps to None.
    """
    out: List[Optional[np.ndarray]] = [None] * len(chunks)
    try:
        old = load_index(index_dir)
    except (OSError, ValueError):
        return out
    if (not old.has_vectors or old.manifest.get("embedding_model") != model
            or int(old.manifest.get("dim", -1)) != dim):
        return out
    by_key = {(c.get("chunk_id"), c.get("text"), c.get("citation")): i for i, c in enumerate(old.chunks)}
    for i, c in enumerate(chunks):
        j = by_key.get((c.chunk_id, c.text, c.citation))
        if j is not None:
            out[i] = old.vectors[j]
    return out


def load_index(index_dir: Path = INDEX_DIR) -> RagIndex:
    chunks = [json.loads(line) for line in (index_dir / CHUNKS_FILE.name).read_text(encoding="utf-8").splitlines() if line]
    vec_path = index_dir / VECTORS_FILE.name
    vectors = np.load(vec_path).astype(np.float32) if vec_path.exists() else None
    manifest = json.loads((index_dir / MANIFEST_FILE.name).read_text(encoding="utf-8"))
    return RagIndex(chunks, vectors, manifest, load_sources())
