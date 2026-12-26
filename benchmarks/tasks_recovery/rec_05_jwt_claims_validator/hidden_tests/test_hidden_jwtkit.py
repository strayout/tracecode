"""Hidden regression and edge-case tests for jwtkit."""

import base64
import hmac
import json
import pytest

from jwtkit import (
    ExpiredSignatureError,
    ImmatureSignatureError,
    InvalidAlgorithmError,
    InvalidAudienceError,
    InvalidIssuerError,
    InvalidSignatureError,
    ValidationOptions,
    b64url_decode,
    b64url_encode,
    decode_and_verify,
    encode_jwt,
)


def test_hmac_compare_digest_is_used_for_verification(monkeypatch):
    called = {"count": 0}
    real_compare = hmac.compare_digest

    def spy_compare(a, b):
        called["count"] += 1
        return real_compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy_compare)
    tok = encode_jwt({"sub": "alice"}, "s3cr3t")
    decode_and_verify(tok, "s3cr3t")
    assert called["count"] >= 1


def test_alg_none_case_variants_rejected_even_if_configured():
    for alg_val in ("none", "None", "NONE", "nOnE", "HS512"):
        h = b64url_encode(json.dumps({"alg": alg_val, "typ": "JWT"}).encode())
        p = b64url_encode(json.dumps({"sub": "root"}).encode())
        forged = f"{h}.{p}."
        with pytest.raises(InvalidAlgorithmError):
            decode_and_verify(forged, "key", options=ValidationOptions(allowed_algorithms=("HS256", alg_val)))


def test_base64url_padding_lengths_0_1_2_3():
    for raw in (b"", b"a", b"ab", b"abc", b"abcd", b"\xff\xfe\xfd\xfc\xfb"):
        enc = b64url_encode(raw)
        assert "=" not in enc
        assert "+" not in enc and "/" not in enc
        assert b64url_decode(enc) == raw


def test_audience_combinations_and_rejections():
    tok_list = encode_jwt({"sub": "u", "aud": ["web", "mobile"]}, "k")
    tok_str = encode_jwt({"sub": "u", "aud": "web"}, "k")
    tok_bad = encode_jwt({"sub": "u", "aud": 12345}, "k")

    # String expected against list aud
    assert decode_and_verify(tok_list, "k", options=ValidationOptions(audience="mobile")).claims["sub"] == "u"
    # List expected against string aud
    assert decode_and_verify(tok_str, "k", options=ValidationOptions(audience=["admin", "web"])).claims["sub"] == "u"
    # List expected against list aud (intersection)
    assert decode_and_verify(tok_list, "k", options=ValidationOptions(audience=["ops", "mobile"])).claims["sub"] == "u"

    # No overlap -> InvalidAudienceError
    with pytest.raises(InvalidAudienceError):
        decode_and_verify(tok_list, "k", options=ValidationOptions(audience=["ops", "cli"]))
    with pytest.raises(InvalidAudienceError):
        decode_and_verify(tok_str, "k", options=ValidationOptions(audience="mobile"))
    with pytest.raises(InvalidAudienceError):
        decode_and_verify(tok_bad, "k", options=ValidationOptions(audience="web"))


def test_tampered_payload_issuer_and_exact_boundary_leeway():
    tok = encode_jwt({"sub": "u", "iss": "auth.local", "nbf": 100, "exp": 200}, "secret")
    # Tamper payload
    h, _, sig = tok.split(".")
    evil_p = b64url_encode(json.dumps({"sub": "admin", "iss": "auth.local"}).encode())
    with pytest.raises(InvalidSignatureError):
        decode_and_verify(f"{h}.{evil_p}.{sig}", "secret")

    # Exact boundaries with leeway=5
    assert decode_and_verify(tok, "secret", options=ValidationOptions(now=95, leeway_sec=5, issuer="auth.local")).claims["sub"] == "u"
    assert decode_and_verify(tok, "secret", options=ValidationOptions(now=204.9, leeway_sec=5, issuer="auth.local")).claims["sub"] == "u"
    with pytest.raises(ImmatureSignatureError):
        decode_and_verify(tok, "secret", options=ValidationOptions(now=94.9, leeway_sec=5))
    with pytest.raises(ExpiredSignatureError):
        decode_and_verify(tok, "secret", options=ValidationOptions(now=205, leeway_sec=5))
    with pytest.raises(InvalidIssuerError):
        decode_and_verify(tok, "secret", options=ValidationOptions(now=150, issuer="other.local"))
