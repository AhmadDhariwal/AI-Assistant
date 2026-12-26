"""Publishing the gateway to the private network with foreground Tailscale Serve (ADR-0017).

Never background mode, never Funnel, and only HTTPS 443 to the gateway's own port. Tailscale drops
a foreground setting when its command ends, and Windows ends that command when the core ends.
"""

import asyncio
import ctypes
import json
import msvcrt
import os
import subprocess
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from pathlib import Path
from threading import RLock
from time import monotonic, sleep
from typing import Any, Protocol

from ai_assistant.remote.authenticode import signed_by
from ai_assistant.remote.constants import PHONE_HOST
from ai_assistant.remote.host import Service, WindowsService
from ai_assistant.runtime.windows_job import WindowsJob

PROGRAM = Path(r"C:\Program Files\Tailscale\tailscale.exe")
COMMAND_SECONDS = 5.0
ENABLE_SECONDS = 15.0
GONE_SECONDS = 1.0
_MAX_OUTPUT = 8 * 1024 * 1024
_NO_WINDOW = 0x08000000


def _windows() -> str:
    """The Windows folder, from Windows itself."""
    text = ctypes.create_unicode_buffer(260)
    if not 0 < ctypes.WinDLL("kernel32").GetWindowsDirectoryW(text, len(text)) < len(text):
        raise OSError("The Windows folder is unknown.")
    return text.value


class ServeError(Exception):
    """A fixed reason that the laptop can show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Serve(Protocol):
    publishes: bool

    @property
    def login(self) -> str | None:
        """The Tailscale user that every request from the phone must carry."""

    def clear(self) -> str | None:
        """Remove any setting and confirm that none remains.

        Returns None if there was none, LEFTOVER_REMOVED for one of ours, or the reason that a
        setting made by something else was found. Raises ServeError if it cannot be confirmed.
        """

    def enable(self, port: int) -> None: ...

    def running(self) -> bool:
        """Cheap: whether the publishing command still runs."""

    def problem(self) -> str | None:
        """Thorough: why publishing must stop now, or None."""

    def disable(self) -> bool:
        """True only when publishing is confirmed to be off."""


def expected(port: int) -> dict[str, object]:
    """The one accepted setting."""
    return {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {f"{PHONE_HOST}:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}},
    }


def _filled(config: object) -> dict[str, Any]:
    """The setting without empty parts. Tailscale writes ``{}`` or ``null`` when there is none."""
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ServeError("SERVE_NOT_CONFIRMED")
    return {name: value for name, value in config.items() if value not in (None, {}, [], False)}


def _funnel(config: dict[str, Any]) -> bool:
    inner = config.get("Foreground")
    return bool(config.get("AllowFunnel")) or (
        isinstance(inner, dict) and any(_funnel(_filled(item)) for item in inner.values())
    )


def _ours(config: dict[str, Any], port: int) -> bool:
    """Whether every part is the accepted setting, in the foreground or left in the background."""
    rest = dict(config)
    inner = rest.pop("Foreground", {})
    return (
        isinstance(inner, dict)
        and all(_filled(item) == expected(port) for item in inner.values())
        and rest in ({}, expected(port))
    )


def _empty(value: object) -> bool:
    return value is None or value == []


class TailscaleServe:
    """Tests replace the program with one that imitates Tailscale. Production passes nothing."""

    publishes = True

    def __init__(
        self,
        port: int,
        *,
        program: Path = PROGRAM,
        prefix: tuple[str, ...] = (),
        trust: Callable[[Path], AbstractContextManager[None]] = (
            lambda path: signed_by(path, "Tailscale Inc.")
        ),
        service: Service | None = None,
    ) -> None:
        self._port, self._program, self._prefix, self._trust = port, program, prefix, trust
        self._service: Service = service or WindowsService("Tailscale")
        self._lock = RLock()
        self._job: WindowsJob | None = None
        self._held = ExitStack()  # Keeps the checked program unchanged while publishing is on.
        self._login: str | None = None

    @property
    def login(self) -> str | None:
        return self._login

    # Commands. Fixed program, fixed arguments, no inherited environment.

    def _run(self, *arguments: str) -> bytes:
        try:
            with ExitStack() as stack:
                if self._job is None:
                    stack.enter_context(self._trust(self._program))
                result = subprocess.run(
                    [str(self._program), *self._prefix, *arguments],
                    env={"SystemRoot": _windows()},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=COMMAND_SECONDS,
                    creationflags=_NO_WINDOW,
                    check=False,
                )
        except (OSError, subprocess.SubprocessError):
            raise ServeError("SERVE_NOT_CONFIRMED") from None
        if result.returncode or len(result.stdout) > _MAX_OUTPUT:
            raise ServeError("SERVE_NOT_CONFIRMED")
        return result.stdout

    def _json(self, *arguments: str) -> Any:
        try:
            return json.loads(self._run(*arguments))
        except ValueError:
            raise ServeError("SERVE_NOT_CONFIRMED") from None

    def _config(self) -> dict[str, Any]:
        return _filled(self._json("serve", "status", "--json"))

    def _absent(self) -> bool:
        return not self._service.installed() and not self._program.exists()

    # Checks.

    def _examine(self) -> str:
        """Refuse every Tailscale setting that would reach further. Returns the login name."""
        status, prefs = self._json("status", "--json"), self._json("debug", "prefs")
        try:
            me = status["Self"]
            abilities = [*(me.get("CapMap") or {}), *(me.get("Capabilities") or [])]
            checks = (
                (status["BackendState"] == "Running", "TAILSCALE_NOT_CONNECTED"),
                (status["TUN"] is True, "USERSPACE_NETWORKING"),
                (me["DNSName"] == PHONE_HOST + ".", "WRONG_LAPTOP_NAME"),
                (PHONE_HOST in (status.get("CertDomains") or []), "NO_CERTIFICATE"),
                (
                    not any(name.rsplit("/", 1)[-1].startswith("funnel") for name in abilities),
                    "FUNNEL_FOUND",
                ),
                (
                    prefs["ExitNodeID"] == ""
                    and prefs["ExitNodeIP"] == ""
                    and status.get("ExitNodeStatus") is None,
                    "EXIT_NODE_FOUND",
                ),
                (
                    _empty(prefs["AdvertiseRoutes"])
                    and prefs["RouteAll"] is False
                    and prefs["AppConnector"]["Advertise"] is False,
                    "SUBNET_ROUTES_FOUND",
                ),
                (
                    prefs["CorpDNS"] is False
                    and prefs["RunSSH"] is False
                    and prefs["RunWebClient"] is False
                    and _empty(prefs["AdvertiseServices"]),
                    "TAILSCALE_SETTING_FOUND",
                ),
                (prefs["ShieldsUp"] is False, "SHIELDS_UP"),
            )
            login = status["User"][str(me["UserID"])]["LoginName"]
        except (KeyError, TypeError, AttributeError):
            # Tailscale changed its output. Nothing unknown is accepted.
            raise ServeError("SERVE_NOT_CONFIRMED") from None
        for passed, code in checks:
            if not passed:
                raise ServeError(code)
        if not isinstance(login, str) or not login:
            raise ServeError("SERVE_NOT_CONFIRMED")
        return login

    def _live(self) -> bool:
        config = self._config()
        inner = config.pop("Foreground", None)
        return (
            not config
            and isinstance(inner, dict)
            and len(inner) == 1
            and all(_filled(item) == expected(self._port) for item in inner.values())
        )

    # The order of these calls is decided by the controller.

    def clear(self) -> str | None:
        with self._lock:
            if self._absent():
                return None
            config = self._config()
            if not config:
                return None
            found = (
                "FUNNEL_FOUND"
                if _funnel(config)
                else "LEFTOVER_REMOVED"
                if _ours(config, self._port)
                else "UNKNOWN_SERVE_FOUND"
            )
            self._run("serve", "reset")
            if not self._gone():
                raise ServeError("SERVE_NOT_CONFIRMED")
            return found

    def enable(self, port: int) -> None:
        with self._lock:
            if port != self._port or self._job is not None:
                raise ServeError("SERVE_FAILED")
            if self._absent():
                raise ServeError("NO_TAILSCALE")
            self._login = self._examine()
            config = self._config()
            if config:
                raise ServeError("FUNNEL_FOUND" if _funnel(config) else "UNKNOWN_SERVE_FOUND")
            try:
                self._held.enter_context(self._trust(self._program))
                self._job = self._start()
            except OSError:
                self._held.close()
                raise ServeError("SERVE_FAILED") from None
            deadline = monotonic() + ENABLE_SECONDS
            while not self._live():
                if not self.running() or monotonic() > deadline:
                    raise ServeError("SERVE_FAILED")
                sleep(0.1)

    def _start(self) -> WindowsJob:
        with open(os.devnull, "r+b") as nothing:
            os.set_inheritable(nothing.fileno(), True)
            stream = msvcrt.get_osfhandle(nothing.fileno())
            return WindowsJob(
                self._program,
                (*self._prefix, "serve", "--https=443", f"http://127.0.0.1:{self._port}"),
                self._program.parent,
                streams=(stream, stream, stream),
            )

    def running(self) -> bool:
        job = self._job
        return job is not None and job.running()

    def problem(self) -> str | None:
        with self._lock:
            try:
                if self._examine() != self._login:
                    return "TAILSCALE_SETTING_FOUND"
                return None if self._live() else "UNKNOWN_SERVE_FOUND"
            except ServeError as error:
                return error.code

    def disable(self) -> bool:
        # The command is ended before the lock is taken, so a slow check cannot delay it.
        job = self._job
        if job is not None:
            try:
                job.terminate_sync()
            except OSError:
                pass  # cleanup below tries again.
        with self._lock:
            if self._job is not None:
                try:
                    asyncio.run(self._job.cleanup())
                except OSError:
                    pass
                self._job = None
                self._held.close()
            self._login = None
            if self._absent():
                return True
            try:
                if self._gone():
                    return True
                self._run("serve", "reset")
                return self._gone()
            except ServeError:
                return False

    def _gone(self) -> bool:
        deadline = monotonic() + GONE_SECONDS
        while self._config():
            if monotonic() > deadline:
                return False
            sleep(0.05)
        return True
