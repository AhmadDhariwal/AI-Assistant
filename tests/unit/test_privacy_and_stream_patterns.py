"""Equivalence and worst-case timing tests for stream tail and email detection."""

from __future__ import annotations

import itertools
import random
import re
import time

import pytest

from ai_assistant.llm.adapters import _STREAM_SUSPICIOUS_TAIL, _safe_stream_flush_index
from ai_assistant.llm.contracts import Classification
from ai_assistant.llm.privacy import (
    _contains_email,
    classify_chat_text,
    contains_credential,
    contains_personal_data,
)

# Legacy patterns retained strictly as differential oracles on short inputs.
_LEGACY_STREAM_TAIL = re.compile(
    r"(?:"
    r"-{1,5}[A-Za-z ]{0,40}|"
    r"(?<![\w.-])\.(?:e(?:n(?:v)?)?)?|"
    r"\b(?:bearer(?:\s+\S*)?|"
    r"sk-[a-z0-9_-]*|"
    r"AIza[a-z0-9_-]*|"
    r"tvly-[a-z0-9_-]*|"
    r"(?:[a-z0-9_]*(?:api[_-]?key|password|token|secret)|authorization|cookie)"
    r"(?:\s*[\"']?\s*(?:[:=]\s*\S*)?)?)"
    r")$",
    re.IGNORECASE,
)
_LEGACY_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


@pytest.mark.parametrize(
    ("text", "secret", "expected_prefix"),
    [
        ("Hello world ", "", "Hello world "),
        ("Hello sk-partial", "", "Hello "),
        ("Hello AIzaPartial", "", "Hello "),
        ("Hello tvly-part", "", "Hello "),
        ("Use bearer abc", "", "Use "),
        ("Read .en", "", "Read "),
        ("Cert -----BEGIN PRIV", "", "Cert "),
        ("Set api_key = ", "", "Set "),
        ("Set token ' : val", "", "Set "),
        ("Header Authorization: ", "", "Header "),
        ("SingleWordWithoutSpaces", "", ""),
        ("Prefix secr", "secret-value-123", "Prefix "),
        ("", "secret-value-123", ""),
    ],
)
def test_safe_stream_flush_index_holds_back_suspicious_tails(
    text: str, secret: str, expected_prefix: str
) -> None:
    idx = _safe_stream_flush_index(text, secret)
    assert text[:idx] == expected_prefix


def test_stream_suspicious_tail_matches_legacy_pattern_on_grid_and_random_inputs() -> None:
    prefixes = ("", "x ", "my_")
    keys = ("token", "api_key", "api-key", "password", "secret", "authorization", "cookie")
    ws1 = ("", " ", "  ", "\n")
    quotes = ("", '"', "'")
    ws2 = ("", " ", "\n")
    seps = ("", ":", "=")
    ws3 = ("", " ")
    vals = ("", "abc", "a b", "abc\n")

    for p, k, s1, q, s2, sep, s3, v in itertools.product(
        prefixes, keys, ws1, quotes, ws2, seps, ws3, vals
    ):
        text = p + k + s1 + q + s2 + sep + s3 + v
        old = _LEGACY_STREAM_TAIL.search(text)
        new = _STREAM_SUSPICIOUS_TAIL.search(text)
        assert (None if old is None else (old.start(), old.end())) == (
            None if new is None else (new.start(), new.end())
        ), repr(text)

    rng = random.Random(20261228)
    parts = [
        "",
        " ",
        "  ",
        "\t",
        "\n",
        "\r",
        '"',
        "'",
        ":",
        "=",
        "!",
        "a",
        "1",
        "_",
        "-",
        ".",
        ".e",
        ".en",
        ".env",
        "token",
        "secret",
        "password",
        "api_key",
        "api-key",
        "apikey",
        "authorization",
        "cookie",
        "bearer",
        "sk-",
        "AIza",
        "tvly-",
        "-----",
        "BEGIN PRIVATE",
        "my_token",
    ]
    for _ in range(15_000):
        text = "".join(rng.choices(parts, k=rng.randint(1, 8)))
        old = _LEGACY_STREAM_TAIL.search(text)
        new = _STREAM_SUSPICIOUS_TAIL.search(text)
        assert (None if old is None else (old.start(), old.end())) == (
            None if new is None else (new.start(), new.end())
        ), repr(text)


@pytest.mark.parametrize(
    "text",
    [
        "token" + " " * 40_000 + "!",
        "token" + " " * 20_000 + '"' + " " * 20_000 + "!",
        "token" + " " * 20_000 + "=" + " " * 20_000 + "a b",
        "token" + ' " ' * 12_000 + "!",
        "bearer" + " " * 40_000 + "a b",
        "a" * 20_000 + "token" + " " * 20_000 + "!",
        "-" * 40_000 + "!",
        "a" * 40_000,
    ],
    ids=[
        "token-spaces",
        "token-spaces-quote-spaces",
        "token-spaces-equals-spaces",
        "token-repeated-quotes",
        "bearer-spaces",
        "long-identifier-token-spaces",
        "dashes",
        "no-whitespace",
    ],
)
def test_stream_suspicious_tail_stays_fast_on_adversarial_inputs(text: str) -> None:
    t0 = time.perf_counter()
    match = _STREAM_SUSPICIOUS_TAIL.search(text)
    idx = _safe_stream_flush_index(text, "sk-secret-key-0123456789")
    elapsed = time.perf_counter() - t0
    assert match is None
    assert 0 <= idx <= len(text)
    assert elapsed < 0.5, f"stream tail took {elapsed:.3f}s"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("user@example.com", True),
        ("Contact a.b+c_d-e%1@sub.example.co.uk today.", True),
        ("(alice@example.org)", True),
        ("alice@example.com!", True),
        ("alice@example.com-extra", True),
        ("alice@example.com.extra", True),
        ("a.@b.co", True),
        (".a@b.co", True),
        ("a@b..co", True),
        ("a@..co", True),
        ("é.@example.com", True),
        ("éa.@example.com", True),
        ("", False),
        ("@", False),
        ("a@b.c", False),
        ("a@.co", False),
        ("--@example.com", False),
        ("..@example.com", False),
        ("alice@example.com_extra", False),
        ("alice@example.com1", False),
        ("alice@example.comé", False),
        ("éa@example.com", False),
        ("no email here at all", False),
    ],
)
def test_email_detection_positive_negative_and_boundaries(text: str, expected: bool) -> None:
    assert _contains_email(text) is expected
    assert (_LEGACY_EMAIL.search(text) is not None) is expected
    assert contains_personal_data(text) is expected
    classes = classify_chat_text(text)
    assert (Classification.PERSONAL in classes) is expected


def test_email_detection_matches_legacy_regex_on_random_inputs() -> None:
    rng = random.Random(20261228)
    alphabet = list("ab1._%+-@! \né")
    for _ in range(25_000):
        text = "".join(rng.choices(alphabet, k=rng.randint(1, 20)))
        assert _contains_email(text) is (_LEGACY_EMAIL.search(text) is not None), repr(text)


@pytest.mark.parametrize(
    "text",
    [
        "a." * 20_000 + "!",
        "a@" + "a." * 20_000 + "!",
        "a." * 20_000 + "@x",
        "a@" * 20_000,
        "@" * 40_000,
        "a@" + ".ab1" * 10_000,
        "a." * 10_000 + "@" + "a." * 10_000 + "!",
    ],
    ids=[
        "dotted-local-no-at",
        "at-then-dotted-domain",
        "dotted-local-short-domain",
        "repeated-a-at",
        "repeated-at",
        "digit-terminated-tlds",
        "split-dotted-around-at",
    ],
)
def test_email_detection_stays_fast_on_adversarial_inputs(text: str) -> None:
    t0 = time.perf_counter()
    assert _contains_email(text) is False
    assert contains_personal_data(text) is False
    assert contains_credential(text) is False
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5, f"email/personal/credential check took {elapsed:.3f}s"


def test_unicode_case_and_split_stream_equivalence() -> None:
    """Verify Unicode case-folding, mixed case, and split-stream chunk boundaries match legacy."""
    unicode_cases = [
        "USER@EXAMPLE.COM",
        "Alice.Bob+Tag@Sub.Example.ORG",
        "résumé@example.com",
        "é.user@example.com",
        "user@example.com\u0130",
        "user@example.com\u017f",
        "user@example.com\u212a",
        "user@example.com\u0660",
        "user@example.com\U0001d400",
        "user@example.com\u00a0next",
        "user@example.com\u200bnext",
        "Contact \u00a0ALICE@EXAMPLE.COM\u200b now",
        "TOKEN = 'abc'",
        "ApI_KeY : val",
        "AUTHORIZATION: Bearer",
        "my_SECRET = ",
        "BeArEr abc",
        "SK-AbCd123",
        "aIzA_Test9",
        "TVLY-DevKey",
        "-----BEGIN PRIVATE KEY",
        "read .ENV",
        "clé API_KEY = ",
        "\u017fsecret = ",
        "token\u00a0= ",
        "token\u2000: ",
    ]
    for sample in unicode_cases:
        assert _contains_email(sample) is (_LEGACY_EMAIL.search(sample) is not None), repr(sample)
        old = _LEGACY_STREAM_TAIL.search(sample)
        new = _STREAM_SUSPICIOUS_TAIL.search(sample)
        assert (None if old is None else (old.start(), old.end())) == (
            None if new is None else (new.start(), new.end())
        ), repr(sample)

    # Split-stream test: streaming text in arbitrary chunk sizes must hold back suspicious tails
    # identically to the legacy regex and never flush a partial secret prefix before completion.
    def legacy_flush_index(text: str, secret: str) -> int:
        limit = len(text)
        last_ws = max(text.rfind(" "), text.rfind("\n"), text.rfind("\t"), text.rfind("\r"))
        limit = min(limit, last_ws + 1 if last_ws >= 0 else 0)
        if limit > 0:
            match = _LEGACY_STREAM_TAIL.search(text)
            if match is not None:
                limit = min(limit, match.start())
        if secret:
            for length in range(min(len(text), len(secret)), 0, -1):
                if secret.startswith(text[-length:]):
                    limit = min(limit, len(text) - length)
                    break
        return max(0, limit)

    secret = "sk-live-secret-9876543210"
    full_messages = [
        f"Here is your value: {secret} and done.",
        "Header Authorization: Bearer supersecretvalue1234567890 ok",
        "Config API_KEY = 'tvly-dev-abcdef1234567890' end",
        "Cert -----BEGIN PRIVATE KEY----- body",
        "File .env contains secrets",
        "Email ALICE@EXAMPLE.COM and café text.",
    ]
    for msg in full_messages:
        for step in (1, 2, 3, 5):
            buf = ""
            emitted = ""
            for i in range(0, len(msg), step):
                buf += msg[i : i + step]
                idx = _safe_stream_flush_index(buf, secret)
                assert idx == legacy_flush_index(buf, secret), (msg, step, buf)
                # While only a strict prefix of secret has arrived, none of it may be flushed.
                if secret and secret not in buf:
                    for prefix_len in range(4, len(secret)):
                        if buf.endswith(secret[:prefix_len]):
                            assert not buf[:idx].endswith(secret[:prefix_len])
                emitted += buf[:idx]
                buf = buf[idx:]
            assert emitted + buf == msg
