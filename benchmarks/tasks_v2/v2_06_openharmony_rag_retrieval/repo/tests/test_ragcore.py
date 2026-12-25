"""Visible tests for ragcore."""

from ragcore import (
    Chunk,
    reciprocal_rank_fusion,
    rerank_candidates,
)


def _sample_chunks() -> list[Chunk]:
    return [
        Chunk(chunk_id=2, doc_path="docs/b.md", title="B", heading_path="b", content="gpio driver guide"),
        Chunk(chunk_id=1, doc_path="docs/a.md", title="A", heading_path="a", content="gpio driver guide"),
        Chunk(chunk_id=5, doc_path="docs/a.md", title="A5", heading_path="a", content="gpio driver guide"),
        Chunk(chunk_id=0, doc_path="docs/a.md", title="A0", heading_path="a", content="gpio driver guide"),
    ]


def test_rrf_tie_breaking_is_deterministic():
    chunks = _sample_chunks()
    # (0, 1) tie at 1/61 + 1/62; (2, 3) tie at 1/63 + 1/64.
    bm25 = [(0, 5.0), (1, 4.0), (2, 3.0), (3, 2.0)]
    vec = [(1, 0.9), (0, 0.8), (3, 0.7), (2, 0.6)]
    fused = reciprocal_rank_fusion(bm25, vec, k=60, top_k=4, chunks=chunks)
    assert [(chunks[i].doc_path, chunks[i].chunk_id) for i, _, _ in fused] == [
        ("docs/a.md", 1),
        ("docs/b.md", 2),
        ("docs/a.md", 0),
        ("docs/a.md", 5),
    ]


def test_rrf_applies_bm25_and_vector_weights():
    chunks = _sample_chunks()
    bm25 = [(0, 10.0), (1, 2.0)]
    vec = [(1, 0.95), (0, 0.10)]

    fused_bm25 = reciprocal_rank_fusion(bm25, vec, k=60, top_k=2, bm25_weight=3.0, vector_weight=0.5, chunks=chunks)
    assert fused_bm25[0][0] == 0

    fused_vec = reciprocal_rank_fusion(bm25, vec, k=60, top_k=2, bm25_weight=0.5, vector_weight=3.0, chunks=chunks)
    assert fused_vec[0][0] == 1


def test_reranker_board_tag_uses_token_boundaries():
    chunks = [
        Chunk(chunk_id=1, doc_path="docs/hi38610/i2c.md", title="Hi38610", heading_path="Hi38610", content="Hi38610 i2c init"),
        Chunk(chunk_id=2, doc_path="docs/hi3861/i2c.md", title="Hi3861", heading_path="Hi3861", content="Hi3861 i2c init"),
    ]
    fused = [(0, 0.02, {}), (1, 0.02, {})]
    ranked = rerank_candidates("Hi3861 i2c", chunks, fused, top_k=2)
    assert ranked[0][0] == 1
    assert ranked[0][1] > ranked[1][1]
