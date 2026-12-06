"""Packaging smoke tests verifying src-layout package importability."""

import ai_assistant


def test_package_importable_with_version() -> None:
    """Verify ai_assistant imports cleanly without custom PYTHONPATH."""
    assert isinstance(ai_assistant.__version__, str)
    assert ai_assistant.__version__ == "0.1.0"
