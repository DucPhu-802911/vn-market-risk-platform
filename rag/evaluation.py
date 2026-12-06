"""Offline retrieval evaluation: hit@k and MRR for BM25 vs vector vs hybrid on a labelled question set.

Relevance is labelled at article / section level ("qd87_2017_ubck:p1:Điều 9"), so every clause-chunk of
the right article counts. Query embeddings are cached in data/rag/eval/query_vectors.npy, which makes the
evaluation deterministic and network-free (it runs in CI); `--embed` refreshes the cache.
"""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import time
from typing import Dict, List, Optional, Sequence

import numpy as np

from rag.corpus import RAG_DIR
from rag.retriever import MODES, HybridRetriever

EVAL_DIR = RAG_DIR / "eval"
QUESTIONS_FILE = EVAL_DIR / "questions.jsonl"
QUERY_VECTORS_FILE = EVAL_DIR / "query_vectors.npy"
KS = (1, 3, 5)


def load_questions(path: Path = QUESTIONS_FILE) -> List[Dict[str, object]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def is_relevant(chunk_id: str, relevant: Sequence[str]) -> bool:
    return any(chunk_id == r or chunk_id.startswith(r + ":") or chunk_id.startswith(r + "#") for r in relevant)


def first_relevant_rank(chunk_ids: Sequence[str], relevant: Sequence[str]) -> Optional[int]:
    for rank, cid in enumerate(chunk_ids, 1):
        if is_relevant(cid, relevant):
            return rank
    return None


def evaluate(retriever: HybridRetriever, questions: List[Dict[str, object]],
             query_vectors: Optional[np.ndarray], k_max: int = 10) -> Dict[str, object]:
    report: Dict[str, object] = {"n_questions": len(questions), "modes": {}, "per_question": []}
    per_q: Dict[str, Dict[str, Optional[int]]] = {str(q["id"]): {} for q in questions}
    for mode in MODES:
        if mode != "bm25" and query_vectors is None:
            continue
        ranks: List[Optional[int]] = []
        lat: List[float] = []
        for i, q in enumerate(questions):
            qv = query_vectors[i] if query_vectors is not None else None
            t0 = time.perf_counter()
            res = retriever.search(str(q["question"]), k=k_max, mode=mode, query_vector=qv)
            lat.append((time.perf_counter() - t0) * 1000)
            rank = first_relevant_rank([h.chunk["chunk_id"] for h in res["hits"]], q["relevant"])  # type: ignore[arg-type]
            ranks.append(rank)
            per_q[str(q["id"])][mode] = rank
        m: Dict[str, float] = {f"hit@{k}": sum(1 for r in ranks if r and r <= k) / len(ranks) for k in KS}
        m["mrr@10"] = sum(1.0 / r for r in ranks if r) / len(ranks)
        m["p50_latency_ms"] = statistics.median(lat)
        report["modes"][mode] = {k: round(v, 4) for k, v in m.items()}  # type: ignore[index]
    report["per_question"] = [{"id": q["id"], "topic": q["topic"], "question": q["question"], **per_q[str(q["id"])]}
                              for q in questions]
    return report


def render_markdown(report: Dict[str, object], manifest: Dict[str, object]) -> str:
    modes: Dict[str, Dict[str, float]] = report["modes"]  # type: ignore[assignment]
    lines = [
        "# RAG Retrieval Evaluation",
        "",
        f"Labelled set: **{report['n_questions']}** Vietnamese/English questions about margin trading, price bands, "
        "trading rules, the Securities Law and the platform's own methodology "
        "(`data/rag/eval/questions.jsonl`). Relevance is labelled at article/section level.",
        f"Index: **{manifest.get('n_chunks')}** chunks, `{manifest.get('embedding_model')}` "
        f"({manifest.get('dim')}d), corpus hash `{manifest.get('corpus_hash')}`.",
        "",
        "| Retriever | Hit@1 | Hit@3 | Hit@5 | MRR@10 | p50 latency (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    names = {"bm25": "BM25 (syllable uni+bigrams, diacritic folding)", "vector": "Dense vector (Qdrant, cosine)",
             "hybrid": "Hybrid (Reciprocal Rank Fusion)"}
    for mode, m in modes.items():
        lines.append(f"| {names[mode]} | {m['hit@1']:.1%} | {m['hit@3']:.1%} | {m['hit@5']:.1%} | {m['mrr@10']:.3f} | "
                     f"{m['p50_latency_ms']:.1f} |")
    lines += ["", "Latency excludes the query-embedding API call (cached vectors); it measures local ranking only.",
              "", "## Per-question rank of the first relevant chunk (— = not in top 10)", "",
              "| # | Topic | Question | " + " | ".join(modes) + " |", "|---|---|---|" + "---:|" * len(modes)]
    for row in report["per_question"]:  # type: ignore[union-attr]
        cells = " | ".join("—" if row.get(m) is None else str(row.get(m)) for m in modes)
        lines.append(f"| {row['id']} | {row['topic']} | {row['question']} | {cells} |")
    return "\n".join(lines) + "\n"
