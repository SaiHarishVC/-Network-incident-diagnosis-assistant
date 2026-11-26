"""Compact, dependency-free BM25 (Okapi BM25, k1=1.5, b=0.75).

Replaces a managed search service for the local-first hackathon track:
same demonstration behaviour (keyword retrieval with scores + citations),
fully inspectable by judges.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


@dataclass
class Chunk:
    doc_id: str
    section: str
    text: str
    metadata: dict = field(default_factory=dict)


class BM25Index:
    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.chunks: list[Chunk] = []
        self._doc_tokens: list[list[str]] = []
        self._doc_len: list[int] = []
        self._tf: list[dict[str, int]] = []
        self._df: dict[str, int] = {}
        self._avg_len = 0.0

    def add(self, chunk: Chunk) -> None:
        tokens = tokenize(chunk.text)
        self.chunks.append(chunk)
        self._doc_tokens.append(tokens)
        self._doc_len.append(len(tokens))
        tf: dict[str, int] = {}
        for t in tokens:
            tf[t] = tf.get(t, 0) + 1
        self._tf.append(tf)
        for term in tf:
            self._df[term] = self._df.get(term, 0) + 1
        self._avg_len = sum(self._doc_len) / max(len(self._doc_len), 1)

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        q_tokens = tokenize(query)
        n = len(self.chunks)
        if n == 0 or not q_tokens:
            return []
        scores = [0.0] * n
        for i in range(n):
            score = 0.0
            dl = self._doc_len[i] or 1
            for term in q_tokens:
                if term not in self._tf[i]:
                    continue
                f = self._tf[i][term]
                df = self._df.get(term, 0)
                idf = math.log((n - df + 0.5) / (df + 0.5) + 1.0)
                denom = f + self.k1 * (1 - self.b + self.b * dl / (self._avg_len or 1))
                score += idf * f * (self.k1 + 1) / denom
            scores[i] = score
        ranked = sorted(range(n), key=lambda i: scores[i], reverse=True)[:top_k]
        return [{"chunk": self.chunks[i], "score": round(scores[i], 4)}
                for i in ranked if scores[i] > 0]
