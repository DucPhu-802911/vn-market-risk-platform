"""Chunk the corpus, embed it with Gemini and write the committed index (data/rag/index/).

Usage:
    python scripts/build_rag_index.py            # needs GEMINI_API_KEY (.env or environment)
    python scripts/build_rag_index.py --full     # re-embed every chunk instead of reusing unchanged ones
    python scripts/build_rag_index.py --check    # verify the committed index matches the current corpus
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from brief.llm_summary import get_gemini_api_key  # noqa: E402
from rag.embeddings import EMBED_DIM, EMBED_MODEL, GeminiEmbedder  # noqa: E402
import numpy as np  # noqa: E402

from rag.index import MANIFEST_FILE, build_chunks, corpus_hash, reusable_vectors, save_index  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--full", action="store_true", help="re-embed every chunk (ignore the committed vectors)")
    args = parser.parse_args()
    chunks = build_chunks()
    if args.check:
        manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
        ok = manifest["corpus_hash"] == corpus_hash(chunks) and manifest["n_chunks"] == len(chunks)
        print(f"index {'up to date' if ok else 'STALE'}: {len(chunks)} chunks, hash {corpus_hash(chunks)}")
        sys.exit(0 if ok else 1)
    t0 = time.monotonic()
    reused = [None] * len(chunks) if args.full else reusable_vectors(chunks, EMBED_MODEL, EMBED_DIM)
    todo = [i for i, v in enumerate(reused) if v is None]
    if todo:
        embedder = GeminiEmbedder(get_gemini_api_key())
        fresh = embedder.embed_documents([chunks[i].text for i in todo],
                                         titles=[chunks[i].citation for i in todo], progress=True)
        for i, v in zip(todo, fresh):
            reused[i] = v
    vectors = np.vstack(reused).astype(np.float32)
    save_index(chunks, vectors, EMBED_MODEL, EMBED_DIM)
    print(f"[OK] {len(chunks)} chunks ({len(todo)} embedded, {len(chunks) - len(todo)} reused) with "
          f"{EMBED_MODEL} ({EMBED_DIM}d) in {time.monotonic() - t0:.1f}s")


if __name__ == "__main__":
    main()
