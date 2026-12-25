"""OpenAI token counting from verified local vocabulary files. Nothing is ever downloaded."""

import os
import tempfile
import threading
from hashlib import sha256
from pathlib import Path
from typing import Any

from ai_assistant.coding.contracts import CodingAgentError

# Names that tiktoken gives its cached files, and the content hashes it expects.
_VOCABULARIES = {
    "9b5ad71b2ce5302211f9c61530b329a4922fc6a4": (  # cl100k_base
        "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
    ),
    "fb374d419588a4632f3f557e76b4b70aebbca790": (  # o200k_base and o200k_harmony
        "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    ),
}
_ENCODINGS = ("o200k_base", "o200k_harmony", "cl100k_base")
_LOCK = threading.Lock()
_loaded: tuple[Any, ...] | None = None


def _refuse_download(blobpath: str) -> bytes:
    raise OSError(f"Downloading is not allowed: {blobpath}")


def _folder() -> Path | None:
    """The folder tiktoken would use. An empty setting means that it would use no files."""
    for name in ("TIKTOKEN_CACHE_DIR", "DATA_GYM_CACHE_DIR"):
        if name in os.environ:
            return Path(os.environ[name]) if os.environ[name] else None
    return Path(tempfile.gettempdir()) / "data-gym-cache"


def _verified(folder: Path | None) -> bool:
    try:
        return folder is not None and all(
            sha256((folder / name).read_bytes()).hexdigest() == digest
            for name, digest in _VOCABULARIES.items()
        )
    except OSError:
        return False


def encodings() -> tuple[Any, ...]:
    """Load once per process, or refuse so that no paid request is made without a count."""
    global _loaded
    with _LOCK:
        if _loaded is None:
            try:
                import tiktoken
                import tiktoken.load

                # tiktoken replaces a missing or damaged file from the web. This closes that path
                # even if a file disappears between the check and the load.
                tiktoken.load.read_file = _refuse_download
                if not _verified(_folder()):
                    raise OSError("missing or damaged")
                _loaded = tuple(tiktoken.get_encoding(name) for name in _ENCODINGS)
            except Exception:
                raise CodingAgentError(
                    "TOKENIZER_UNAVAILABLE",
                    "The local token counting files are missing or damaged. Restore "
                    "cl100k_base and o200k_base in the data-gym-cache folder. Nothing was sent.",
                ) from None
        return _loaded


def count_tokens(text: str) -> int:
    """Highest count of the encodings."""
    return max(len(encoding.encode(text, disallowed_special=())) for encoding in encodings())
