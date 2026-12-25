"""Case-insensitive HTTP header container and RFC 7230 parser."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Optional

from .errors import InvalidHeaderError

_TOKEN_CHARS = frozenset(
    "!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
)


def _validate_header_name(name: str) -> str:
    if not name or any(ch not in _TOKEN_CHARS for ch in name):
        raise InvalidHeaderError(f"Invalid header name: {name!r}")
    return name


class HeaderDict:
    """Case-insensitive mapping that stores HTTP header entries."""

    def __init__(self, initial: Optional[Mapping[str, str] | list[tuple[str, str]]] = None):
        self._store: dict[str, tuple[str, list[str]]] = {}
        if initial is None:
            return
        if isinstance(initial, Mapping):
            for key, value in initial.items():
                self.add(key, value)
        else:
            for key, value in initial:
                self.add(key, value)

    def add(self, name: str, value: str) -> None:
        _validate_header_name(name)
        lower = name.lower()
        clean_value = value.strip()
        if lower in self._store:
            orig_name, _ = self._store[lower]
            self._store[lower] = (orig_name, [clean_value])
        else:
            self._store[lower] = (name, [clean_value])

    def set(self, name: str, value: str) -> None:
        _validate_header_name(name)
        self._store[name.lower()] = (name, [value.strip()])

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        entry = self._store.get(name.lower())
        if not entry:
            return default
        _, values = entry
        if len(values) == 1:
            return values[0]
        return ", ".join(values)

    def get_all(self, name: str) -> list[str]:
        entry = self._store.get(name.lower())
        if not entry:
            return []
        return list(entry[1])

    def pop(self, name: str, default: Optional[str] = None) -> Optional[str]:
        entry = self._store.pop(name.lower(), None)
        if not entry:
            return default
        return ", ".join(entry[1])

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name.lower() in self._store

    def __getitem__(self, name: str) -> str:
        val = self.get(name)
        if val is None:
            raise KeyError(name)
        return val

    def __setitem__(self, name: str, value: str) -> None:
        self.set(name, value)

    def __len__(self) -> int:
        return len(self._store)

    def __iter__(self) -> Iterator[str]:
        for orig_name, _ in self._store.values():
            yield orig_name

    def items(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for orig_name, values in self._store.values():
            for value in values:
                out.append((orig_name, value))
        return out

    def copy(self) -> "HeaderDict":
        return HeaderDict(self.items())

    def __repr__(self) -> str:
        return f"HeaderDict({self.items()!r})"


def parse_headers(raw: str | bytes) -> HeaderDict:
    """Parse an HTTP header block into a HeaderDict."""
    text = raw.decode("latin-1") if isinstance(raw, (bytes, bytearray)) else raw
    text = text.replace("\r\n", "\n")
    headers = HeaderDict()

    for line in text.split("\n"):
        if not line:
            continue
        if line[0] in (" ", "\t"):
            raise InvalidHeaderError(f"Unexpected continuation line: {line!r}")
        if ":" not in line:
            raise InvalidHeaderError(f"Missing colon in header line: {line!r}")
        name, value = line.split(":", 1)
        if name != name.strip():
            raise InvalidHeaderError(f"Invalid whitespace in header name: {name!r}")
        headers.add(name, value.strip())

    return headers


def format_headers(headers: HeaderDict | Mapping[str, str]) -> str:
    """Serialize headers into CRLF-delimited HTTP lines."""
    if isinstance(headers, HeaderDict):
        pairs = headers.items()
    else:
        pairs = list(headers.items())
    return "\r\n".join(f"{name}: {value}" for name, value in pairs)
