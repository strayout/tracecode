"""JWT encoder and RFC 7519 signature + registered claims validator."""

from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from jwtkit.crypto import sign_hs256_b64, verify_hs256
from jwtkit.encoding import (
    JWTFormatError,
    decode_json_segment,
    encode_json_segment,
    split_compact_token,
)


class JWTError(ValueError):
    """Base error for JWT verification failures."""


class InvalidAlgorithmError(JWTError):
    """Raised when token header specifies an unsupported or forbidden algorithm."""


class InvalidSignatureError(JWTError):
    """Raised when HMAC signature verification fails."""


class ExpiredSignatureError(JWTError):
    """Raised when `exp` claim is in the past beyond leeway."""


class ImmatureSignatureError(JWTError):
    """Raised when `nbf` claim is in the future beyond leeway."""


class InvalidAudienceError(JWTError):
    """Raised when `aud` claim does not match expected audience(s)."""


class InvalidIssuerError(JWTError):
    """Raised when `iss` claim does not match expected issuer."""


@dataclass(frozen=True)
class ValidationOptions:
    allowed_algorithms: tuple[str, ...] = ("HS256",)
    leeway_sec: float = 0.0
    issuer: str | None = None
    audience: str | tuple[str, ...] | list[str] | set[str] | None = None
    require_exp: bool = False
    verify_exp: bool = True
    verify_nbf: bool = True
    now: float | None = None


@dataclass(frozen=True)
class VerifiedToken:
    header: dict[str, Any]
    claims: dict[str, Any]


def encode_jwt(
    claims: dict[str, Any],
    secret: str | bytes,
    *,
    algorithm: str = "HS256",
    extra_headers: dict[str, Any] | None = None,
) -> str:
    """Create a signed compact JWT string."""
    if algorithm != "HS256":
        raise InvalidAlgorithmError(f"Unsupported signing algorithm: {algorithm!r}")
    header: dict[str, Any] = {"alg": algorithm, "typ": "JWT"}
    if extra_headers:
        header.update(extra_headers)
    h_seg = encode_json_segment(header)
    p_seg = encode_json_segment(claims)
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    sig_seg = sign_hs256_b64(signing_input, secret)
    return f"{h_seg}.{p_seg}.{sig_seg}"


def _as_numeric_claim(claims: dict[str, Any], name: str) -> float:
    raw = claims[name]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise JWTError(f"Claim {name!r} must be a numeric timestamp")
    return float(raw)


def _validate_audience(
    claims: dict[str, Any],
    expected: str | Iterable[str],
) -> None:
    if "aud" not in claims:
        raise InvalidAudienceError("Missing required 'aud' claim")
    token_aud = claims["aud"]
    if token_aud != expected:
        raise InvalidAudienceError(
            f"Audience mismatch: token aud={token_aud!r}, expected={expected!r}"
        )


def decode_and_verify(
    token: str,
    secret: str | bytes,
    *,
    options: ValidationOptions | None = None,
) -> VerifiedToken:
    """Parse, verify signature, and validate registered claims on a compact JWT."""
    opts = options or ValidationOptions()
    if opts.leeway_sec < 0:
        raise ValueError("leeway_sec must be non-negative")

    try:
        h_seg, p_seg, sig_seg = split_compact_token(token)
        header = decode_json_segment(h_seg)
        claims = decode_json_segment(p_seg)
    except JWTFormatError as exc:
        raise JWTError(str(exc)) from exc

    alg = header.get("alg")
    if not isinstance(alg, str):
        raise InvalidAlgorithmError("Missing or non-string 'alg' header")

    if alg.lower() == "none":
        if sig_seg != "":
            raise InvalidSignatureError("Unsecured token cannot carry a signature")
    else:
        if alg not in opts.allowed_algorithms:
            raise InvalidAlgorithmError(f"Algorithm {alg!r} is not allowed")
        signing_input = f"{h_seg}.{p_seg}".encode("ascii")
        try:
            valid = verify_hs256(signing_input, sig_seg, secret)
        except JWTFormatError as exc:
            raise InvalidSignatureError(str(exc)) from exc
        if not valid:
            raise InvalidSignatureError("Signature verification failed")

    now = float(opts.now) if opts.now is not None else time.time()
    leeway = float(opts.leeway_sec)

    if opts.require_exp and "exp" not in claims:
        raise ExpiredSignatureError("Missing required 'exp' claim")

    if opts.verify_exp and "exp" in claims:
        exp = _as_numeric_claim(claims, "exp")
        if now >= exp - leeway:
            raise ExpiredSignatureError(f"Token expired at {exp} (now={now}, leeway={leeway})")

    if opts.verify_nbf and "nbf" in claims:
        nbf = _as_numeric_claim(claims, "nbf")
        if now < nbf + leeway:
            raise ImmatureSignatureError(f"Token not valid before {nbf} (now={now}, leeway={leeway})")

    if opts.issuer is not None:
        if claims.get("iss") != opts.issuer:
            raise InvalidIssuerError(
                f"Issuer mismatch: expected {opts.issuer!r}, got {claims.get('iss')!r}"
            )

    if opts.audience is not None:
        _validate_audience(claims, opts.audience)

    return VerifiedToken(header=header, claims=claims)


def peek_unverified(token: str) -> VerifiedToken:
    """Decode JWT header and payload segments without verifying signature or claims."""
    try:
        h_seg, p_seg, _ = split_compact_token(token)
        header = decode_json_segment(h_seg)
        claims = decode_json_segment(p_seg)
    except JWTFormatError as exc:
        raise JWTError(str(exc)) from exc
    return VerifiedToken(header=header, claims=claims)


class KeyRing:
    """Manages multiple HMAC secrets indexed by `kid` header for seamless key rotation."""

    def __init__(self, keys: dict[str, str | bytes], *, default_kid: str | None = None) -> None:
        if not keys:
            raise ValueError("KeyRing requires at least one key")
        self._keys: dict[str, str | bytes] = dict(keys)
        self._default_kid = default_kid or next(iter(keys))
        if self._default_kid not in self._keys:
            raise ValueError(f"default_kid {self._default_kid!r} not in keys")

    def sign(
        self,
        claims: dict[str, Any],
        *,
        kid: str | None = None,
        extra_headers: dict[str, Any] | None = None,
    ) -> str:
        chosen = kid or self._default_kid
        if chosen not in self._keys:
            raise KeyError(f"Unknown key id: {chosen!r}")
        hdrs = dict(extra_headers or {})
        hdrs["kid"] = chosen
        return encode_jwt(claims, self._keys[chosen], extra_headers=hdrs)

    def verify(
        self,
        token: str,
        *,
        options: ValidationOptions | None = None,
    ) -> VerifiedToken:
        preview = peek_unverified(token)
        kid = preview.header.get("kid")
        if kid is not None:
            if not isinstance(kid, str) or kid not in self._keys:
                raise InvalidSignatureError(f"Unknown key id in header: {kid!r}")
            return decode_and_verify(token, self._keys[kid], options=options)
        return decode_and_verify(token, self._keys[self._default_kid], options=options)
