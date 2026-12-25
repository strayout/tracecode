"""Hidden regression and edge-case tests for ragcore."""

import pytest

from ragcore import (
    BM25Index,
    Chunk,
    DenseVectorIndex,
    HybridRetriever,
    ResultCache,
    reciprocal_rank_fusion,
    rerank_candidates,
)


def _make_tie_chunks() -> list[Chunk]:
    return [
        Chunk(0, "docs/z.md", "Z", "h", "c"),
        Chunk(5, "docs/a.md", "A5", "h", "c"),
        Chunk(1, "docs/a.md", "A1", "h", "c"),
        Chunk(2, "docs/m.md", "M2", "h", "c"),
    ]


def test_rrf_tie_break_independent_of_score_order():
    chunks = _make_tie_chunks()
    # (0, 3) tie strictly at 1/61 + 1/64; (1, 2) tie strictly at 1/62 + 1/63.
    # Because 1/61 + 1/64 > 1/62 + 1/63, the outer pair ranks ahead of the inner pair.
    bm25 = [(0, 9.0), (1, 8.0), (2, 7.0), (3, 6.0)]
    vec = [(3, 0.9), (2, 0.8), (1, 0.7), (0, 0.6)]
    fused = reciprocal_rank_fusion(bm25, vec, k=60, top_k=4, chunks=chunks)
    keys = [(chunks[i].doc_path, chunks[i].chunk_id) for i, _, _ in fused]
    assert keys == [
        ("docs/m.md", 2),
        ("docs/z.md", 0),
        ("docs/a.md", 1),
        ("docs/a.md", 5),
    ]
    # Also verify exact tie within the same doc_path by chunk_id using symmetric top-2 ranks.
    bm25_same = [(1, 9.0), (2, 8.0)]
    vec_same = [(2, 0.9), (1, 0.8)]
    fused_same = reciprocal_rank_fusion(bm25_same, vec_same, k=60, top_k=2, chunks=chunks)
    assert [(chunks[i].doc_path, chunks[i].chunk_id) for i, _, _ in fused_same] == [
        ("docs/a.md", 1),
        ("docs/a.md", 5),
    ]


def test_rrf_exact_weighted_scores_and_zero_weight_channel():
    chunks = _make_tie_chunks()
    bm25 = [(0, 5.0), (1, 4.0)]
    vec = [(2, 0.9), (1, 0.8)]

    fused = reciprocal_rank_fusion(
        bm25, vec, k=60, top_k=4, bm25_weight=2.0, vector_weight=0.5, chunks=chunks
    )
    by_id = {idx: score for idx, score, _ in fused}
    assert by_id[0] == pytest.approx(2.0 / 61)
    assert by_id[1] == pytest.approx(2.0 / 62 + 0.5 / 62)
    assert by_id[2] == pytest.approx(0.5 / 61)
    assert [i for i, _, _ in fused] == [1, 0, 2]

    # Zero vector weight must exclude vector-only chunk 2.
    bm25_only = reciprocal_rank_fusion(
        bm25, vec, k=60, top_k=4, bm25_weight=1.0, vector_weight=0.0, chunks=chunks
    )
    assert [i for i, _, _ in bm25_only] == [0, 1]


def test_hybrid_retriever_forwards_weights_and_handles_cache():
    chunks = [
        Chunk(1, "docs/hi3861/i2c.md", "Hi3861 I2C", "Hi3861 / I2C", "IoTI2cInit configures Hi3861 I2C bus rate"),
        Chunk(2, "docs/hi3516/spi.md", "Hi3516 SPI", "Hi3516 / SPI", "SpiOpen configures Hi3516 serial peripheral bus"),
        Chunk(3, "docs/hi38610/i2c.md", "Hi38610 I2C", "Hi38610 / I2C", "Hi38610 legacy i2cdev compatibility note"),
        Chunk(4, "docs/common/spinlock.md", "Spinlock", "Kernel / Spinlock", "spinlock protects critical section"),
    ]
    bm25 = BM25Index(chunks)
    vec = DenseVectorIndex(chunks)
    cache = ResultCache(max_size=16)

    bm25_rank = [(0, 10.0), (1, 8.0)]
    vec_rank = [(1, 0.9), (0, 0.1)]
    r_b = HybridRetriever(chunks, bm25, vec, bm25_weight=3.0, vector_weight=0.2, cache=cache)
    r_v = HybridRetriever(chunks, bm25, vec, bm25_weight=0.2, vector_weight=3.0, cache=cache)
    assert r_b.fuse_with_diversity(bm25_rank, vec_rank, top_k=2)[0][0] == 0
    assert r_v.fuse_with_diversity(bm25_rank, vec_rank, top_k=2)[0][0] == 1

    resp1 = r_b.search("Hi3861 I2C IoTI2cInit", top_k=2, use_rerank=True)
    resp2 = r_b.search("Hi3861 I2C IoTI2cInit", top_k=2, use_rerank=True)
    assert resp1.cache_hit is False
    assert resp2.cache_hit is True
    assert resp1.hybrid_hits[0].doc_path == "docs/hi3861/i2c.md"

    resp_v = r_v.search("Hi3861 I2C IoTI2cInit", top_k=2, use_rerank=True)
    assert resp_v.cache_hit is False


def test_reranker_boundary_checks_for_boards_and_protocols():
    chunks = [
        Chunk(10, "docs/hi38610/guide.md", "Hi38610", "guide", "Hi38610 setup"),
        Chunk(11, "docs/myhi3861/guide.md", "myhi3861", "guide", "myhi3861 setup"),
        Chunk(12, "docs/board_hi3861_sdk/guide.md", "SDK", "guide", "configure board_hi3861_sdk setup"),
        Chunk(13, "docs/hi3516/guide.md", "Hi3516", "guide", "Hi3516 setup"),
    ]
    fused = [(i, 0.02, {}) for i in range(4)]
    ranked = rerank_candidates("Hi3861 setup", chunks, fused, top_k=4)
    # Chunk 12 matches token boundary via '_' delimiter and gets the board bonus.
    assert ranked[0][0] == 2
    # Chunk 13 (Hi3516 mismatch) gets penalty and ranks below neutral non-matching docs (0, 1).
    assert ranked[-1][0] == 3
    # Chunks 0 and 1 must NOT receive the Hi3861 bonus; their scores should tie and order deterministically.
    neutral = [(i, s) for i, s, _ in ranked[1:3]]
    assert neutral[0][1] == pytest.approx(neutral[1][1])
    assert [chunks[i].doc_path for i, _ in neutral] == [
        "docs/hi38610/guide.md",
        "docs/myhi3861/guide.md",
    ]

    from ragcore.reranker import BOARD_TAGS, PROTOCOL_TAGS, _extract_special_tags

    assert _extract_special_tags("docs/hi38610/guide.md", BOARD_TAGS) == set()
    assert _extract_special_tags("docs/myhi3861/guide.md", BOARD_TAGS) == set()
    assert "hi3861" in _extract_special_tags("docs/board_hi3861_sdk/guide.md", BOARD_TAGS)
    assert _extract_special_tags("docs/kernel/spinlock.md", PROTOCOL_TAGS) == set()
    assert _extract_special_tags("docs/drivers/i2cdev.md", PROTOCOL_TAGS) == set()
    assert "spi" in _extract_special_tags("docs/drivers/spi_bus.md", PROTOCOL_TAGS)

    proto_chunks = [
        Chunk(1, "docs/kernel/spinlock.md", "Lock", "Lock", "spinlock init"),
        Chunk(2, "docs/drivers/i2cdev.md", "Dev", "Dev", "i2cdev init"),
        Chunk(3, "docs/drivers/spi_bus.md", "SPI", "SPI", "spi init"),
    ]
    p_ranked = rerank_candidates("spi init", proto_chunks, [(0, 0.02, {}), (1, 0.02, {}), (2, 0.02, {})], top_k=3)
    assert p_ranked[0][0] == 2
    assert p_ranked[0][1] > p_ranked[1][1]


def test_out_of_domain_query_rejected():
    chunks = [Chunk(1, "docs/hi3861/i2c.md", "Hi3861 I2C", "I2C", "IoTI2cInit bus clock")]
    retriever = HybridRetriever(chunks, BM25Index(chunks), DenseVectorIndex(chunks))
    resp = retriever.search("quantum banana cheesecake", top_k=3)
    assert resp.rejected is True
    assert resp.hybrid_hits == []
