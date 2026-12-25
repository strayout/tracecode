"""RFC 3986 URL parsing, normalization, and resolution helpers."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
from typing import Optional

from .errors import InvalidURLError

DEFAULT_PORTS = {
    "http": 80,
    "https": 443,
    "ws": 80,
    "wss": 443,
    "ftp": 21,
}

_UNRESERVED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
_URL_RE = re.compile(
    r"^(?:(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*):)?"
    r"(?://(?P<authority>[^/?#]*))?"
    r"(?P<path>[^?#]*)"
    r"(?:\?(?P<query>[^#]*))?"
    r"(?:#(?P<fragment>.*))?$"
)
_PCT_RE = re.compile(r"%([0-9A-Fa-f]{2})")


@dataclass(frozen=True)
class ParsedURL:
    """Structured representation of a URI reference."""

    scheme: str
    userinfo: Optional[str]
    host: str
    port: Optional[int]
    path: str
    query: Optional[str]
    fragment: Optional[str]

    @property
    def is_ipv6(self) -> bool:
        try:
            ipaddress.IPv6Address(self.host.split("%", 1)[0])
            return ":" in self.host
        except ValueError:
            return False

    @property
    def netloc(self) -> str:
        if not self.host:
            return ""
        host_part = self.host
        if self.port is not None:
            host_part = f"{host_part}:{self.port}"
        if self.userinfo is not None:
            return f"{self.userinfo}@{host_part}"
        return host_part

    def to_url(self) -> str:
        parts: list[str] = []
        if self.scheme:
            parts.append(f"{self.scheme}:")
        if self.netloc or self.scheme in DEFAULT_PORTS:
            parts.append(f"//{self.netloc}")
        parts.append(self.path)
        if self.query is not None:
            parts.append(f"?{self.query}")
        if self.fragment is not None:
            parts.append(f"#{self.fragment}")
        return "".join(parts)


def _normalize_percent_encoding(value: str) -> str:
    """Normalize percent-encoded triplets in a URI component."""

    def _replace(match: re.Match[str]) -> str:
        hex_pair = match.group(1)
        ch = chr(int(hex_pair, 16))
        if ch in _UNRESERVED:
            return ch
        return f"%{hex_pair.lower()}"

    return _PCT_RE.sub(_replace, value)


def _split_authority(authority: str) -> tuple[Optional[str], str, Optional[int]]:
    userinfo: Optional[str] = None
    hostport = authority
    if "@" in authority:
        userinfo, hostport = authority.rsplit("@", 1)

    if hostport.startswith("["):
        close = hostport.find("]")
        if close == -1:
            raise InvalidURLError(f"Unterminated IPv6 literal in {authority!r}")
        host = hostport[1:close]
        rest = hostport[close + 1 :]
        if not host:
            raise InvalidURLError(f"Empty IPv6 literal in {authority!r}")
        if rest:
            if not rest.startswith(":"):
                raise InvalidURLError(f"Invalid characters after IPv6 literal: {rest!r}")
            port_str = rest[1:]
            port = _parse_port(port_str)
        else:
            port = None
        return userinfo, host.lower(), port

    if ":" in hostport:
        host, port_str = hostport.rsplit(":", 1)
        port = _parse_port(port_str)
    else:
        host = hostport
        port = None
    return userinfo, host.lower(), port


def _parse_port(port_str: str) -> Optional[int]:
    if port_str == "":
        return None
    if not port_str.isdigit():
        raise InvalidURLError(f"Invalid port value: {port_str!r}")
    port = int(port_str)
    if not (0 <= port <= 65535):
        raise InvalidURLError(f"Port out of range: {port}")
    return port


def remove_dot_segments(path: str) -> str:
    """Apply RFC 3986 section 5.2.4 dot-segment removal."""
    if not path:
        return ""
    output: list[str] = []
    remaining = path
    while remaining:
        if remaining.startswith("../"):
            remaining = remaining[3:]
        elif remaining.startswith("./"):
            remaining = remaining[2:]
        elif remaining.startswith("/./"):
            remaining = "/" + remaining[3:]
        elif remaining == "/.":
            remaining = "/"
        elif remaining.startswith("/../"):
            remaining = "/" + remaining[4:]
            if output:
                output.pop()
        elif remaining == "/..":
            remaining = "/"
            if output:
                output.pop()
        elif remaining in (".", ".."):
            remaining = ""
        else:
            if remaining.startswith("/"):
                next_slash = remaining.find("/", 1)
            else:
                next_slash = remaining.find("/")
            if next_slash == -1:
                output.append(remaining)
                remaining = ""
            else:
                output.append(remaining[:next_slash])
                remaining = remaining[next_slash:]
    return "".join(output)


def parse_url(raw: str) -> ParsedURL:
    """Parse a raw URL string into a ParsedURL instance."""
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidURLError("URL must be a non-empty string")
    match = _URL_RE.match(raw.strip())
    if not match:
        raise InvalidURLError(f"Malformed URL: {raw!r}")

    scheme = (match.group("scheme") or "").lower()
    authority = match.group("authority")
    path = match.group("path") or ""
    query = match.group("query")
    fragment = match.group("fragment")

    userinfo: Optional[str] = None
    host = ""
    port: Optional[int] = None
    if authority is not None:
        userinfo, host, port = _split_authority(authority)

    return ParsedURL(
        scheme=scheme,
        userinfo=userinfo,
        host=host,
        port=port,
        path=path,
        query=query,
        fragment=fragment,
    )


def normalize_url(raw: str) -> str:
    """Return the RFC 3986 normalized form of a URL string."""
    parsed = parse_url(raw)
    port = parsed.port
    if port is not None and DEFAULT_PORTS.get(parsed.scheme) == port:
        port = None

    path = remove_dot_segments(parsed.path)
    path = _normalize_percent_encoding(path)
    if parsed.scheme in DEFAULT_PORTS and not path:
        path = "/"

    query = _normalize_percent_encoding(parsed.query) if parsed.query is not None else None
    fragment = (
        _normalize_percent_encoding(parsed.fragment)
        if parsed.fragment is not None
        else None
    )
    userinfo = (
        _normalize_percent_encoding(parsed.userinfo)
        if parsed.userinfo is not None
        else None
    )

    normalized = ParsedURL(
        scheme=parsed.scheme,
        userinfo=userinfo,
        host=parsed.host,
        port=port,
        path=path,
        query=query,
        fragment=fragment,
    )
    return normalized.to_url()


def join_url(base: str, reference: str) -> str:
    """Resolve a URI reference against a base URI (RFC 3986 section 5.2)."""
    b = parse_url(base)
    r = parse_url(reference)

    if r.scheme:
        return normalize_url(reference)

    if r.host:
        path = remove_dot_segments(r.path)
        return ParsedURL(
            scheme=b.scheme,
            userinfo=r.userinfo,
            host=r.host,
            port=r.port,
            path=path,
            query=r.query,
            fragment=r.fragment,
        ).to_url()

    if not r.path:
        path = b.path
        query = r.query if r.query is not None else b.query
    else:
        if r.path.startswith("/"):
            path = remove_dot_segments(r.path)
        else:
            if b.host and not b.path:
                merged = "/" + r.path
            else:
                slash = b.path.rfind("/")
                merged = r.path if slash == -1 else b.path[: slash + 1] + r.path
            path = remove_dot_segments(merged)
        query = r.query

    return normalize_url(
        ParsedURL(
            scheme=b.scheme,
            userinfo=b.userinfo,
            host=b.host,
            port=b.port,
            path=path,
            query=query,
            fragment=r.fragment,
        ).to_url()
    )
