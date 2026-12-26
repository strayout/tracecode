"""SQLite execution layer for compiled miniorm queries."""

from __future__ import annotations

import sqlite3
from typing import Any

from miniorm.compiler import CompiledQuery
from miniorm.query import QueryBuilder


class DatabaseExecutor:
    """Executes QueryBuilder or CompiledQuery objects against a sqlite3 connection."""

    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self._conn = conn if conn is not None else sqlite3.connect(":memory:")
        self._conn.row_factory = sqlite3.Row
        self._executed: list[CompiledQuery] = []

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    @property
    def history(self) -> list[CompiledQuery]:
        return list(self._executed)

    def fetch_all(self, query: QueryBuilder | CompiledQuery) -> list[dict[str, Any]]:
        compiled = query.compile() if isinstance(query, QueryBuilder) else query
        self._executed.append(compiled)
        cur = self._conn.execute(compiled.sql, compiled.params)
        return [dict(row) for row in cur.fetchall()]

    def fetch_one(self, query: QueryBuilder | CompiledQuery) -> dict[str, Any] | None:
        rows = self.fetch_all(query)
        return rows[0] if rows else None

    def fetch_scalar(self, query: QueryBuilder | CompiledQuery) -> Any:
        compiled = query.compile() if isinstance(query, QueryBuilder) else query
        self._executed.append(compiled)
        cur = self._conn.execute(compiled.sql, compiled.params)
        row = cur.fetchone()
        if row is None:
            return None
        return row[0]

    def close(self) -> None:
        self._conn.close()
