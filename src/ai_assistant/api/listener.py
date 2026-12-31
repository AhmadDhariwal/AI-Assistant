"""Own the loopback listener, signal readiness, and drain it before storage closes."""

import socket
import sys
from contextlib import AbstractContextManager, ExitStack
from errno import EADDRINUSE
from os import getenv, getpid, read
from pathlib import Path
from threading import Thread
from typing import Literal

import uvicorn

from ai_assistant.bootstrap import bootstrap
from ai_assistant.config import (
    ConfigurationError,
    Settings,
    load_hybrid_settings,
    load_live_chat_settings,
    load_local_direct_settings,
    load_local_ollama_settings,
    resolve_project_root,
)
from ai_assistant.llm.profiles import (
    DIRECT_EVAL_PROFILE_KEYS,
    QUALIFIED_LOCAL_CHAT_KEYS,
    get_direct_chat_profile,
    get_local_chat_profile,
)
from ai_assistant.logging_setup import RedactedEventFormatter, bootstrap_logger
from ai_assistant.storage.database import (
    Database,
    DatabaseError,
    open_durable_live_ledger,
    open_project_database,
)
from ai_assistant.storage.ownership import StorageBoundaryError

_LOG_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"safe": {"()": RedactedEventFormatter}},
    "handlers": {
        "safe": {
            "class": "logging.StreamHandler",
            "formatter": "safe",
            "stream": "ext://sys.stderr",
        }
    },
    "loggers": {
        name: {"handlers": ["safe"], "propagate": False}
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access")
    },
}


class _Server(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit:
            print(f"server_ready {getpid()}", flush=True)

    def stop_on_stdin(self) -> None:
        """The launcher closes its private pipe to request graceful shutdown."""
        try:
            read(sys.stdin.fileno(), 1)
        except OSError:
            pass
        finally:
            self.should_exit = True


def _bind_listener(host: str, port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            listener.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        listener.bind((host, port))
    except BaseException:
        listener.close()
        raise
    return listener


def _run_server(
    settings: Settings,
    database: Database,
    listener: socket.socket,
    *,
    shutdown_on_stdin: bool,
    native_voice: bool = False,
    synthetic_voice: bool = False,
    direct_worker: Path | None = None,
    direct_production: bool = False,
    angular_dist_dir: Path | None = None,
) -> int:
    from ai_assistant.api.app import create_app
    from ai_assistant.computer.windows import production as production_computer
    from ai_assistant.llm.direct_admission import DirectRuntime, ProductionDirectRuntime
    from ai_assistant.llm.direct_eval import DirectRuntimeBridge
    from ai_assistant.llm.runtime_admission import production_admission
    from ai_assistant.remote.controller import production as production_remote
    from ai_assistant.voice.synthetic import SyntheticVoice

    workspace_root: Path | None = None
    if database.path is not None and database.path.parent.name.lower() == "data":
        workspace_root = database.path.parent.parent / "workspace"
    direct_runtime: DirectRuntime | None = (
        ProductionDirectRuntime()
        if direct_production
        else DirectRuntimeBridge(direct_worker)
        if direct_worker is not None
        else None
    )
    server = _Server(
        uvicorn.Config(
            create_app(
                settings,
                database,
                local_admission=production_admission(),
                direct_runtime=direct_runtime,
                native_voice_requested=native_voice,
                voice_fixture=SyntheticVoice() if synthetic_voice else None,
                workspace_root=workspace_root,
                angular_dist_dir=angular_dist_dir,
                # Only the process that owns port 8000 may control the gateway service.
                remote=production_remote(database),
                # And only this process may ask Windows to do something (ADR-0018).
                computer=production_computer(settings, database.path),
            ),
            host=settings.app_host,
            port=settings.app_port,
            workers=1,
            lifespan="on",
            log_config=_LOG_CONFIG,
            access_log=False,
            log_level="warning",
            proxy_headers=False,
            server_header=False,
            ws="none",
            limit_concurrency=32,
            timeout_graceful_shutdown=5,
        )
    )
    if shutdown_on_stdin:
        Thread(target=server.stop_on_stdin, name="listener-stop", daemon=True).start()
    server.run(sockets=[listener])
    return 0 if server.started else 1


def _safe_diagnostic(text: str) -> str:
    """Flatten, bound, and redact accidental secret patterns from startup error diagnostics."""
    import re

    clean = " ".join(text.split())
    clean = re.sub(r"\b(?:sk-|tvly-|AIza)[A-Za-z0-9_-]{8,}\b", "<REDACTED>", clean)
    allowed_names = {name.upper() for name in Settings.model_fields}

    def _redact_long(match: re.Match[str]) -> str:
        token = match.group(0)
        return token if token in allowed_names else "<REDACTED>"

    clean = re.sub(r"\b[A-Za-z0-9_-]{32,}\b", _redact_long, clean)
    return clean[:240]


def serve(
    *,
    shutdown_on_stdin: bool,
    live_chat: bool = False,
    local_ollama: bool = False,
    local_direct: bool = False,
    direct_worker: Path | None = None,
    direct_production: bool = False,
    unified_chat: bool = False,
    hybrid: bool = False,
    env_file: Path | None = None,
    project_root: str | Path | None = None,
    database_url: str | None = None,
    ui_frontend: Literal["legacy", "angular"] | None = None,
    native_voice: bool = False,
    synthetic_voice: bool = False,
) -> int:
    try:
        with ExitStack() as resources:
            if (
                sum((live_chat, local_ollama, local_direct, unified_chat)) > 1
                or (native_voice and synthetic_voice)
                or (direct_production and direct_worker is not None)
                or (
                    hybrid
                    and (
                        not unified_chat
                        or live_chat
                        or local_ollama
                        or local_direct
                        or env_file is None
                    )
                )
            ):
                raise ConfigurationError("Conflicting chat runtime modes.")
            if project_root is not None:
                project_root = resolve_project_root(project_root)
            offline_unified = (
                unified_chat
                and (direct_worker is not None or direct_production)
                and env_file is None
            )
            if live_chat or (unified_chat and not offline_unified):
                if env_file is None or project_root is None:
                    raise ConfigurationError("Live chat requires --env-file and --project-root.")
                settings = (
                    load_hybrid_settings(
                        env_file,
                        database_url=database_url or "sqlite:///./data/assistant.db",
                        local_api_token=getenv("LOCAL_API_TOKEN"),
                        ui_frontend=ui_frontend,
                    )
                    if hybrid
                    else load_live_chat_settings(
                        env_file,
                        database_url=database_url
                        if database_url is not None
                        else "sqlite:///./data/assistant.db",
                        local_api_token=getenv("LOCAL_API_TOKEN"),
                        unified_chat=unified_chat,
                        ui_frontend=ui_frontend,
                    )
                )
                logger = resources.enter_context(bootstrap_logger(settings.app_log_level))
                logger.info("configuration_validated")
                resources.callback(logger.info, "shutdown")
                db_context: AbstractContextManager[Database] = open_durable_live_ledger(
                    settings, project_root=project_root
                )
            elif local_direct or offline_unified:
                if (direct_worker is None and not direct_production) or project_root is None:
                    raise ConfigurationError(
                        "Direct local runtime requires --direct-worker or --direct-production "
                        "and --project-root."
                    )
                default_direct = get_direct_chat_profile(DIRECT_EVAL_PROFILE_KEYS[0]).profile
                settings = load_local_direct_settings(
                    profile=default_direct,
                    unified_chat=offline_unified,
                    database_url=database_url
                    if database_url is not None
                    else "sqlite:///./data/assistant.db",
                    local_api_token=getenv("LOCAL_API_TOKEN"),
                    ui_frontend=ui_frontend,
                )
                logger = resources.enter_context(bootstrap_logger(settings.app_log_level))
                logger.info("configuration_validated")
                resources.callback(logger.info, "shutdown")
                db_context = open_project_database(settings, project_root=project_root)
            elif local_ollama:
                default_local = get_local_chat_profile(QUALIFIED_LOCAL_CHAT_KEYS[0]).profile
                settings = load_local_ollama_settings(
                    profile=default_local,
                    database_url=database_url
                    if database_url is not None
                    else "sqlite:///./data/assistant.db",
                    local_api_token=getenv("LOCAL_API_TOKEN"),
                    ui_frontend=ui_frontend,
                )
                logger = resources.enter_context(bootstrap_logger(settings.app_log_level))
                logger.info("configuration_validated")
                resources.callback(logger.info, "shutdown")
                db_context = open_project_database(settings, project_root=project_root)
            else:
                settings = resources.enter_context(
                    bootstrap(database_url=database_url, ui_frontend=ui_frontend)
                )
                db_context = Database.for_settings(settings, project_root=project_root)

            angular_dist_dir = (
                Path(project_root) / "frontend" / "dist" / "ai-assistant" / "browser"
                if project_root is not None
                else None
            )

            try:
                listener = _bind_listener(settings.app_host, settings.app_port)
            except OSError as error:
                occupied = error.errno in {EADDRINUSE, 10048}
                print("PORT_IN_USE" if occupied else "LISTENER_UNAVAILABLE", file=sys.stderr)
                return 1

            with listener, db_context as database:
                if (local_direct or unified_chat) and (
                    direct_worker is not None or direct_production
                ):
                    code = _run_server(
                        settings,
                        database,
                        listener,
                        shutdown_on_stdin=shutdown_on_stdin,
                        native_voice=native_voice,
                        synthetic_voice=synthetic_voice,
                        direct_worker=direct_worker,
                        direct_production=direct_production,
                        angular_dist_dir=angular_dist_dir,
                    )
                elif native_voice:
                    code = _run_server(
                        settings,
                        database,
                        listener,
                        shutdown_on_stdin=shutdown_on_stdin,
                        native_voice=True,
                        angular_dist_dir=angular_dist_dir,
                    )
                elif synthetic_voice:
                    code = _run_server(
                        settings,
                        database,
                        listener,
                        shutdown_on_stdin=shutdown_on_stdin,
                        synthetic_voice=True,
                        angular_dist_dir=angular_dist_dir,
                    )
                else:
                    code = _run_server(
                        settings,
                        database,
                        listener,
                        shutdown_on_stdin=shutdown_on_stdin,
                        angular_dist_dir=angular_dist_dir,
                    )
                if code == 0:
                    return 0
    except ConfigurationError as error:
        print("INVALID_SERVER_CONFIGURATION", file=sys.stderr)
        detail = _safe_diagnostic(str(error))
        if detail:
            print(f"CONFIG_DETAIL: {detail}", file=sys.stderr)
        return 1
    except (StorageBoundaryError, DatabaseError) as error:
        print("STORAGE_SECURITY_FAILED", file=sys.stderr)
        detail = _safe_diagnostic(str(error))
        if detail:
            print(f"STORAGE_DETAIL: {detail}", file=sys.stderr)
        return 1
    except (Exception, SystemExit):
        pass
    print("SERVER_STARTUP_OR_SHUTDOWN_FAILED", file=sys.stderr)
    return 1
