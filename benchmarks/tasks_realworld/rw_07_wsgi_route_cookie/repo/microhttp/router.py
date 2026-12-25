"""HTTP router supporting static, parameter, and wildcard routes."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Iterable, Optional

from .errors import BadRouteError, MethodNotAllowedError, NotFoundError
from .urlpath import split_path

_PARAM_RE = re.compile(r"^<(?:(?P<conv>[A-Za-z_][A-Za-z0-9_]*):)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)>$")


@dataclass(frozen=True)
class Segment:
    """Compiled pattern segment."""

    kind: str  # "static", "typed", "param", "wildcard"
    value: str
    converter: Optional[str] = None


@dataclass(frozen=True)
class Route:
    """Registered HTTP route definition."""

    pattern: str
    methods: frozenset[str]
    handler: Callable[..., Any]
    segments: tuple[Segment, ...]
    order: int


@dataclass(frozen=True)
class RouteMatch:
    """Successful route match result."""

    route: Route
    params: dict[str, Any]


def _compile_pattern(pattern: str) -> tuple[Segment, ...]:
    if not pattern.startswith("/"):
        raise BadRouteError(f"Route pattern must start with '/': {pattern!r}")
    raw_parts = [p for p in pattern.strip("/").split("/") if p]
    segments: list[Segment] = []
    for idx, part in enumerate(raw_parts):
        if part.startswith("<") and part.endswith(">"):
            match = _PARAM_RE.match(part)
            if not match:
                raise BadRouteError(f"Invalid parameter segment: {part!r}")
            conv = match.group("conv")
            name = match.group("name")
            if conv == "path":
                if idx != len(raw_parts) - 1:
                    raise BadRouteError(
                        f"Wildcard <path:{name}> must be the final segment in {pattern!r}"
                    )
                segments.append(Segment("wildcard", name, "path"))
            elif conv == "int":
                segments.append(Segment("typed", name, "int"))
            elif conv is None:
                segments.append(Segment("param", name, None))
            else:
                raise BadRouteError(f"Unknown converter {conv!r} in {pattern!r}")
        else:
            segments.append(Segment("static", part))
    return tuple(segments)


def _match_segments(
    segments: tuple[Segment, ...],
    path_parts: list[str],
) -> Optional[dict[str, Any]]:
    params: dict[str, Any] = {}
    p_idx = 0
    for s_idx, seg in enumerate(segments):
        if seg.kind == "wildcard":
            if p_idx >= len(path_parts):
                return None
            params[seg.value] = "/".join(path_parts[p_idx:])
            return params
        if p_idx >= len(path_parts):
            return None
        candidate = path_parts[p_idx]
        if seg.kind == "static":
            if candidate != seg.value:
                return None
        elif seg.kind == "typed" and seg.converter == "int":
            if not candidate.isdigit():
                return None
            params[seg.value] = int(candidate)
        elif seg.kind == "param":
            params[seg.value] = candidate
        p_idx += 1
    if p_idx != len(path_parts):
        return None
    return params


class Router:
    """Matches request paths and HTTP methods against registered routes."""

    def __init__(self) -> None:
        self._routes: list[Route] = []

    def add_route(
        self,
        pattern: str,
        handler: Callable[..., Any],
        methods: Iterable[str] = ("GET",),
    ) -> Route:
        segments = _compile_pattern(pattern)
        method_set = frozenset(m.upper() for m in methods)
        if not method_set:
            raise BadRouteError("Route must allow at least one HTTP method")
        route = Route(
            pattern=pattern,
            methods=method_set,
            handler=handler,
            segments=segments,
            order=len(self._routes),
        )
        self._routes.append(route)
        return route

    def match(self, raw_path: str, method: str = "GET") -> RouteMatch:
        parts = split_path(raw_path)
        req_method = method.upper()
        path_matched_methods: set[str] = set()

        for route in self._routes:
            params = _match_segments(route.segments, parts)
            if params is None:
                continue
            path_matched_methods.update(route.methods)
            if req_method in route.methods:
                return RouteMatch(route=route, params=params)

        if path_matched_methods:
            raise MethodNotAllowedError(path_matched_methods)
        raise NotFoundError(f"No route matched {raw_path!r}")
