"""Stage-2 domain-aware reranker for OpenHarmony RRF candidates."""

from __future__ import annotations

from typing import Sequence

from ragcore.bm25 import IDENT_RE, tokenize
from ragcore.models import Chunk

BOARD_TAGS = ("3861", "3516", "3568", "rk3568", "hi3861", "hi3516", "dayu200", "bes2600", "asr582x")
PROTOCOL_TAGS = ("i2c", "i3c", "spi", "uart", "pwm", "adc", "dac", "gpio", "sdio", "rtc", "watchdog", "hdf")


def _extract_special_tags(text: str, candidates: tuple[str, ...]) -> set[str]:
    low = text.lower()
    found: set[str] = set()
    for tag in candidates:
        if tag in low:
            found.add(tag)
    return found


def _window_proximity_score(query_tokens: list[str], text_low: str, window: int = 48) -> float:
    """Measure how tightly unique query tokens cluster within a character window."""
    uniq = [t for t in dict.fromkeys(query_tokens) if len(t) >= 2]
    if len(uniq) < 2:
        return 0.0
    positions: list[tuple[int, str]] = []
    for tok in uniq:
        start = 0
        hits = 0
        while hits < 4:
            idx = text_low.find(tok, start)
            if idx == -1:
                break
            positions.append((idx, tok))
            start = idx + len(tok)
            hits += 1
    if len(positions) < 2:
        return 0.0
    positions.sort()
    best_cov = 1
    left = 0
    counts: dict[str, int] = {}
    for pos_r, tok_r in positions:
        counts[tok_r] = counts.get(tok_r, 0) + 1
        while pos_r - positions[left][0] > window:
            tok_l = positions[left][1]
            counts[tok_l] -= 1
            if counts[tok_l] == 0:
                del counts[tok_l]
            left += 1
        if len(counts) > best_cov:
            best_cov = len(counts)
    return (best_cov - 1) / max(1, len(uniq) - 1)


def rerank_candidates(
    query: str,
    chunks: Sequence[Chunk],
    fused: Sequence[tuple[int, float, dict[str, float | int | None]]],
    top_k: int = 5,
) -> list[tuple[int, float, dict[str, float | int | None]]]:
    """Rescore RRF candidates with identifier, heading, board/protocol tag, and proximity signals."""
    if not fused:
        return []

    q_tokens = tokenize(query)
    q_token_set = set(q_tokens)
    q_idents = {m.lower() for m in IDENT_RE.findall(query) if len(m) >= 3}
    q_boards = _extract_special_tags(query, BOARD_TAGS)
    q_protos = _extract_special_tags(query, PROTOCOL_TAGS)

    rescored: list[tuple[int, float, dict[str, float | int | None]]] = []
    for rrf_rank_zero, (idx, rrf_score, meta) in enumerate(fused):
        ch = chunks[idx]
        doc_low = ch.doc_path.lower()
        head_low = ch.heading_path.lower()
        body_low = ch.content.lower()
        combined_low = f"{head_low}\n{body_low}"

        score = rrf_score * 30.0

        if q_idents:
            ident_hits = sum(1 for ident in q_idents if ident in combined_low)
            score += 0.28 * (ident_hits / len(q_idents))

        head_tokens = set(tokenize(ch.heading_path.replace("/", " ").replace("-", " ")))
        if q_token_set and head_tokens:
            overlap = len(q_token_set & head_tokens) / len(q_token_set)
            score += 0.25 * overlap

        if q_boards:
            doc_boards = _extract_special_tags(doc_low, BOARD_TAGS)
            if doc_boards & q_boards or any(b in combined_low for b in q_boards):
                score += 0.30
            elif doc_boards:
                score -= 0.35

        if q_protos:
            doc_protos = _extract_special_tags(doc_low, PROTOCOL_TAGS)
            if doc_protos & q_protos:
                score += 0.26
            elif doc_protos:
                score -= 0.30

        score += 0.20 * _window_proximity_score(q_tokens, combined_low, window=48)

        new_meta = dict(meta)
        new_meta["rrf_raw_rank"] = rrf_rank_zero + 1
        new_meta["rerank_score"] = round(score, 5)
        rescored.append((idx, score, new_meta))

    rescored.sort(key=lambda item: item[1], reverse=True)
    return rescored[:top_k]
