"""Dependency version solver."""

from __future__ import annotations

from collections import deque
from typing import Dict, Mapping, Set

from resolver.constraints import ConstraintSet
from resolver.errors import ConflictError, CycleError
from resolver.graph import Registry
from resolver.version import Version


def _parse_roots(roots: Mapping[str, str | ConstraintSet]) -> Dict[str, ConstraintSet]:
    parsed: Dict[str, ConstraintSet] = {}
    for name, spec in roots.items():
        parsed[name] = spec if isinstance(spec, ConstraintSet) else ConstraintSet.parse(spec)
    return parsed


def _check_cycles(chosen: Mapping[str, Version], registry: Registry) -> None:
    """Validate that the selected dependency graph contains no cycles."""
    visited: Set[str] = set()

    def dfs(pkg: str) -> None:
        if pkg in visited:
            raise CycleError(f"Cycle detected involving package {pkg!r}")
        visited.add(pkg)
        spec = registry.get_spec(pkg, chosen[pkg])
        for dep in spec.dependencies:
            if dep in chosen:
                dfs(dep)

    for root in chosen:
        if root not in visited:
            dfs(root)


def resolve(roots: Mapping[str, str | ConstraintSet], registry: Registry) -> Dict[str, Version]:
    """Resolve root package constraints to a consistent version mapping.

    Raises PackageNotFoundError, CycleError, or ConflictError when resolution
    cannot succeed.
    """
    if not roots:
        return {}

    constraints = _parse_roots(roots)
    chosen: Dict[str, Version] = {}
    queue: deque[str] = deque(constraints.keys())

    while queue:
        pkg = queue.popleft()
        cset = constraints[pkg]
        if pkg in chosen:
            if not cset.matches(chosen[pkg]):
                raise ConflictError(
                    f"Version conflict for {pkg!r}: selected {chosen[pkg]} does not satisfy {cset}"
                )
            continue

        candidates = cset.filter_versions(registry.get_versions(pkg))
        if not candidates:
            raise ConflictError(f"No version of {pkg!r} satisfies {cset}")

        selected = candidates[0]
        chosen[pkg] = selected

        spec = registry.get_spec(pkg, selected)
        for dep_name, dep_cset in spec.dependencies.items():
            merged = constraints[dep_name].intersect(dep_cset) if dep_name in constraints else dep_cset
            constraints[dep_name] = merged
            if dep_name in chosen and not merged.matches(chosen[dep_name]):
                raise ConflictError(
                    f"Version conflict for {dep_name!r}: selected {chosen[dep_name]} "
                    f"does not satisfy {merged} (required by {pkg}=={selected})"
                )
            if dep_name not in chosen:
                queue.append(dep_name)

    _check_cycles(chosen, registry)
    return chosen
