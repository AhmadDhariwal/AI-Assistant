"""Read-only inspection of local Ollama manifests and their complete blob sets."""

import ctypes as c
import json
import os
from ctypes import wintypes as w
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from re import fullmatch

from ai_assistant.llm.contracts import GatewayError
from ai_assistant.llm.local_isolation import file_sha256, validate_local_model_tag
from ai_assistant.storage.ownership import StorageBoundaryError, _api, check_directory, check_file

_MODEL = "application/vnd.ollama.image.model"
_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
_LAYER_TYPES = {
    "application/vnd.docker.container.image.v1+json",
    _MANIFEST,
    *(
        "application/vnd.ollama.image." + kind
        for kind in ("model", "projector", "system", "template", "params", "license", "messages")
    ),
}


@dataclass(frozen=True, slots=True)
class OllamaInventory:
    manifest_sha256: str
    upstream_manifest_sha256: str
    model_sha256: str
    blobs: tuple[tuple[str, int], ...]


def default_model_store() -> Path | None:
    """Resolve the standard inventory even inside the launcher's scrubbed environment."""
    try:
        return Path.home() / ".ollama" / "models"
    except RuntimeError:
        if os.name != "nt":
            return None
    folder = _api(
        c.WinDLL("shell32", use_last_error=True),
        "SHGetFolderPathW",
        [w.HWND, c.c_int, w.HANDLE, w.DWORD, w.LPWSTR],
        c.c_long,
    )
    profile = c.create_unicode_buffer(260)
    if folder(None, 0x28, None, 0, profile) == 0:  # CSIDL_PROFILE
        return Path(profile.value) / ".ollama" / "models"
    return None


def loopback_service_reachable() -> bool:
    """Probe the version endpoint without starting inference or supplying credentials."""
    connection = HTTPConnection("127.0.0.1", 11434, timeout=0.25)
    try:
        connection.request("GET", "/api/version")
        response = connection.getresponse()
        if response.status != 200:
            return False
        data = response.read(257)
        document = json.loads(data) if len(data) <= 256 else None
        return (
            isinstance(document, dict)
            and isinstance(version := document.get("version"), str)
            and fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.+-]{0,50}", version) is not None
        )
    except (OSError, HTTPException, ValueError, RecursionError):
        return False
    finally:
        connection.close()


def inspect_inventory(root: Path, model: str, *, hash_blobs: bool = False) -> OllamaInventory:
    """Check presence or hash the complete enrolled inventory without contacting the daemon."""
    validate_local_model_tag(model)
    family, tag = model.split(":")
    path = root / "manifests" / "registry.ollama.ai" / "library" / family / tag
    try:
        check_directory(path.parent)
        check_file(path)
        check_directory(root / "blobs")
        with path.open("rb") as stream:
            raw = stream.read(262_145)
        if len(raw) > 262_144:
            raise ValueError
        manifest = json.loads(raw)
        if (
            not isinstance(manifest, dict)
            or not {
                "schemaVersion",
                "mediaType",
                "config",
                "layers",
            }
            <= manifest.keys()
        ):
            raise ValueError
        extra_manifest = manifest.keys() - {"schemaVersion", "mediaType", "config", "layers"}
        if not extra_manifest <= {"runner", "format"} or any(
            not isinstance(manifest[k], str) or not fullmatch(r"[A-Za-z0-9_.-]{1,64}", manifest[k])
            for k in extra_manifest
        ):
            raise ValueError
        layers = manifest["layers"]
        if (
            manifest["schemaVersion"] != 2
            or manifest["mediaType"] != _MANIFEST
            or not isinstance(layers, list)
            or not 1 <= len(layers) <= 24
        ):
            raise ValueError
        hashes = []
        model_hashes = []
        manifest_sha256 = sha256(raw).hexdigest()
        upstream_sha256 = None
        for entry in [manifest["config"], *layers]:
            if not isinstance(entry, dict) or not {"mediaType", "digest", "size"} <= entry.keys():
                raise ValueError
            extra_entry = entry.keys() - {"mediaType", "digest", "size"}
            if extra_entry and (
                extra_entry != {"from"}
                or not isinstance(entry["from"], str)
                or "://" in entry["from"]
                or ".." in entry["from"]
                or not fullmatch(r"[A-Za-z0-9_./:-]{1,256}", entry["from"])
            ):
                raise ValueError
            digest, size, kind = entry["digest"], entry["size"], entry["mediaType"]
            if (
                kind not in _LAYER_TYPES
                or not isinstance(digest, str)
                or not fullmatch(r"sha256:[0-9a-f]{64}", digest)
                or type(size) is not int
                or not 0 < size <= 8 * 1024**3
            ):
                raise ValueError
            blob = root / "blobs" / ("sha256-" + digest[7:])
            check_file(blob)
            if blob.stat().st_size != size or (hash_blobs and file_sha256(blob) != digest[7:]):
                raise ValueError
            if kind == _MANIFEST:
                if upstream_sha256 is not None or size > 262_144:
                    raise ValueError
                with blob.open("rb") as stream:
                    upstream = stream.read(262_145)
                if sha256(upstream).hexdigest() != digest[7:] or json.loads(upstream) != (
                    manifest | {"layers": [x for x in layers if x != entry]}
                ):
                    raise ValueError
                upstream_sha256 = digest[7:]
            hashes.append((digest[7:], size))
            if kind == _MODEL:
                model_hashes.append(digest[7:])
        if len(model_hashes) != 1:
            raise ValueError
        return OllamaInventory(
            manifest_sha256, upstream_sha256 or manifest_sha256, model_hashes[0], tuple(hashes)
        )
    except FileNotFoundError:
        raise GatewayError("LOCAL_ARTIFACT_MISSING") from None
    except (OSError, StorageBoundaryError, ValueError, TypeError, RecursionError):
        raise GatewayError("LOCAL_ARTIFACT_INVALID") from None
