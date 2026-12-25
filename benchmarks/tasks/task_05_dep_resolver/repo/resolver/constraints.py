"""Version constraint parsing and matching."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Tuple

from resolver.errors import InvalidConstraintError
from resolver.version import Version

_CLAUSE_RE = re.compile(r"^(?P<op>==|!=|<=|>=|<|>)\s*(?P<ver>.+)$")


@dataclass(frozen=True)
class Constraint:
    """A single comparison predicate against a target Version."""

    operator: str
    version: Version

    @classmethod
    def parse(cls, raw: str) -> "Constraint":
        text = raw.strip()
        match = _CLAUSE_RE.match(text)
        if not match:
            raise InvalidConstraintError(f"Invalid version constraint: {raw!r}")
        op = match.group("op")
        ver = Version.parse(match.group("ver"))
        return cls(operator=op, version=ver)

    def matches(self, candidate: Version) -> bool:
        if self.operator == "==":
            return candidate == self.version
        if self.operator == "!=":
            return candidate != self.version
        if self.operator == "<":
            return candidate < self.version
        if self.operator == "<=":
            return candidate <= self.version
        if self.operator == ">":
            return candidate > self.version
        if self.operator == ">=":
            return candidate >= self.version
        raise InvalidConstraintError(f"Unsupported operator: {self.operator!r}")

    def __str__(self) -> str:
        return f"{self.operator}{self.version}"


@dataclass(frozen=True)
class ConstraintSet:
    """A conjunction (AND) of zero or more version constraints."""

    clauses: Tuple[Constraint, ...] = ()

    @classmethod
    def parse(cls, raw: str) -> "ConstraintSet":
        text = raw.strip()
        if not text or text == "*":
            return cls(())
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if not parts:
            return cls(())
        clauses = tuple(Constraint.parse(p) for p in parts)
        return cls(clauses)

    def intersect(self, other: "ConstraintSet") -> "ConstraintSet":
        seen: set[Constraint] = set(self.clauses)
        merged = list(self.clauses)
        for clause in other.clauses:
            if clause not in seen:
                seen.add(clause)
                merged.append(clause)
        return ConstraintSet(tuple(merged))

    def matches(self, candidate: Version) -> bool:
        return all(clause.matches(candidate) for clause in self.clauses)

    def filter_versions(self, versions: Iterable[Version]) -> list[Version]:
        return [v for v in versions if self.matches(v)]

    def __str__(self) -> str:
        return ",".join(str(c) for c in self.clauses) if self.clauses else "*"
