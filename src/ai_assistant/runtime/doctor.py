"""Read-only startup diagnostic report (ap-doctor).

Checks project boundaries, ambient environment conflicts, .env encoding/ACLs/syntax,
credential presence/syntax booleans, Cloud/Hybrid/Mock mode readiness, SQLite schema
and pending migrations, and loopback port availability.

Never prints API keys, owner tokens, passwords, or raw .env lines. Never modifies
files or databases and never makes network requests.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import socket
import sqlite3
from base64 import urlsafe_b64encode
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from dotenv.parser import parse_stream
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_hybrid_settings,
    load_live_chat_settings,
    project_database_path,
    read_trusted_dotenv,
    resolve_project_root,
    valid_live_api_key,
    valid_tavily_api_key,
    validate_owner_token,
)
from ai_assistant.runtime.provisioning import _is_angular_build_valid
from ai_assistant.storage.migrations import packaged_migrations
from ai_assistant.storage.ownership import (
    StorageBoundaryError,
    WindowsFiles,
    check_directory,
    check_file,
)

StatusKind = Literal["ok", "warn", "fail"]

_CREDENTIAL_FIELDS: tuple[str, ...] = (
    "local_api_token",
    "openai_api_key",
    "gemini_api_key",
    "deepseek_api_key",
    "tavily_api_key",
)


class DiagnosticCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    check: str
    status: StatusKind
    detail: str


class DoctorReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_root: str
    env_file: str
    database_url: str
    healthy: bool
    checks: tuple[DiagnosticCheck, ...] = ()
    ambient_env_conflicts: tuple[str, ...] = ()
    credentials: dict[str, dict[str, bool]] = Field(default_factory=dict)
    modes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    pending_migrations: tuple[str, ...] = ()


def _ephemeral_token() -> str:
    return urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def _check_port_available(host: str = "127.0.0.1", port: int = 8000) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _check_env_file_details(env_path: Path) -> list[DiagnosticCheck]:
    results: list[DiagnosticCheck] = []
    if not env_path.is_file():
        results.append(
            DiagnosticCheck(
                check="env_file",
                status="warn",
                detail=".env file is absent (mock mode works; cloud/hybrid require .env).",
            )
        )
        return results

    try:
        check_directory(env_path.parent)
        check_file(env_path)
        if os.name == "nt":
            files = WindowsFiles()
            with files.pin(env_path.parent) as parent_h:
                files.verify_directory_mode(parent_h)
                files.verify_protection(parent_h)
                with files.pin(env_path) as file_h:
                    files.verify_protection(file_h)
        results.append(
            DiagnosticCheck(
                check="env_acl",
                status="ok",
                detail="NTFS ownership and ACL protection verified.",
            )
        )
    except (StorageBoundaryError, OSError) as exc:
        results.append(
            DiagnosticCheck(
                check="env_acl",
                status="fail",
                detail=str(exc) or "NTFS protection check failed.",
            )
        )
        return results

    raw_bytes = env_path.read_bytes()
    if b"\x00" in raw_bytes:
        results.append(
            DiagnosticCheck(check="env_encoding", status="fail", detail="Contains NUL bytes.")
        )
        return results
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        results.append(
            DiagnosticCheck(
                check="env_encoding",
                status="fail",
                detail="UTF-8 BOM detected; save .env as UTF-8 without BOM.",
            )
        )
        return results
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        results.append(
            DiagnosticCheck(check="env_encoding", status="fail", detail="Not valid UTF-8.")
        )
        return results
    results.append(
        DiagnosticCheck(check="env_encoding", status="ok", detail="Valid UTF-8 without BOM.")
    )

    allowed = set(Settings.model_fields.keys())
    seen: set[str] = set()
    duplicates: list[str] = []
    unsupported: list[str] = []
    malformed: list[int] = []
    for line_no, binding in enumerate(parse_stream(io.StringIO(text)), start=1):
        if binding.error:
            malformed.append(line_no)
            continue
        if binding.key is None:
            continue
        safe_key = binding.key if re.fullmatch(r"[A-Za-z0-9_]{1,64}", binding.key) else "<invalid>"
        if binding.key in seen:
            duplicates.append(safe_key)
        seen.add(binding.key)
        if (
            not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", binding.key)
            or binding.key.lower() not in allowed
        ):
            unsupported.append(safe_key)

    if malformed:
        results.append(
            DiagnosticCheck(
                check="env_syntax",
                status="fail",
                detail=f"Malformed syntax at entry index(es): {', '.join(map(str, malformed))}.",
            )
        )
    if duplicates:
        results.append(
            DiagnosticCheck(
                check="env_duplicates",
                status="fail",
                detail=f"Duplicate key(s): {', '.join(sorted(set(duplicates)))}.",
            )
        )
    if unsupported:
        results.append(
            DiagnosticCheck(
                check="env_unsupported_keys",
                status="fail",
                detail=f"Unsupported key(s): {', '.join(sorted(set(unsupported)))}.",
            )
        )
    if not (malformed or duplicates or unsupported):
        results.append(
            DiagnosticCheck(
                check="env_syntax",
                status="ok",
                detail=f"Parsed {len(seen)} unique supported key(s).",
            )
        )
    return results


def _check_credentials(raw: dict[str, str]) -> dict[str, dict[str, bool]]:
    summary: dict[str, dict[str, bool]] = {}
    for field in _CREDENTIAL_FIELDS:
        val = raw.get(field, "")
        present = bool(val)
        if not present:
            valid = False
        elif field == "local_api_token":
            try:
                validate_owner_token(SecretStr(val))
                valid = True
            except ValueError:
                valid = False
        elif field == "tavily_api_key":
            valid = valid_tavily_api_key(SecretStr(val))
        else:
            valid = valid_live_api_key(SecretStr(val))
        summary[field.upper()] = {"present": present, "valid_syntax": valid}
    return summary


def _check_database(root: Path, database_url: str) -> tuple[list[DiagnosticCheck], tuple[str, ...]]:
    checks: list[DiagnosticCheck] = []
    if database_url in {":memory:", "sqlite:///:memory:"}:
        checks.append(
            DiagnosticCheck(check="database", status="ok", detail="In-memory test database.")
        )
        return checks, ()
    try:
        db_path = Path(str(project_database_path(PureWindowsPath(str(root)), database_url)))
    except ConfigurationError as exc:
        checks.append(DiagnosticCheck(check="database", status="fail", detail=str(exc)))
        return checks, ()

    data_dir = root / "data"
    if data_dir.is_dir():
        try:
            check_directory(data_dir)
            if os.name == "nt":
                files = WindowsFiles()
                with files.pin(data_dir) as dh:
                    files.verify_directory_mode(dh)
                    files.verify_protection(dh)
        except (StorageBoundaryError, OSError) as exc:
            checks.append(DiagnosticCheck(check="data_dir_acl", status="fail", detail=str(exc)))
            return checks, ()

    if not db_path.is_file():
        checks.append(
            DiagnosticCheck(
                check="database",
                status="ok",
                detail=f"{db_path.name} does not exist yet (will initialize at latest schema).",
            )
        )
        return checks, ()

    try:
        check_file(db_path)
        if os.name == "nt":
            files = WindowsFiles()
            with files.pin(db_path) as fh:
                files.verify_protection(fh)
    except (StorageBoundaryError, OSError) as exc:
        checks.append(DiagnosticCheck(check="database_acl", status="fail", detail=str(exc)))
        return checks, ()

    migrations = packaged_migrations()
    latest = len(migrations)
    try:
        conn = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
        try:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            qc = conn.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        checks.append(
            DiagnosticCheck(
                check="database_integrity",
                status="fail",
                detail=f"Read-only open failed: {type(exc).__name__}.",
            )
        )
        return checks, ()

    if qc != "ok":
        checks.append(
            DiagnosticCheck(
                check="database_integrity",
                status="fail",
                detail="PRAGMA quick_check did not return ok.",
            )
        )
        return checks, ()

    if version > latest:
        checks.append(
            DiagnosticCheck(
                check="database_schema",
                status="fail",
                detail=f"Schema v{version} is newer than packaged v{latest}.",
            )
        )
        return checks, ()

    pending = tuple(m.name for m in migrations[version:])
    if pending:
        checks.append(
            DiagnosticCheck(
                check="database_schema",
                status="warn",
                detail=(
                    f"{db_path.name} is at schema v{version} (latest v{latest}); "
                    f"{len(pending)} pending migration(s). Back up before upgrading."
                ),
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                check="database_schema",
                status="ok",
                detail=f"{db_path.name} is at current schema v{version} (quick_check=ok).",
            )
        )
    return checks, pending


def diagnose(
    project_root: Path,
    *,
    env_file: Path | None = None,
    database_url: str = "sqlite:///./data/assistant.db",
) -> DoctorReport:
    """Run all read-only startup diagnostics for a checkout and return a structured report."""
    checks: list[DiagnosticCheck] = []
    root_ok = False
    try:
        resolved_root = resolve_project_root(project_root)
        root_ok = True
        checks.append(
            DiagnosticCheck(
                check="project_root",
                status="ok",
                detail=f"Canonical NTFS root verified: {resolved_root}",
            )
        )
    except ConfigurationError as exc:
        resolved_root = project_root
        checks.append(DiagnosticCheck(check="project_root", status="fail", detail=str(exc)))

    allowed = set(Settings.model_fields.keys())
    ambient = tuple(sorted(k for k in os.environ if k.lower() in allowed or k.upper() == "CI"))
    if ambient:
        checks.append(
            DiagnosticCheck(
                check="ambient_env",
                status="warn",
                detail=f"Process environment defines: {', '.join(ambient)}",
            )
        )
    else:
        checks.append(
            DiagnosticCheck(
                check="ambient_env",
                status="ok",
                detail="No conflicting Settings environment variables detected.",
            )
        )

    resolved_env = env_file if env_file is not None else (resolved_root / ".env")
    env_checks = _check_env_file_details(resolved_env)
    checks.extend(env_checks)

    raw_env: dict[str, str] | None = None
    credentials: dict[str, dict[str, bool]] = {}
    if resolved_env.is_file() and all(c.status != "fail" for c in env_checks):
        try:
            raw_env = read_trusted_dotenv(resolved_env)
            credentials = _check_credentials(raw_env)
        except ConfigurationError as exc:
            checks.append(DiagnosticCheck(check="env_load", status="fail", detail=str(exc)))

    angular_valid = _is_angular_build_valid(resolved_root / "frontend")
    modes: dict[str, dict[str, Any]] = {
        "ap-mp": {
            "ready": root_ok,
            "ui_frontend": "angular" if angular_valid else "legacy_fallback",
            "database_url": "sqlite:///./data/studio-mock.db",
        }
    }
    checks.append(
        DiagnosticCheck(
            check="mode_ap-mp",
            status="ok" if root_ok else "fail",
            detail=(
                f"Mock mode ready (UI: {'angular' if angular_valid else 'legacy fallback'})."
                if root_ok
                else "Blocked by project root check."
            ),
        )
    )

    ephemeral = _ephemeral_token()
    if resolved_env.is_file() and raw_env is not None:
        try:
            clp = load_live_chat_settings(
                resolved_env,
                database_url=database_url,
                local_api_token=ephemeral,
                ui_frontend="angular",
            )
            eligible = [
                p for p in ("openai", "gemini", "deepseek") if clp.has_live_chat_provider(p)
            ]
            tavily_ok = valid_tavily_api_key(clp.tavily_api_key)
            modes["ap-clp"] = {
                "ready": True,
                "live_chat_enabled": clp.enable_live_chat,
                "eligible_cloud_providers": eligible,
                "tavily_configured": tavily_ok,
            }
            checks.append(
                DiagnosticCheck(
                    check="mode_ap-clp",
                    status="ok",
                    detail=(
                        f"Cloud mode valid (live_chat={clp.enable_live_chat}, "
                        f"providers={eligible or ['none']}, tavily={tavily_ok})."
                    ),
                )
            )
        except ConfigurationError as exc:
            modes["ap-clp"] = {"ready": False, "error": str(exc)}
            checks.append(DiagnosticCheck(check="mode_ap-clp", status="fail", detail=str(exc)))

        if not raw_env.get("hybrid_profile"):
            modes["ap-hp"] = {
                "ready": False,
                "configured": False,
                "reason": "HYBRID_PROFILE is not set (optional unless launching ap-hp).",
            }
            checks.append(
                DiagnosticCheck(
                    check="mode_ap-hp",
                    status="warn",
                    detail=(
                        "Optional hybrid mode not configured (HYBRID_PROFILE is unset; "
                        "cloud mode ap-clp is unaffected). See README.md to enable ap-hp."
                    ),
                )
            )
        else:
            try:
                hp = load_hybrid_settings(
                    resolved_env,
                    database_url=database_url,
                    local_api_token=ephemeral,
                    ui_frontend="angular",
                )
                eligible = [
                    p for p in ("openai", "gemini", "deepseek") if hp.has_live_chat_provider(p)
                ]
                requested = list(hp.hybrid_profile.providers) if hp.hybrid_profile else []
                blocked_local = [p for p in requested if p in {"direct", "ollama"}]
                modes["ap-hp"] = {
                    "ready": True,
                    "configured": True,
                    "requested_providers": requested,
                    "eligible_cloud_providers": eligible,
                    "blocked_local_providers": blocked_local,
                    "tavily_configured": valid_tavily_api_key(hp.tavily_api_key),
                }
                checks.append(
                    DiagnosticCheck(
                        check="mode_ap-hp",
                        status="ok",
                        detail=(
                            f"Hybrid mode valid (cloud={eligible or ['none']}, "
                            f"blocked_local={blocked_local or ['none']})."
                        ),
                    )
                )
            except ConfigurationError as exc:
                modes["ap-hp"] = {"ready": False, "configured": True, "error": str(exc)}
                checks.append(DiagnosticCheck(check="mode_ap-hp", status="fail", detail=str(exc)))
    else:
        reason = ".env missing" if not resolved_env.is_file() else ".env failed validation"
        status: StatusKind = "warn" if not resolved_env.is_file() else "fail"
        for mode_key in ("ap-clp", "ap-hp"):
            modes[mode_key] = {"ready": False, "error": reason}
            checks.append(
                DiagnosticCheck(
                    check=f"mode_{mode_key}", status=status, detail=f"Blocked: {reason}"
                )
            )

    db_checks, pending = _check_database(resolved_root, database_url) if root_ok else ([], ())
    checks.extend(db_checks)

    port_free = _check_port_available()
    checks.append(
        DiagnosticCheck(
            check="port_8000",
            status="ok" if port_free else "warn",
            detail="127.0.0.1:8000 is free."
            if port_free
            else "127.0.0.1:8000 is currently in use.",
        )
    )

    healthy = all(c.status != "fail" for c in checks)
    return DoctorReport(
        project_root=str(resolved_root),
        env_file=str(resolved_env),
        database_url=database_url,
        healthy=healthy,
        checks=tuple(checks),
        ambient_env_conflicts=ambient,
        credentials=credentials,
        modes=modes,
        pending_migrations=pending,
    )


def _print_report(report: DoctorReport) -> None:
    print("=== AI-Assistant Startup Diagnostics (ap-doctor) ===")
    print(f"Project root: {report.project_root}")
    print(f"Env file:     {report.env_file}")
    print(f"Database URL: {report.database_url}")
    print(f"Healthy:      {report.healthy}")
    for item in report.checks:
        tag = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}[item.status]
        print(f"  [{tag}] {item.check}: {item.detail}")
    if report.credentials:
        print("Credentials (presence/syntax only; values never read or printed):")
        for name, state in report.credentials.items():
            print(f"  - {name}: present={state['present']} valid_syntax={state['valid_syntax']}")
    if report.pending_migrations:
        print(f"Pending DB migrations: {', '.join(report.pending_migrations)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only AI-Assistant startup diagnostics")
    parser.add_argument("--project-root", type=Path, default=None)
    parser.add_argument("--env-file", type=Path, default=None)
    parser.add_argument("--database-url", default="sqlite:///./data/assistant.db")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = args.project_root or Path(__file__).resolve().parents[3]
    report = diagnose(root, env_file=args.env_file, database_url=args.database_url)
    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2))
    else:
        _print_report(report)
    return 0 if report.healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
