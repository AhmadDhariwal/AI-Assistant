"""Own the loopback listener, signal readiness, and drain it before storage closes."""

import socket
import sys
from errno import EADDRINUSE
from os import getpid, read
from threading import Thread

import uvicorn

from ai_assistant.bootstrap import bootstrap
from ai_assistant.config import ConfigurationError
from ai_assistant.logging_setup import RedactedEventFormatter
from ai_assistant.storage.database import Database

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


def serve(*, shutdown_on_stdin: bool) -> int:
    try:
        with bootstrap() as settings:
            try:
                listener = _bind_listener(settings.app_host, settings.app_port)
            except OSError as error:
                occupied = error.errno in {EADDRINUSE, 10048}
                print("PORT_IN_USE" if occupied else "LISTENER_UNAVAILABLE", file=sys.stderr)
                return 1

            with listener, Database.for_settings(settings) as database:
                from ai_assistant.api.app import create_app

                server = _Server(
                    uvicorn.Config(
                        create_app(settings, database),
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
                if server.started:
                    return 0
    except ConfigurationError:
        print("INVALID_SERVER_CONFIGURATION", file=sys.stderr)
        return 1
    except (Exception, SystemExit):
        pass
    print("SERVER_STARTUP_OR_SHUTDOWN_FAILED", file=sys.stderr)
    return 1
