"""Data models for chunks, ranked hits, and search responses."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Chunk:
    """Single document chunk indexed by BM25 and DenseVectorIndex."""

    chunk_id: int
    doc_path: str
    title: str
    heading_path: str
    content: str


@dataclass(slots=True)
class RankedHit:
    """Single retrieved chunk with per-channel ranks and fusion score."""

    chunk_idx: int
    chunk_id: int
    doc_path: str
    title: str
    heading_path: str
    content: str
    score: float
    bm25_score: float
    vector_score: float
    bm25_rank: int | None
    vector_rank: int | None
    final_rank: int


@dataclass(slots=True)
class SearchResponse:
    """Full hybrid retrieval trace."""

    query: str
    rejected: bool
    reject_reason: str
    bm25_hits: list[RankedHit] = field(default_factory=list)
    vector_hits: list[RankedHit] = field(default_factory=list)
    hybrid_hits: list[RankedHit] = field(default_factory=list)
    cache_hit: bool = False
