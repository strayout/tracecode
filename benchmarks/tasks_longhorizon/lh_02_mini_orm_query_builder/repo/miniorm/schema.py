"""Table, column, foreign-key, and table-alias schema definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from miniorm.expressions import ColumnRef


@dataclass(frozen=True)
class ForeignKey:
    target_table: str
    target_column: str


@dataclass(frozen=True)
class Column:
    name: str
    sql_type: str = "TEXT"
    primary_key: bool = False
    nullable: bool = True
    default: Any = None
    foreign_key: ForeignKey | None = None


@dataclass(frozen=True)
class Index:
    name: str
    columns: tuple[str, ...]
    unique: bool = False


class _ColumnAccessor:
    """Attribute-based accessor returning typed `ColumnRef` expressions."""

    def __init__(self, table: Table, table_alias: str | None = None) -> None:
        self._table = table
        self._table_alias = table_alias

    def __getattr__(self, name: str) -> ColumnRef:
        if name not in self._table.column_map:
            raise AttributeError(f"Table {self._table.name!r} has no column {name!r}")
        return ColumnRef(
            table_name=self._table.name,
            column_name=name,
            table_alias=self._table_alias,
        )

    def all(self) -> list[ColumnRef]:
        return [
            ColumnRef(
                table_name=self._table.name,
                column_name=col.name,
                table_alias=self._table_alias,
            )
            for col in self._table.columns
        ]


@dataclass(frozen=True)
class TableAlias:
    """Explicitly aliased reference to a Table (used for self-joins or clarity)."""

    table: Table
    alias: str

    @property
    def name(self) -> str:
        return self.table.name

    @property
    def c(self) -> _ColumnAccessor:
        return _ColumnAccessor(self.table, table_alias=self.alias)


@dataclass
class Table:
    """Relational table definition with column metadata and query helpers."""

    name: str
    columns: list[Column]
    indexes: list[Index] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.column_map: dict[str, Column] = {col.name: col for col in self.columns}
        if len(self.column_map) != len(self.columns):
            raise ValueError(f"Duplicate column names in table {self.name!r}")

    @property
    def c(self) -> _ColumnAccessor:
        return _ColumnAccessor(self, table_alias=None)

    def as_(self, alias: str) -> TableAlias:
        if not alias or not alias.replace("_", "").isalnum():
            raise ValueError(f"Invalid SQL alias: {alias!r}")
        return TableAlias(table=self, alias=alias)

    def primary_keys(self) -> list[Column]:
        return [c for c in self.columns if c.primary_key]

    def has_column(self, col_name: str) -> bool:
        return col_name in self.column_map
