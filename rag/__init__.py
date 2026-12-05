"""Retrieval-augmented generation (RAG) + ReAct agent for the VN Market Risk Platform.

Corpus: Vietnamese securities regulations (margin trading, trading rules, price bands) plus the
project's own methodology documents. Pipeline:

    corpus.py      PDF / HTML -> clean text (data/rag/text/*.txt + data/rag/sources.json)
    chunking.py    legal-structure-aware chunks (Chương / Điều / khoản) with citation metadata
    embeddings.py  Gemini `gemini-embedding-001` (768-d, L2-normalised)
    index.py       precomputed index committed to git (chunks.jsonl + vectors.npy)
    bm25.py        dependency-free BM25 with Vietnamese diacritic folding
    store.py       Qdrant (in-process `:memory:` by default, server via QDRANT_URL)
    retriever.py   hybrid retrieval = Reciprocal Rank Fusion of BM25 + vector rankings
    tokens.py      token estimation + context packing under a token budget
    tools.py       agent tools over the risk bundle and the regulation index
    agent.py       ReAct loop on Gemini function calling, numeric guard over tool outputs
"""
