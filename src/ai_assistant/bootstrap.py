"""Own the P1-01 startup and shutdown boundary."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TextIO

from ai_assistant.config import Settings, load_settings
from ai_assistant.logging_setup import bootstrap_logger


@contextmanager
def bootstrap(stream: TextIO | None = None) -> Iterator[Settings]:
    """Validate configuration before allocating bootstrap resources."""
    settings = load_settings()
    with bootstrap_logger(settings.app_log_level, stream) as logger:
        logger.info("configuration_validated")
        try:
            yield settings
        finally:
            logger.info("shutdown")


def main() -> int:
    """Run the configuration-only bootstrap entry point."""
    try:
        with bootstrap():
            return 0
    except KeyboardInterrupt:
        _report_stop("interrupted")
        return 130
    except Exception:
        _report_stop("startup_failed")
        return 1


def _report_stop(event: str) -> None:
    try:
        with bootstrap_logger("ERROR") as logger:
            logger.error(event)
    except OSError:
        # The process can still return its failure code if stderr is unavailable.
        pass
