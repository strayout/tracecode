"""Visible tests for jwtkit HS256 JWT validator."""

import base64
import json
import pytest

from jwtkit import (
    ExpiredSignatureError,
    ImmatureSignatureError,
    InvalidAlgorithmError,
    ValidationOptions,
    b64url_encode,
    decode_and_verify,
    encode_jwt,
)


def test_unpadded_base64url_encoding_and_decoding():
    token = encode_jwt({"sub": "user-1", "exp": 2000}, "top-secret")
    assert "=" not in token
    verified = decode_and_verify(token, "top-secret", options=ValidationOptions(now=1500))
    assert verified.claims["sub"] == "user-1"


def test_alg_none_token_is_always_rejected():
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "admin"}).encode()).decode().rstrip("=")
    forged = f"{header}.{payload}."
    with pytest.raises(InvalidAlgorithmError):
        decode_and_verify(forged, "top-secret")


def test_clock_skew_leeway_for_exp_and_nbf():
    token = encode_jwt({"sub": "u1", "nbf": 1000, "exp": 2000}, "secret")
    # 5 seconds before nbf with 10s leeway -> accepted
    v1 = decode_and_verify(token, "secret", options=ValidationOptions(now=995, leeway_sec=10))
    assert v1.claims["sub"] == "u1"
    # 15 seconds before nbf with 10s leeway -> rejected
    with pytest.raises(ImmatureSignatureError):
        decode_and_verify(token, "secret", options=ValidationOptions(now=985, leeway_sec=10))

    # 5 seconds past exp with 10s leeway -> accepted
    v2 = decode_and_verify(token, "secret", options=ValidationOptions(now=2005, leeway_sec=10))
    assert v2.claims["sub"] == "u1"
    # 10 seconds past exp with 10s leeway -> expired
    with pytest.raises(ExpiredSignatureError):
        decode_and_verify(token, "secret", options=ValidationOptions(now=2010, leeway_sec=10))


def test_audience_claim_supports_list_and_string():
    token = encode_jwt({"sub": "u1", "aud": ["billing", "analytics"]}, "secret")
    v = decode_and_verify(token, "secret", options=ValidationOptions(audience="analytics"))
    assert v.claims["sub"] == "u1"
    assert "=" not in b64url_encode(b"a")
