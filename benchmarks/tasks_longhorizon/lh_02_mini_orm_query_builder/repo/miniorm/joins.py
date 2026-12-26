"""Join specifications and table alias planning."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from miniorm.expressions import Expr
from miniorm.schema import Table, TableAlias


class JoinType(str, Enum):
    INNER = "INNER JOIN"
    LEFT = "LEFT JOIN"
    CROSS = "CROSS JOIN"


@dataclass(frozen=True)
class JoinSpec:
    target: Table | TableAlias
    on: Expr | None = None
    join_type: JoinType = JoinType.INNER

    @property
    def table(self) -> Table:
        if isinstance(self.target, TableAlias):
            return self.target.table
        return self.target

    @property
    def explicit_alias(self) -> str | None:
        if isinstance(self.target, TableAlias):
            return self.target.alias
        return None


@dataclass(frozen=True)
class BoundSource:
    table: Table
    sql_alias: str
    explicit_alias: str | None = None


class JoinPlanner:
    """Assigns SQL aliases to FROM and JOIN table targets."""

    def __init__(self) -> None:
        self._sources: list[BoundSource] = []
        self._by_table: dict[str, str] = {}
        self._by_explicit: dict[str, str] = {}
        self._used_aliases: set[str] = set()

    def register(self, target: Table | TableAlias) -> BoundSource:
        if isinstance(target, TableAlias):
            table = target.table
            explicit = target.alias
            sql_alias = explicit
        else:
            table = target
            explicit = None
            sql_alias = table.name[0].lower()

        bound = BoundSource(table=table, sql_alias=sql_alias, explicit_alias=explicit)
        self._sources.append(bound)
        self._used_aliases.add(sql_alias)
        self._by_table[table.name] = sql_alias
        if explicit is not None:
            self._by_explicit[explicit] = sql_alias
        return bound

    def alias_for(self, table_name: str, explicit_alias: str | None = None) -> str:
        if table_name in self._by_table:
            return self._by_table[table_name]
        if explicit_alias is not None and explicit_alias in self._by_explicit:
            return self._by_explicit[explicit_alias]
        raise KeyError(
            f"Unregistered table reference: table={table_name!r}, alias={explicit_alias!r}"
        )

    @property
    def sources(self) -> list[BoundSource]:
        return list(self._sources)

    def has_duplicate_aliases(self) -> bool:
        aliases = [s.sql_alias for s in self._sources]
        return len(aliases) != len(set(aliases))
