"""Hybrid RRF fusion retriever with diversity capping and refusal gating."""

from __future__ import annotations

from typing import Sequence

from ragcore.bm25 import BM25Index, tokenize
from ragcore.cache import ResultCache
from ragcore.models import Chunk, RankedHit, SearchResponse
from ragcore.reranker import rerank_candidates
from ragcore.vector import DenseVectorIndex


def reciprocal_rank_fusion(
    bm25_ranked: Sequence[tuple[int, float]],
    vector_ranked: Sequence[tuple[int, float]],
    k: int = 60,
    top_k: int = 5,
    bm25_weight: float = 1.0,
    vector_weight: float = 1.0,
    chunks: Sequence[Chunk] | None = None,
) -> list[tuple[int, float, dict[str, float | int | None]]]:
    """Fuse BM25 and vector ranked lists with weighted Reciprocal Rank Fusion."""
    bm25_pos: dict[int, tuple[int, float]] = {
        idx: (rank + 1, score) for rank, (idx, score) in enumerate(bm25_ranked)
    }
    vec_pos: dict[int, tuple[int, float]] = {
        idx: (rank + 1, score) for rank, (idx, score) in enumerate(vector_ranked)
    }

    candidates = set(bm25_pos.keys()) | set(vec_pos.keys())
    fused: list[tuple[int, float, dict[str, float | int | None]]] = []
    for idx in candidates:
        b_rank, b_score = bm25_pos.get(idx, (None, 0.0))
        v_rank, v_score = vec_pos.get(idx, (None, 0.0))
        score = 0.0
        if b_rank is not None:
            score += 1.0 / (k + b_rank)
        if v_rank is not None:
            score += 1.0 / (k + v_rank)
        fused.append(
            (
                idx,
                score,
                {
                    "bm25_rank": b_rank,
                    "bm25_score": b_score,
                    "vector_rank": v_rank,
                    "vector_score": v_score,
                },
            )
        )

    fused.sort(key=lambda item: item[1], reverse=True)
    return fused[:top_k]


class HybridRetriever:
    """Orchestrates BM25 + dense vector retrieval, weighted RRF fusion, and reranking."""

    def __init__(
        self,
        chunks: Sequence[Chunk],
        bm25: BM25Index,
        vector_index: DenseVectorIndex,
        rrf_k: int = 60,
        candidate_k: int = 30,
        bm25_weight: float = 1.0,
        vector_weight: float = 1.0,
        min_bm25_score: float = 0.5,
        min_vector_score: float = 0.15,
        max_per_doc: int = 2,
        cache: ResultCache | None = None,
    ) -> None:
        self.chunks = list(chunks)
        self.bm25 = bm25
        self.vector_index = vector_index
        self.rrf_k = rrf_k
        self.candidate_k = candidate_k
        self.bm25_weight = bm25_weight
        self.vector_weight = vector_weight
        self.min_bm25_score = min_bm25_score
        self.min_vector_score = min_vector_score
        self.max_per_doc = max_per_doc
        self.cache = cache

    def _to_hit(
        self,
        chunk_idx: int,
        final_rank: int,
        score: float,
        bm25_score: float,
        vector_score: float,
        bm25_rank: int | None,
        vector_rank: int | None,
    ) -> RankedHit:
        ch = self.chunks[chunk_idx]
        return RankedHit(
            chunk_idx=chunk_idx,
            chunk_id=ch.chunk_id,
            doc_path=ch.doc_path,
            title=ch.title,
            heading_path=ch.heading_path,
            content=ch.content,
            score=round(score, 6),
            bm25_score=round(bm25_score, 4),
            vector_score=round(vector_score, 4),
            bm25_rank=bm25_rank,
            vector_rank=vector_rank,
            final_rank=final_rank,
        )

    def should_reject(
        self,
        query: str,
        bm25_raw: list[tuple[int, float]],
        vec_raw: list[tuple[int, float]],
    ) -> tuple[bool, str]:
        """Refuse queries with no valid terms or insufficient lexical/vector evidence."""
        if not tokenize(query):
            return True, "Query contains no valid search tokens."
        top_bm25 = bm25_raw[0][1] if bm25_raw else 0.0
        top_vec = vec_raw[0][1] if vec_raw else 0.0
        if top_bm25 < self.min_bm25_score and top_vec < self.min_vector_score:
            return (
                True,
                f"Insufficient evidence (bm25={top_bm25:.3f} < {self.min_bm25_score}, "
                f"vector={top_vec:.3f} < {self.min_vector_score}).",
            )
        return False, ""

    def fuse_with_diversity(
        self,
        bm25_raw: list[tuple[int, float]],
        vector_raw: list[tuple[int, float]],
        top_k: int = 5,
    ) -> list[tuple[int, float, dict[str, float | int | None]]]:
        """Run RRF fusion while capping results from any single document path."""
        fused_all = reciprocal_rank_fusion(
            bm25_raw,
            vector_raw,
            k=self.rrf_k,
            top_k=max(top_k * 4, len(bm25_raw) + len(vector_raw)),
        )
        if self.max_per_doc <= 0:
            return fused_all[:top_k]

        picked: list[tuple[int, float, dict[str, float | int | None]]] = []
        doc_counts: dict[str, int] = {}
        for item in fused_all:
            doc_path = self.chunks[item[0]].doc_path
            cnt = doc_counts.get(doc_path, 0)
            if cnt >= self.max_per_doc:
                continue
            doc_counts[doc_path] = cnt + 1
            picked.append(item)
            if len(picked) >= top_k:
                break
        return picked

    def search(self, query: str, top_k: int = 5, use_rerank: bool = True) -> SearchResponse:
        """Run BM25, dense vector search, RRF fusion, and optional stage-2 reranking."""
        cache_key = None
        if self.cache is not None:
            cache_key = ResultCache.make_key(query, top_k, use_rerank, self.bm25_weight, self.vector_weight)
            cached = self.cache.get(cache_key)
            if cached is not None:
                return SearchResponse(
                    query=cached.query,
                    rejected=cached.rejected,
                    reject_reason=cached.reject_reason,
                    bm25_hits=list(cached.bm25_hits),
                    vector_hits=list(cached.vector_hits),
                    hybrid_hits=list(cached.hybrid_hits),
                    cache_hit=True,
                )

        bm25_raw = self.bm25.search(query, top_k=self.candidate_k)
        vec_raw = self.vector_index.search(query, top_k=self.candidate_k)

        pool_k = max(15, top_k * 3) if use_rerank else top_k
        fused = self.fuse_with_diversity(bm25_raw, vec_raw, top_k=pool_k)

        if use_rerank and fused:
            final_fused = rerank_candidates(query, self.chunks, fused, top_k=top_k)
        else:
            final_fused = fused[:top_k]

        rejected, reject_reason = self.should_reject(query, bm25_raw, vec_raw)

        bm25_hits = [
            self._to_hit(idx, rank + 1, score, score, 0.0, rank + 1, None)
            for rank, (idx, score) in enumerate(bm25_raw[:top_k])
        ]
        vector_hits = [
            self._to_hit(idx, rank + 1, score, 0.0, score, None, rank + 1)
            for rank, (idx, score) in enumerate(vec_raw[:top_k])
        ]
        hybrid_hits = (
            []
            if rejected
            else [
                self._to_hit(
                    chunk_idx=idx,
                    final_rank=rank + 1,
                    score=rrf_score,
                    bm25_score=float(meta["bm25_score"] or 0.0),
                    vector_score=float(meta["vector_score"] or 0.0),
                    bm25_rank=meta["bm25_rank"],  # type: ignore[arg-type]
                    vector_rank=meta["vector_rank"],  # type: ignore[arg-type]
                )
                for rank, (idx, rrf_score, meta) in enumerate(final_fused)
            ]
        )

        resp = SearchResponse(
            query=query,
            rejected=rejected,
            reject_reason=reject_reason,
            bm25_hits=bm25_hits,
            vector_hits=vector_hits,
            hybrid_hits=hybrid_hits,
            cache_hit=False,
        )
        if self.cache is not None and cache_key is not None:
            self.cache.put(cache_key, resp)
        return resp
