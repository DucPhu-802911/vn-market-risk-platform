"""Dependency-free Okapi BM25 tuned for Vietnamese.

Vietnamese words are multi-syllable ("ký quỹ", "chứng khoán"), so documents are indexed on syllable
unigrams AND bigrams. Tokens are diacritic-folded ("ký quỹ" == "ky quy"), so a query typed without
accents still matches; the bigrams keep that folding from conflating unrelated words.
"""
from __future__ import annotations

from collections import Counter
import math
import re
import unicodedata
from typing import Dict, Iterable, List, Sequence, Tuple

_WORD = re.compile(r"[0-9a-zA-ZÀ-ỹ]+(?:[.,][0-9]+)*")
_STOP = {
    "va", "cua", "cac", "la", "duoc", "theo", "trong", "cho", "co", "nay", "voi", "nhung", "mot", "khi",
    "tai", "ve", "de", "thi", "do", "tu", "den", "hoac", "khong", "phai", "nhu", "the", "nao", "gi", "bao",
    "nhieu", "the", "and", "of", "the", "to", "in", "is", "for", "on", "a", "an",
}


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d").replace("Đ", "d"))
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def tokenize(text: str) -> List[str]:
    syll = [t for t in _WORD.findall(fold(text))]
    uni = [t for t in syll if t not in _STOP and len(t) > 1 or t.isdigit()]
    bi = [f"{a}_{b}" for a, b in zip(syll, syll[1:]) if not (a in _STOP and b in _STOP)]
    return uni + bi


class BM25:
    def __init__(self, docs: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.tfs: List[Counter] = [Counter(tokenize(d)) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(self.tfs)
        self.idf: Dict[str, float] = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> List[float]:
        q = [t for t in tokenize(query) if t in self.idf]
        out: List[float] = []
        for tf, dl in zip(self.tfs, self.lens):
            s = 0.0
            norm = self.k1 * (1 - self.b + self.b * dl / self.avg) if self.avg else self.k1
            for t in q:
                f = tf.get(t, 0)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + norm)
            out.append(s)
        return out

    def top(self, query: str, k: int) -> List[Tuple[int, float]]:
        sc = self.scores(query)
        ranked = sorted(((i, s) for i, s in enumerate(sc) if s > 0), key=lambda x: -x[1])
        return ranked[:k]


def top_terms(texts: Iterable[str], n: int = 10) -> List[str]:
    c: Counter = Counter()
    for t in texts:
        c.update(x for x in tokenize(t) if "_" not in x)
    return [w for w, _ in c.most_common(n)]
