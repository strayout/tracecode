"""RFC 7515 base64url and compact JSON segment helpers."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any


class JWTFormatError(ValueError):
    """Raised when a JWT compact serialization or segment is structurally malformed."""


def b64url_encode(data: bytes) -> str:
    """Encode raw bytes using URL-safe base64."""
    return base64.urlsafe_b64encode(data).decode("ascii")


def b64url_decode(segment: str) -> bytes:
    """Decode a URL-safe base64 segment into raw bytes."""
    if not isinstance(segment, str):
        raise JWTFormatError("JWT segment must be a string")
    try:
        return base64.urlsafe_b64decode(segment.encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise JWTFormatError(f"Invalid base64url segment: {exc}") from exc


def encode_json_segment(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return b64url_encode(raw)


def decode_json_segment(segment: str) -> dict[str, Any]:
    raw = b64url_decode(segment)
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise JWTFormatError(f"Invalid JSON segment: {exc}") from exc
    if not isinstance(obj, dict):
        raise JWTFormatError("JWT header and payload segments must decode to JSON objects")
    return obj


def split_compact_token(token: str) -> tuple[str, str, str]:
    if not isinstance(token, str):
        raise JWTFormatError("JWT token must be a string")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise JWTFormatError(f"Expected 3 dot-separated JWT segments, got {len(parts)}")
    return parts[0], parts[1], parts[2]
