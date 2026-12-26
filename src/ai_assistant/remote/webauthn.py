"""The small part of WebAuthn and device-key signing that one ES256 phone needs.

Every function raises ``ValueError`` for anything unexpected. Nothing here keeps state.
"""

import json
from base64 import urlsafe_b64decode
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from re import fullmatch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.hashes import SHA256

from ai_assistant.remote.constants import PHONE_HOST, PHONE_ORIGIN
from ai_assistant.remote.wire import WireError, loads

_PRESENT, _VERIFIED, _ATTESTED, _EXTENDED = 0x01, 0x04, 0x40, 0x80
_CURVE = ec.SECP256R1()
_ES256 = ec.ECDSA(SHA256())
# The only encoding CTAP2 allows for a P-256 signing key: kty 2, alg -7, crv 1, then x and y.
_COSE_X, _COSE_Y = bytes.fromhex("a5010203262001215820"), bytes.fromhex("225820")
_MAX_NUMBER = 2**53 - 1


def decode(value: object, *, limit: int = 4096) -> bytes:
    """Strict base64url without padding. Every value has exactly one accepted spelling."""
    if not isinstance(value, str) or len(value) > limit or not fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid base64url.")
    content = urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(value) % 4 == 1 or encode(content) != value:
        raise ValueError("Invalid base64url.")
    return content


def encode(content: bytes) -> str:
    from base64 import urlsafe_b64encode

    return urlsafe_b64encode(content).decode("ascii").rstrip("=")


def public_key(point: bytes) -> ec.EllipticCurvePublicKey:
    """An uncompressed P-256 point. The library refuses a point that is not on the curve."""
    if len(point) != 65 or point[0] != 4:
        raise ValueError("Invalid public key.")
    return ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, point)


# Device key.


def _plain(value: object) -> None:
    """Only values that Python and JavaScript write in exactly the same way."""
    if value is None or isinstance(value, bool | str):
        return
    if type(value) is int and abs(value) <= _MAX_NUMBER:
        return
    if isinstance(value, list):
        for item in value:
            _plain(item)
        return
    if isinstance(value, dict) and all(isinstance(key, str) and key.isascii() for key in value):
        for item in value.values():
            _plain(item)
        return
    raise ValueError("This value cannot be signed.")


def signed_text(
    operation: str,
    params: dict[str, object],
    body: dict[str, object] | None,
    key: str | None,
    binding: str,
    nonce: str,
    counter: int,
) -> bytes:
    """The exact text the phone signs. frontend/src/phone/signing.ts builds the same one."""
    content: list[object] = [
        "studio-remote-v1", PHONE_ORIGIN, operation, params, body, key, binding, nonce, counter,
    ]  # fmt: skip
    _plain(content)
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return text.encode("utf-8")


def device_signed(key: bytes, signature: object, text: bytes) -> None:
    """WebCrypto writes r and s as two 32-byte numbers."""
    raw = decode(signature)
    if len(raw) != 64:
        raise ValueError("Invalid signature.")
    der = utils.encode_dss_signature(
        int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
    )
    _verify(key, der, text)


def _verify(key: bytes, signature: bytes, content: bytes) -> None:
    try:
        public_key(key).verify(signature, content, _ES256)
    except InvalidSignature:
        raise ValueError("Wrong signature.") from None


# Passkey.


@dataclass(frozen=True, slots=True)
class Credential:
    id: bytes
    key: bytes
    count: int


def challenge_of(raw: bytes, kind: str) -> str:
    """Check who asked and where, and return the challenge. The caller checks and uses it up."""
    try:
        data = loads(raw)
    except WireError:
        raise ValueError("Invalid client data.") from None
    challenge = data.get("challenge")
    if (
        data.get("type") != kind
        or data.get("origin") != PHONE_ORIGIN
        or data.get("crossOrigin", False) is not False
        or "topOrigin" in data
        or not isinstance(challenge, str)
    ):
        raise ValueError("Wrong client data.")
    return challenge


def _authenticator(data: bytes) -> tuple[int, int]:
    """Flags and signature count, after the RP ID, presence and user verification checks."""
    if len(data) < 37 or not compare_digest(data[:32], sha256(PHONE_HOST.encode()).digest()):
        raise ValueError("Wrong RP ID.")
    flags = data[32]
    if not flags & _PRESENT or not flags & _VERIFIED:
        raise ValueError("The user was not verified.")
    return flags, int.from_bytes(data[33:37], "big")


def registration(data: bytes) -> Credential:
    flags, count = _authenticator(data)
    if not flags & _ATTESTED or len(data) < 55:
        raise ValueError("No credential.")
    end = 55 + int.from_bytes(data[53:55], "big")
    identifier, cose = data[55:end], data[end : end + 77]
    x, y = cose[10:42], cose[45:77]
    if (
        not 16 <= len(identifier) <= 1023
        or len(cose) != 77
        or cose[:10] != _COSE_X
        or cose[42:45] != _COSE_Y
        or (len(data) != end + 77 and not flags & _EXTENDED)
    ):
        raise ValueError("Unsupported credential.")
    key = b"\x04" + x + y
    public_key(key)
    return Credential(identifier, key, count)


def assertion(credential: Credential, data: bytes, client_data: bytes, signature: bytes) -> int:
    """Verify a sign-in and return the new signature count."""
    _, count = _authenticator(data)
    _verify(credential.key, signature, data + sha256(client_data).digest())
    # Synced passkeys always send 0. A count that does not rise means a copied authenticator.
    if (count or credential.count) and count <= credential.count:
        raise ValueError("The signature count did not rise.")
    return count
