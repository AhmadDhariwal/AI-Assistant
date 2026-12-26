"""Strict frames on the gateway pipe: 4-byte length, one JSON object, at most 64 KiB."""

import json
import re
from base64 import b64decode
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Never

VERSION = 2  # 2: a reply can set or clear the phone's session cookie.
MAX_FRAME = 64 * 1024
PIECE = 40 * 1024
MAX_REPLY = 2 * 1024 * 1024
WINDOW = 4  # Pieces the core may send before the gateway confirms one.
MAX_ID = 2**53 - 1

type Message = dict[str, object]
type Check = Callable[[object], bool]


class WireError(Exception):
    """A redacted protocol failure. The pipe closes; nothing is retried."""


class TooLarge(WireError):
    """The message does not fit in one frame."""


def _count(low: int, high: int) -> Check:
    return lambda value: type(value) is int and low <= value <= high


def _text(pattern: str) -> Check:
    match = re.compile(pattern).fullmatch
    return lambda value: isinstance(value, str) and match(value) is not None


def _object(value: object) -> bool:
    return isinstance(value, dict)


CREDENTIALS = frozenset({"session", "binding", "signature", "nonce", "counter", "confirmation"})
_CREDENTIAL = _text(r"[A-Za-z0-9._~+/=-]{1,1024}")
LOGIN = _text(r"[!-~]{1,254}")  # Added by Tailscale. A local program can forge it.


def _credentials(value: object) -> bool:
    return (
        isinstance(value, dict)
        and value.keys() <= CREDENTIALS | {"login"}
        and all((LOGIN if name == "login" else _CREDENTIAL)(item) for name, item in value.items())
    )


COOKIE_VALUE = _text(r"[A-Za-z0-9_-]{43}")
KEY = _text(r"[A-Za-z0-9._-]{1,128}")
_ID, _LEFT = _count(1, MAX_ID), _count(0, 7 * 86400)
_PROBE = _text(r"blocked|refused|open|error")
_CODE = _text(r"[A-Z_]{1,64}")
_PIECE = _text(r"[A-Za-z0-9+/]*={0,2}")

FROM_GATEWAY: Mapping[str, Mapping[str, Check]] = MappingProxyType(
    {
        # An older gateway is let in this far, so that the laptop can say what is wrong.
        "hello": {"v": _count(1, 99), "port": _count(1, 65535), "v4": _PROBE, "v6": _PROBE},
        "beat": {},
        "req": {
            "id": _ID,
            "op": _text(r"[a-z_.]{1,64}"),
            "params": _object,
            "body": lambda value: value is None or _object(value),
            "creds": _credentials,
            "key": lambda value: value is None or KEY(value),
        },
        "cancel": {"id": _ID},
        "credit": {"id": _ID},
    }
)
FROM_CORE: Mapping[str, Mapping[str, Check]] = MappingProxyType(
    {
        "welcome": {"v": _count(VERSION, VERSION), "left": _LEFT},
        "beat": {"left": _LEFT},
        "refuse": {},
        "head": {
            "id": _ID,
            "stream": lambda value: isinstance(value, bool),
            "cookie": lambda value: value is None or value == "" or COOKIE_VALUE(value),
        },
        "data": {"id": _ID, "i": _count(0, MAX_ID), "b": _PIECE},
        "end": {"id": _ID},
        "fail": {"id": _ID, "status": _count(400, 599), "code": _CODE},
    }
)


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("Duplicate key.")
    return value


def _constant(_: str) -> Never:
    raise ValueError("Nonfinite number.")


def loads(content: bytes) -> dict[str, object]:
    """Parse one strict JSON object."""
    try:
        value = json.loads(
            content.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant
        )
        if not isinstance(value, dict):
            raise ValueError("Expected an object.")
        return value
    except (ValueError, RecursionError):
        raise WireError("INVALID_JSON") from None


def dumps(message: Message) -> bytes:
    try:
        content = json.dumps(
            message, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise WireError("INVALID_JSON") from None
    # The sequence number is added later, so leave room for it.
    if len(content) > MAX_FRAME - 32:
        raise TooLarge("FRAME_TOO_LARGE")
    return content


def frame(content: bytes, sequence: int) -> bytes:
    """Add the sequence number at write time, after the queues have decided the order."""
    numbered = b'{"s":%d,' % sequence + content[1:]
    return len(numbered).to_bytes(4, "little") + numbered


def size(header: bytes) -> int:
    length = int.from_bytes(header, "little")
    if len(header) != 4 or not 2 <= length <= MAX_FRAME:
        raise WireError("INVALID_FRAME")
    return length


def parse(content: bytes, expected: int, kinds: Mapping[str, Mapping[str, Check]]) -> Message:
    message = loads(content)
    sequence = message.pop("s", None)
    if type(sequence) is not int or sequence != expected:
        raise WireError("OUT_OF_ORDER")
    kind = message.get("t")
    fields = kinds.get(kind) if isinstance(kind, str) else None
    if (
        fields is None
        or message.keys() - {"t"} != fields.keys()
        or not all(check(message[name]) for name, check in fields.items())
    ):
        raise WireError("INVALID_MESSAGE")
    return message


def piece(value: object) -> bytes:
    try:
        content = b64decode(str(value), validate=True)
    except ValueError:
        raise WireError("INVALID_MESSAGE") from None
    if len(content) > PIECE:
        raise WireError("INVALID_MESSAGE")
    return content
