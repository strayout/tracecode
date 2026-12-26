"""HMAC-SHA256 signing and signature verification primitives."""

from __future__ import annotations

import hashlib
import hmac

from jwtkit.encoding import b64url_decode, b64url_encode


def _to_bytes(secret: str | bytes) -> bytes:
    if isinstance(secret, bytes):
        return secret
    return secret.encode("utf-8")


def sign_hs256(signing_input: bytes, secret: str | bytes) -> bytes:
    """Compute raw HMAC-SHA256 MAC bytes for `signing_input`."""
    key = _to_bytes(secret)
    return hmac.new(key, signing_input, hashlib.sha256).digest()


def sign_hs256_b64(signing_input: bytes, secret: str | bytes) -> str:
    """Compute base64url-encoded HS256 signature segment."""
    return b64url_encode(sign_hs256(signing_input, secret))


def verify_hs256(signing_input: bytes, signature_segment: str, secret: str | bytes) -> bool:
    """Verify a base64url-encoded HS256 signature against `signing_input`."""
    if not signature_segment:
        return False
    expected = sign_hs256(signing_input, secret)
    actual = b64url_decode(signature_segment)
    return actual == expected
