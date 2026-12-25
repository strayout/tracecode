"""LRU query result cache for HybridRetriever."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any


class ResultCache:
    """Bounded LRU cache keyed by query parameters including channel weights."""

    def __init__(self, max_size: int = 64) -> None:
        if max_size < 0:
            raise ValueError("max_size must be non-negative")
        self.max_size = max_size
        self._store: OrderedDict[tuple[Any, ...], Any] = OrderedDict()

    @staticmethod
    def make_key(
        query: str,
        top_k: int,
        use_rerank: bool,
        bm25_weight: float,
        vector_weight: float,
    ) -> tuple[Any, ...]:
        return (query.strip(), int(top_k), bool(use_rerank), round(float(bm25_weight), 6), round(float(vector_weight), 6))

    def get(self, key: tuple[Any, ...]) -> Any | None:
        if key not in self._store:
            return None
        self._store.move_to_end(key)
        return self._store[key]

    def put(self, key: tuple[Any, ...], value: Any) -> None:
        if self.max_size == 0:
            return
        if key in self._store:
            self._store[key] = value
            self._store.move_to_end(key)
            return
        if len(self._store) >= self.max_size:
            self._store.popitem(last=False)
        self._store[key] = value

    def clear(self) -> None:
        self._store.clear()

    def __len__(self) -> int:
        return len(self._store)
