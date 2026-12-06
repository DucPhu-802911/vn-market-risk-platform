"""Chunk the corpus, embed it with Gemini and write the committed index (data/rag/index/).

Usage:
    python scripts/build_rag_index.py            # needs GEMINI_API_KEY (.env or environment)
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
from rag.index import MANIFEST_FILE, build_chunks, corpus_hash, save_index  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    chunks = build_chunks()
    if args.check:
        manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
        ok = manifest["corpus_hash"] == corpus_hash(chunks) and manifest["n_chunks"] == len(chunks)
        print(f"index {'up to date' if ok else 'STALE'}: {len(chunks)} chunks, hash {corpus_hash(chunks)}")
        sys.exit(0 if ok else 1)
    t0 = time.monotonic()
    embedder = GeminiEmbedder(get_gemini_api_key())
    titles = [c.citation for c in chunks]
    vectors = embedder.embed_documents([c.text for c in chunks], titles=titles, progress=True)
    save_index(chunks, vectors, EMBED_MODEL, EMBED_DIM)
    print(f"[OK] {len(chunks)} chunks embedded with {EMBED_MODEL} ({EMBED_DIM}d) in {time.monotonic() - t0:.1f}s")


if __name__ == "__main__":
    main()
