"""Pure-Python hybrid BM25 + dense-vector RRF retrieval package."""

from ragcore.bm25 import BM25Index, IDENT_RE, tokenize
from ragcore.cache import ResultCache
from ragcore.hybrid import HybridRetriever, reciprocal_rank_fusion
from ragcore.models import Chunk, RankedHit, SearchResponse
from ragcore.reranker import BOARD_TAGS, PROTOCOL_TAGS, rerank_candidates
from ragcore.vector import DenseVectorIndex

__all__ = [
    "BM25Index",
    "BOARD_TAGS",
    "Chunk",
    "DenseVectorIndex",
    "HybridRetriever",
    "IDENT_RE",
    "PROTOCOL_TAGS",
    "RankedHit",
    "ResultCache",
    "SearchResponse",
    "reciprocal_rank_fusion",
    "rerank_candidates",
    "tokenize",
]
