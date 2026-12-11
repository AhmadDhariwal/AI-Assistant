"""Emit structured bootstrap events using a closed, secret-safe schema."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TextIO

_EVENTS = frozenset({"configuration_validated", "startup_failed", "shutdown", "interrupted"})
_LEVELS = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARNING",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRITICAL",
}


class RedactedEventFormatter(logging.Formatter):
    """Exclude free-form messages, arguments, headers, extras and exception details."""

    def format(self, record: logging.LogRecord) -> str:
        event = record.msg
        if type(event) is not str or event not in _EVENTS:
            event = "redacted"
        return json.dumps({"level": _LEVELS.get(record.levelno, "UNKNOWN"), "event": event})


class _EventHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        # The default handler can print the original message and arguments on I/O failure.
        raise OSError("Could not write a bootstrap event.") from None


@contextmanager
def bootstrap_logger(level: str, stream: TextIO | None = None) -> Iterator[logging.Logger]:
    logger = logging.Logger("ai_assistant.bootstrap", level=level)
    handler = _EventHandler(stream)
    handler.setFormatter(RedactedEventFormatter())
    logger.addHandler(handler)
    try:
        yield logger
    finally:
        logger.removeHandler(handler)
        handler.close()
