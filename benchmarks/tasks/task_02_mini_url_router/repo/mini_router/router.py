from __future__ import annotations

from dataclasses import dataclass

from mini_router.query import decode_path_segment, parse_query_string


@dataclass(frozen=True)
class RouteMatch:
    handler: str
    params: dict[str, str]
    query: dict[str, list[str]]


class Router:
    def __init__(self) -> None:
        self._routes: list[tuple[list[str], str]] = []

    def add(self, pattern: str, handler: str) -> None:
        parts = [p for p in pattern.strip("/").split("/") if p]
        self._routes.append((parts, handler))

    def resolve(self, raw_url: str) -> RouteMatch | None:
        if "?" in raw_url:
            path_part, query_part = raw_url.split("?", 1)
        else:
            path_part, query_part = raw_url, ""
        req_parts = [p for p in path_part.strip("/").split("/") if p]

        for route_parts, handler in self._routes:
            if len(route_parts) != len(req_parts):
                continue
            params: dict[str, str] = {}
            matched = True
            for r_seg, u_seg in zip(route_parts, req_parts):
                if r_seg.startswith("{") and r_seg.endswith("}"):
                    name = r_seg[1:-1]
                    params[name] = decode_path_segment(u_seg)
                elif r_seg != u_seg:
                    matched = False
                    break
            if matched:
                return RouteMatch(handler=handler, params=params, query=parse_query_string(query_part))
        return None
