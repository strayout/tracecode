"""DDL generation and row seeding helpers for sqlite3 databases."""

from __future__ import annotations

import sqlite3
from typing import Any, Sequence

from miniorm.schema import Table


class SchemaBuilder:
    """Creates SQLite tables, indexes, and bulk-inserts fixture rows."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @staticmethod
    def create_table_sql(table: Table) -> str:
        col_defs: list[str] = []
        for col in table.columns:
            parts = [f'"{col.name}"', col.sql_type]
            if col.primary_key:
                parts.append("PRIMARY KEY")
            if not col.nullable:
                parts.append("NOT NULL")
            if col.default is not None:
                if isinstance(col.default, str):
                    escaped = col.default.replace("'", "''")
                    parts.append(f"DEFAULT '{escaped}'")
                else:
                    parts.append(f"DEFAULT {col.default}")
            if col.foreign_key is not None:
                parts.append(
                    f'REFERENCES "{col.foreign_key.target_table}"("{col.foreign_key.target_column}")'
                )
            col_defs.append(" ".join(parts))
        return f'CREATE TABLE IF NOT EXISTS "{table.name}" ({", ".join(col_defs)})'

    def create_all(self, tables: Sequence[Table]) -> None:
        for table in tables:
            self._conn.execute(self.create_table_sql(table))
            for idx in table.indexes:
                uniq = "UNIQUE " if idx.unique else ""
                cols = ", ".join(f'"{c}"' for c in idx.columns)
                self._conn.execute(
                    f'CREATE {uniq}INDEX IF NOT EXISTS "{idx.name}" ON "{table.name}" ({cols})'
                )
        self._conn.commit()

    def insert_rows(self, table: Table, rows: Sequence[dict[str, Any]]) -> int:
        if not rows:
            return 0
        col_names = list(rows[0].keys())
        for col in col_names:
            if not table.has_column(col):
                raise ValueError(f"Unknown column {col!r} for table {table.name!r}")
        cols_sql = ", ".join(f'"{c}"' for c in col_names)
        placeholders = ", ".join("?" for _ in col_names)
        sql = f'INSERT INTO "{table.name}" ({cols_sql}) VALUES ({placeholders})'
        values = [tuple(r[c] for c in col_names) for r in rows]
        self._conn.executemany(sql, values)
        self._conn.commit()
        return len(values)
