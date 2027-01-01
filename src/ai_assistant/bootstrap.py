"""Own the P1-01 startup and shutdown boundary."""

from argparse import ArgumentParser
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal, TextIO

from ai_assistant.config import Settings, load_settings, resolve_project_root
from ai_assistant.logging_setup import bootstrap_logger


@contextmanager
def bootstrap(
    stream: TextIO | None = None,
    *,
    database_url: str | None = None,
    ui_frontend: Literal["legacy", "angular"] | None = None,
) -> Iterator[Settings]:
    """Validate configuration before allocating bootstrap resources."""
    overrides: dict[str, object] = {}
    if database_url is not None:
        overrides["database_url"] = database_url
    if ui_frontend is not None:
        overrides["ui_frontend"] = ui_frontend
    settings = load_settings() if not overrides else Settings(**overrides)
    with bootstrap_logger(settings.app_log_level, stream) as logger:
        logger.info("configuration_validated")
        try:
            yield settings
        finally:
            logger.info("shutdown")


def main() -> int:
    """Run the configuration-only bootstrap entry point."""
    parser = ArgumentParser(description="Validate assistant configuration")
    parser.add_argument("--project-root")
    options = parser.parse_args()
    try:
        if options.project_root is not None:
            resolve_project_root(options.project_root)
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
