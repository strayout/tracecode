"""Pure-Python HS256 JWT encoder, decoder, and RFC 7519 claims validator."""

from jwtkit.crypto import sign_hs256, verify_hs256
from jwtkit.encoding import (
    JWTFormatError,
    b64url_decode,
    b64url_encode,
    decode_json_segment,
    encode_json_segment,
)
from jwtkit.validator import (
    ExpiredSignatureError,
    ImmatureSignatureError,
    InvalidAlgorithmError,
    InvalidAudienceError,
    InvalidIssuerError,
    InvalidSignatureError,
    JWTError,
    ValidationOptions,
    VerifiedToken,
    decode_and_verify,
    encode_jwt,
)

__all__ = [
    "ExpiredSignatureError",
    "ImmatureSignatureError",
    "InvalidAlgorithmError",
    "InvalidAudienceError",
    "InvalidIssuerError",
    "InvalidSignatureError",
    "JWTError",
    "JWTFormatError",
    "ValidationOptions",
    "VerifiedToken",
    "b64url_decode",
    "b64url_encode",
    "decode_and_verify",
    "decode_json_segment",
    "encode_json_segment",
    "encode_jwt",
    "sign_hs256",
    "verify_hs256",
]
