"""Deterministic pure-Python TF-IDF cosine vector index."""

from __future__ import annotations

from collections import Counter
import math
from typing import Sequence

from ragcore.bm25 import tokenize
from ragcore.models import Chunk


def _char_ngrams(token: str, n: int = 3) -> list[str]:
    if len(token) < n:
        return [token]
    return [token[i : i + n] for i in range(len(token) - n + 1)]


def _embed_terms(text: str) -> list[str]:
    tokens = tokenize(text)
    feats: list[str] = []
    for tok in tokens:
        feats.append(f"w:{tok}")
        for ng in _char_ngrams(tok, 3):
            feats.append(f"c:{ng}")
    return feats


class DenseVectorIndex:
    """Lightweight cosine-similarity index using word + char-trigram TF-IDF vectors."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunks = list(chunks)
        self._idf: dict[str, float] = {}
        self._vectors: list[dict[str, float]] = []
        self._build()

    def _to_vector(self, text: str) -> dict[str, float]:
        tf = Counter(_embed_terms(text))
        vec: dict[str, float] = {}
        norm_sq = 0.0
        for feat, count in tf.items():
            idf = self._idf.get(feat, 0.0)
            if idf <= 0.0:
                continue
            w = (1.0 + math.log(count)) * idf
            vec[feat] = w
            norm_sq += w * w
        norm = math.sqrt(norm_sq)
        if norm > 0.0:
            for feat in list(vec):
                vec[feat] /= norm
        return vec

    def _build(self) -> None:
        n_docs = len(self.chunks)
        if n_docs == 0:
            return
        df_counts: Counter[str] = Counter()
        for ch in self.chunks:
            feats = set(_embed_terms(f"{ch.title} {ch.heading_path} {ch.content}"))
            for f in feats:
                df_counts[f] += 1
        for feat, df in df_counts.items():
            self._idf[feat] = math.log((n_docs + 1.0) / (df + 1.0)) + 1.0
        for ch in self.chunks:
            self._vectors.append(self._to_vector(f"{ch.title} {ch.heading_path} {ch.content}"))

    def search(self, query: str, top_k: int = 20) -> list[tuple[int, float]]:
        """Return up to top_k (chunk_idx, cosine_similarity) pairs."""
        if not self.chunks:
            return []
        qvec = self._to_vector(query)
        if not qvec:
            return []
        scores: list[tuple[int, float]] = []
        for idx, dvec in enumerate(self._vectors):
            dot = sum(val * dvec.get(feat, 0.0) for feat, val in qvec.items())
            if dot > 0.0:
                scores.append((idx, dot))
        scores.sort(key=lambda item: (-item[1], self.chunks[item[0]].doc_path, self.chunks[item[0]].chunk_id))
        return scores[:top_k]
