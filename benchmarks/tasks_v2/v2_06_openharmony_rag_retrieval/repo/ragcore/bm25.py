"""Pure-Python BM25 lexical index and tokenizer."""

from __future__ import annotations

from collections import Counter
import math
import re
from typing import Sequence

from ragcore.models import Chunk

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
IDENT_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_]{2,}\b")


def tokenize(text: str) -> list[str]:
    """Split text into lowercase alphanumeric/underscore tokens."""
    return [tok.lower() for tok in TOKEN_RE.findall(text)]


class BM25Index:
    """Okapi BM25 lexical retrieval index over document chunks."""

    def __init__(self, chunks: Sequence[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = list(chunks)
        self.k1 = k1
        self.b = b
        self._doc_freqs: list[Counter[str]] = []
        self._doc_lens: list[int] = []
        self._idf: dict[str, float] = {}
        self._avg_len = 0.0
        self._build()

    def _build(self) -> None:
        n_docs = len(self.chunks)
        if n_docs == 0:
            return
        df_counts: Counter[str] = Counter()
        for ch in self.chunks:
            toks = tokenize(f"{ch.title} {ch.heading_path} {ch.content}")
            tf = Counter(toks)
            self._doc_freqs.append(tf)
            self._doc_lens.append(len(toks))
            for term in tf:
                df_counts[term] += 1
        self._avg_len = sum(self._doc_lens) / n_docs if n_docs else 1.0
        for term, df in df_counts.items():
            self._idf[term] = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)

    def search(self, query: str, top_k: int = 20) -> list[tuple[int, float]]:
        """Return up to top_k (chunk_idx, score) pairs with strictly positive BM25 score."""
        q_tokens = tokenize(query)
        if not q_tokens or not self.chunks:
            return []
        scores: list[tuple[int, float]] = []
        avg = self._avg_len or 1.0
        for idx, tf in enumerate(self._doc_freqs):
            doc_len = self._doc_lens[idx]
            denom_base = self.k1 * (1.0 - self.b + self.b * (doc_len / avg))
            total = 0.0
            for term in q_tokens:
                freq = tf.get(term, 0)
                if freq <= 0:
                    continue
                idf = self._idf.get(term, 0.0)
                total += idf * (freq * (self.k1 + 1.0)) / (freq + denom_base)
            if total > 0.0:
                scores.append((idx, total))
        scores.sort(key=lambda item: (-item[1], self.chunks[item[0]].doc_path, self.chunks[item[0]].chunk_id))
        return scores[:top_k]
