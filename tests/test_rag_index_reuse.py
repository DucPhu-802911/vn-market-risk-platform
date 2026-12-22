"""The index builder reuses committed vectors for unchanged chunks and re-embeds only edited ones."""
from __future__ import annotations

import numpy as np

from rag.chunking import Chunk
from rag.index import load_index, reusable_vectors, save_index


def _chunk(cid: str, text: str, citation: str = "TT96, Điều 1") -> Chunk:
    return Chunk(chunk_id=cid, doc_id="tt96_2020", text=text, citation=citation)


def test_reuses_only_identical_chunks_with_same_model(tmp_path) -> None:
    old = [_chunk("a", "alpha"), _chunk("b", "beta"), _chunk("c", "gamma")]
    vecs = np.eye(3, 4, dtype=np.float32)
    save_index(old, vecs, "m1", 4, index_dir=tmp_path)

    new = [_chunk("a", "alpha"), _chunk("b", "beta edited"), _chunk("c", "gamma", citation="TT96, Điều 2"),
           _chunk("d", "delta")]
    got = reusable_vectors(new, "m1", 4, index_dir=tmp_path)
    assert np.allclose(got[0], load_index(tmp_path).vectors[0])
    assert got[1] is None  # text changed
    assert got[2] is None  # citation (embedding title) changed
    assert got[3] is None  # new chunk


def test_no_reuse_across_models_or_dims_or_missing_index(tmp_path) -> None:
    chunks = [_chunk("a", "alpha")]
    save_index(chunks, np.ones((1, 4), dtype=np.float32) / 2, "m1", 4, index_dir=tmp_path)
    assert reusable_vectors(chunks, "m2", 4, index_dir=tmp_path) == [None]
    assert reusable_vectors(chunks, "m1", 8, index_dir=tmp_path) == [None]
    assert reusable_vectors(chunks, "m1", 4, index_dir=tmp_path / "missing") == [None]
