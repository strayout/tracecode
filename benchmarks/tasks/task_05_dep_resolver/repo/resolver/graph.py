"""Package registry and dependency graph helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional

from resolver.constraints import ConstraintSet
from resolver.errors import CycleError, PackageNotFoundError
from resolver.version import Version


@dataclass(frozen=True)
class PackageSpec:
    """Metadata for a single published package version."""

    name: str
    version: Version
    dependencies: Dict[str, ConstraintSet] = field(default_factory=dict)


class Registry:
    """In-memory index of available packages and their versions."""

    def __init__(self) -> None:
        self._packages: Dict[str, Dict[Version, PackageSpec]] = {}

    def publish(
        self,
        name: str,
        version: str | Version,
        dependencies: Optional[Mapping[str, str | ConstraintSet]] = None,
    ) -> PackageSpec:
        ver = version if isinstance(version, Version) else Version.parse(version)
        deps: Dict[str, ConstraintSet] = {}
        if dependencies:
            for dep_name, spec in dependencies.items():
                deps[dep_name] = spec if isinstance(spec, ConstraintSet) else ConstraintSet.parse(spec)
        pkg_spec = PackageSpec(name=name, version=ver, dependencies=deps)
        self._packages.setdefault(name, {})[ver] = pkg_spec
        return pkg_spec

    def get_versions(self, name: str) -> List[Version]:
        if name not in self._packages:
            raise PackageNotFoundError(f"Package not found: {name!r}")
        return sorted(self._packages[name].keys(), reverse=True)

    def get_spec(self, name: str, version: Version) -> PackageSpec:
        if name not in self._packages:
            raise PackageNotFoundError(f"Package not found: {name!r}")
        spec = self._packages[name].get(version)
        if spec is None:
            raise PackageNotFoundError(f"Version {version} not found for package {name!r}")
        return spec


def build_graph(solution: Mapping[str, Version], registry: Registry) -> Dict[str, List[str]]:
    """Build adjacency list (package -> dependencies) for a resolved solution."""
    graph: Dict[str, List[str]] = {}
    for name, version in solution.items():
        spec = registry.get_spec(name, version)
        graph[name] = [dep for dep in spec.dependencies if dep in solution]
    return graph


def topo_sort(graph: Mapping[str, List[str]]) -> List[str]:
    """Return dependencies-first topological ordering of an acyclic graph."""
    state: Dict[str, int] = {}
    order: List[str] = []

    def dfs(node: str) -> None:
        mark = state.get(node, 0)
        if mark == 1:
            raise CycleError(f"Dependency cycle involving {node!r}")
        if mark == 2:
            return
        state[node] = 1
        for dep in graph.get(node, ()):
            dfs(dep)
        state[node] = 2
        order.append(node)

    for node in graph:
        if state.get(node, 0) == 0:
            dfs(node)
    return order
