"""Lightweight cookie and Set-Cookie parsing helpers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CookiePair:
    """Parsed Set-Cookie header name, value, and attributes."""

    name: str
    value: str
    attributes: dict[str, str | bool] = field(default_factory=dict)


def parse_cookie_header(header_value: str) -> dict[str, str]:
    """Parse a request Cookie header into a key/value mapping."""
    cookies: dict[str, str] = {}
    for segment in header_value.split(";"):
        part = segment.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        cookies[name.strip()] = value.strip()
    return cookies


def parse_set_cookie(header_value: str) -> CookiePair:
    """Parse a single response Set-Cookie header line."""
    parts = [segment.strip() for segment in header_value.split(";") if segment.strip()]
    if not parts or "=" not in parts[0]:
        raise ValueError(f"Invalid Set-Cookie header: {header_value!r}")
    name, value = parts[0].split("=", 1)
    attrs: dict[str, str | bool] = {}
    for attr in parts[1:]:
        if "=" in attr:
            k, v = attr.split("=", 1)
            attrs[k.strip().lower()] = v.strip()
        else:
            attrs[attr.strip().lower()] = True
    return CookiePair(name=name.strip(), value=value.strip(), attributes=attrs)
