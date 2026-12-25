"""RFC 6265-inspired Cookie model and CookieJar matcher."""

from __future__ import annotations

from dataclasses import dataclass


def path_matches(request_path: str, cookie_path: str) -> bool:
    """Return True if request_path matches cookie_path per RFC 6265 section 5.1.4."""
    if not cookie_path.startswith("/"):
        cookie_path = "/" + cookie_path
    if request_path == cookie_path:
        return True
    if request_path.startswith(cookie_path):
        if cookie_path.endswith("/"):
            return True
        if request_path[len(cookie_path)] == "/":
            return True
    return False


@dataclass(frozen=True)
class Cookie:
    """HTTP cookie entry with scope attributes."""

    name: str
    value: str
    domain: str
    path: str = "/"
    secure: bool = False
    http_only: bool = False
    same_site: str = "Lax"

    def matches(
        self,
        *,
        host: str,
        path: str,
        scheme: str = "https",
        same_site_context: bool = True,
    ) -> bool:
        req_host = host.lower().split(":", 1)[0]
        dom = self.domain.lower().lstrip(".")
        if req_host != dom and not req_host.endswith("." + dom):
            return False
        if not path_matches(path or "/", self.path):
            return False
        if self.secure and scheme.lower() != "https":
            return False
        if not same_site_context and self.same_site.lower() == "strict":
            return False
        return True


class CookieJar:
    """Stores cookies and builds Cookie headers for matching requests."""

    def __init__(self) -> None:
        self._cookies: list[Cookie] = []

    def add(self, cookie: Cookie) -> None:
        self._cookies = [
            c
            for c in self._cookies
            if not (c.name == cookie.name and c.domain == cookie.domain and c.path == cookie.path)
        ]
        self._cookies.append(cookie)

    def get_for_request(
        self,
        *,
        host: str,
        path: str,
        scheme: str = "https",
        same_site_context: bool = True,
    ) -> list[Cookie]:
        return [
            c
            for c in self._cookies
            if c.matches(
                host=host,
                path=path,
                scheme=scheme,
                same_site_context=same_site_context,
            )
        ]

    def header_for_request(
        self,
        *,
        host: str,
        path: str,
        scheme: str = "https",
        same_site_context: bool = True,
    ) -> str:
        matched = self.get_for_request(
            host=host,
            path=path,
            scheme=scheme,
            same_site_context=same_site_context,
        )
        return "; ".join(f"{c.name}={c.value}" for c in matched)
