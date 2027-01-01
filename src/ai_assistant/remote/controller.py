"""Remote access on and off, in the fixed order of ADR-0017. Always off at start."""

import asyncio
import logging
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from re import fullmatch
from threading import Thread
from typing import Any, Literal

from ai_assistant.llm.adapters import load_provider_modules
from ai_assistant.remote import host
from ai_assistant.remote.authority import Authority
from ai_assistant.remote.clock import Period, awake
from ai_assistant.remote.confirmations import PhoneConfirmations
from ai_assistant.remote.constants import (
    DONE_FIXES,
    ENABLED_STAGE,
    GATEWAY_PORT,
    PERIOD_SECONDS,
    SERVICE_SID,
    SILENT_SECONDS,
)
from ai_assistant.remote.identity import (
    Confirmations,
    Device,
    Devices,
    NoConfirmations,
    NoDevices,
)
from ai_assistant.remote.link import HANDLERS, CoreLink, Handler, connect
from ai_assistant.remote.phones import (
    PairingRefused,
    PairingView,
    Phones,
    PhoneStoreError,
    PhoneView,
)
from ai_assistant.remote.serve import Serve, ServeError, TailscaleServe
from ai_assistant.remote.winpipe import Pipe, new_name
from ai_assistant.remote.wire import VERSION, Message, WireError
from ai_assistant.storage.database import Database
from ai_assistant.storage.records import AuditEntry
from ai_assistant.storage.repositories import TaskRecords

type State = Literal["not_installed", "off", "starting", "on", "stopping", "unavailable"]

CONNECT_SECONDS = 15.0
INSPECT_SECONDS = 30.0
_LOG = logging.getLogger("ai_assistant.remote")

_WARNINGS = {
    "SERVE_NOT_CONFIRMED": "Remote access is unavailable. The laptop cannot confirm the state of "
    "Tailscale Serve. Check that Tailscale is running.",
    "GATEWAY_NOT_STOPPED": "Remote access is unavailable. The gateway service did not stop.",
    "HOST_ERROR": "Remote access is unavailable. Windows did not answer a status check.",
    "GATEWAY_LOST": "The gateway stopped unexpectedly. Remote access was turned off.",
    "GATEWAY_SILENT": "The gateway stopped answering. Remote access was turned off.",
    "EXPIRED": "The 12-hour limit was reached. Remote access was turned off.",
    "NETWORK_BLOCK_MISSING": "Remote access was not turned on. The gateway's network block does "
    "not work.",
    "PORT_NOT_OWNED": "Remote access was not turned on. The gateway's port belongs to another "
    "program.",
    "START_FAILED": "Remote access was not turned on. The gateway did not start correctly.",
    "GATEWAY_OUTDATED": "Remote access was not turned on. The installed gateway is an older "
    "version. Update it with the setup script.",
    "PHONE_STORE_UNAVAILABLE": "Remote access is off. The file with the paired phone cannot be "
    "used. If this message stays, close Studio, delete the file that ends with .remote.db, and "
    "pair again.",
    "SERVE_FAILED": "Remote access was not turned on. Tailscale Serve did not start correctly.",
    "PUBLISHING_ENDED": "Tailscale Serve stopped unexpectedly. Remote access was turned off.",
    "NO_TAILSCALE": "Remote access was not turned on. Tailscale is not installed.",
    "TAILSCALE_NOT_CONNECTED": "Remote access is off. Tailscale is not connected.",
    "NO_CERTIFICATE": "Remote access is off. Tailscale has no HTTPS certificate for this laptop.",
    "WRONG_LAPTOP_NAME": "Remote access is off. This laptop's Tailscale name has changed. The "
    "phone's passkey works only with the original name.",
    "SHIELDS_UP": "Remote access is off. Tailscale blocks incoming connections (Shields Up).",
    "FUNNEL_FOUND": "Remote access is off. Tailscale Funnel was found. It would make this laptop "
    "public.",
    "EXIT_NODE_FOUND": "Remote access is off. A Tailscale exit node is in use.",
    "SUBNET_ROUTES_FOUND": "Remote access is off. Tailscale subnet routes are in use.",
    "USERSPACE_NETWORKING": "Remote access is off. Tailscale runs in userspace networking mode, "
    "which could expose other ports.",
    "TAILSCALE_SETTING_FOUND": "Remote access is off. A Tailscale setting changed that must stay "
    "off (DNS, SSH, web client, services or user).",
    "UNKNOWN_SERVE_FOUND": "Remote access is off. A Tailscale Serve setting that is not ours was "
    "found and removed. Find out what created it before you turn remote access on.",
}


class RemoteUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Status:
    state: State
    seconds_left: int
    ends_at: datetime | None
    published: bool
    warning: str | None
    phone: PhoneView | None = None
    pairing: PairingView | None = None
    streams: int = 0


class RemoteController:
    """One per core. Tests pass their own parts; ``production`` passes none."""

    def __init__(
        self,
        *,
        audit: Callable[[str, int], None],
        service: host.Service | None = None,
        serve: Serve | None = None,
        devices: Devices | None = None,
        phones: Phones | None = None,
        confirmations: Confirmations | None = None,
        handlers: Mapping[str, Handler] = HANDLERS,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
        port: int = GATEWAY_PORT,
        client_sid: str = SERVICE_SID,
        period: Callable[[], Period] = lambda: Period(PERIOD_SECONDS),
        probe_ok: Callable[[Message], bool] = lambda hello: hello["v4"] == hello["v6"] == "blocked",
        listeners: Callable[[int], list[tuple[str, int]]] = host.listeners,
        load: Callable[[], None] = lambda: None,
    ) -> None:
        self._audit_write = audit
        self._service: host.Service = service or host.WindowsService()
        self._serve: Serve = serve or TailscaleServe(port)
        self._phones = phones
        self._devices: Devices = devices or phones or NoDevices()
        if confirmations is not None:
            self._confirmations: Confirmations = confirmations
        elif phones is not None:
            self._confirmations = PhoneConfirmations(phones, audit, stage=stage, fixes=fixes)
        else:
            self._confirmations = NoConfirmations()
        confirm_handlers: Mapping[str, Handler] = (
            self._confirmations.handlers()
            if isinstance(self._confirmations, PhoneConfirmations)
            else {}
        )
        self._handlers = {
            **handlers,
            **(phones.handlers(self._left, stage=stage, fixes=fixes) if phones else {}),
            **confirm_handlers,
        }
        self._stage, self._fixes = stage, fixes
        self._port, self._client_sid, self._new_period = port, client_sid, period
        self._probe_ok, self._listeners, self._load = probe_ok, listeners, load
        self._state: State = "not_installed"
        self._warning: str | None = None
        self._lock = asyncio.Lock()
        self._pipe: Pipe | None = None
        self._link: CoreLink | None = None
        self._period: Period | None = None
        self._authority: Authority | None = None
        self._gateway_pid = 0
        self._abort = False
        self._closing = False
        self._published = False
        self._tasks: set[asyncio.Task[None]] = set()
        # Own threads, so that busy work elsewhere in the core cannot delay turning off.
        self._threads = ThreadPoolExecutor(4, "remote-control")

    # Public.

    def attach(self, handlers: Mapping[str, Handler]) -> None:
        """Attach operation handlers before remote access is turned on."""
        if self._link is not None or self._state in ("starting", "on", "stopping"):
            raise RemoteUnavailable("REMOTE_UNAVAILABLE")
        self._handlers = {**self._handlers, **handlers}

    @property
    def stage(self) -> int:
        return self._stage

    def session_live(self, name: str) -> bool:
        """Whether this is the name of the phone's sign-in that is valid now."""
        found = fullmatch(r"phone:([1-9][0-9]*):([1-9][0-9]*)", name)
        authority = self._authority
        return (
            found is not None
            and authority is not None
            and authority.signed_in(Device(int(found[1]), int(found[2])))
        )

    def on_session_end(self, action: Callable[[], None]) -> None:
        """Run the action after a sign-out, a removal and a turn-off, which never wait for it."""
        if self._phones is not None:
            self._phones.on_session_end(
                lambda: Thread(target=action, name="remote-ended", daemon=True).start()
            )

    async def start(self) -> None:
        """Core start: clear publishing, stop a leftover gateway, stay off."""
        async with self._lock:
            await self._prepare()

    async def status(self) -> Status:
        if self._state in ("not_installed", "off", "unavailable") and not self._lock.locked():
            async with self._lock:
                if self._state != "off" and self._link is None:
                    await self._prepare()  # Setup may have finished since the last look.
        phone, pairing, readable = None, None, True
        if self._phones is not None and self._state != "not_installed":
            try:
                phone = await self._call(self._phones.view)
                pairing = await self._call(self._phones.pairing)
            except PhoneStoreError:
                readable = False
        # From here on nothing waits, so the state and its reason always belong together.
        warning = self._warning
        if not readable:
            warning = warning or _WARNINGS["PHONE_STORE_UNAVAILABLE"]
        return Status(
            state=self._state,
            seconds_left=int(self._left()) if self._state == "on" else 0,
            ends_at=datetime.fromtimestamp(self._period.ends_at, UTC)
            if self._period is not None and self._state == "on"
            else None,
            published=self._published,
            warning=warning,
            phone=phone,
            pairing=pairing,
            streams=self._authority.streams if self._authority is not None else 0,
        )

    async def turn_on(self) -> None:
        await asyncio.shield(self._spawn(self._turn_on()))

    async def turn_off(self) -> None:
        self._interrupt()
        await asyncio.shield(self._spawn(self._turn_off("off")))

    async def start_pairing(self) -> tuple[str, int]:
        """The phone needs a working connection, so this is possible only while remote is on."""
        if self._phones is None or self._state != "on":
            raise PairingRefused("REMOTE_OFF")
        return await self._call(self._phones.start_pairing)

    async def decide_pairing(self, number: str, accept: bool) -> None:
        if self._phones is None or self._state != "on":
            raise PairingRefused("REMOTE_OFF")
        await self._call(self._phones.decide_pairing, number, accept)

    async def revoke_phone(self) -> None:
        """Works in every state. Open streams see it within half a second."""
        await self._call(self._devices.revoke_all)

    async def shutdown(self) -> None:
        self._closing = True
        self._interrupt()
        await self._turn_off("shutdown")
        if self._link is not None:
            # Publishing could not be confirmed off. The gateway keeps the port for 30 seconds.
            await self._link.close()
        if self._pipe is not None:
            self._pipe.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._threads.shutdown(wait=False, cancel_futures=True)
        if self._phones is not None:
            self._phones.close()

    # Internal.

    def _left(self) -> float:
        return self._period.left() if self._period is not None else 0.0

    async def _call[**P, T](self, action: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        return await asyncio.get_running_loop().run_in_executor(
            self._threads, partial(action, *args, **kwargs)
        )

    def _spawn(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _interrupt(self) -> None:
        """Turning off must not wait for a slow start."""
        if self._state == "starting":
            self._abort = True
            if self._pipe is not None:
                self._pipe.close()

    def _warn(self, code: str) -> None:
        self._warning = _WARNINGS[code]

    async def _audit(self, event: str, count: int = 0) -> None:
        try:
            await self._call(self._audit_write, event, count)
        except Exception:
            # Turning off must succeed even if the database cannot record it.
            _LOG.error("remote_audit_failed")

    async def _prepare(self) -> None:
        try:
            if not await self._call(self._service.installed):
                self._state = "not_installed"
                return
            self._state = "unavailable"
            found = await self._call(self._serve.clear)
            if found is not None:
                await self._audit("remote_serve_removed")
            if not await self._call(self._service.stop):
                self._warn("GATEWAY_NOT_STOPPED")
                return
        except ServeError as error:
            self._warn(error.code)
            return
        except OSError:
            self._state = "unavailable"
            self._warn("HOST_ERROR")
            return
        self._state = "off"
        self._warning = None
        if found is not None and found != "LEFTOVER_REMOVED":
            self._warn(found)

    async def _turn_on(self) -> None:
        async with self._lock:
            if self._state == "on":
                return
            if self._closing or self._link is not None:
                raise RemoteUnavailable("REMOTE_UNAVAILABLE")
            await self._prepare()
            if self._state != "off":
                raise RemoteUnavailable(
                    "REMOTE_NOT_INSTALLED"
                    if self._state == "not_installed"
                    else "REMOTE_UNAVAILABLE"
                )
            if self._warning is not None:
                # Something else had published a setting. The owner has to look before trying again.
                raise RemoteUnavailable("REMOTE_UNAVAILABLE")
            self._abort = False
            self._state = "starting"
            await self._audit("remote_start_requested")
            try:
                await self._bring_up()
            except Exception as error:
                code = "START_FAILED"
                if isinstance(error, RemoteUnavailable | ServeError):
                    code = error.code
                elif isinstance(error, PhoneStoreError):
                    code = "PHONE_STORE_UNAVAILABLE"
                # The gateway may have crashed after publishing began, which frees its port.
                await self._take_down(crashed=self._link is not None and self._link.closed)
                if self._state == "off" and not self._abort and self._warning is None:
                    self._warn(code)
                await self._audit("remote_start_failed")
                raise RemoteUnavailable(code) from None
            self._state = "on"
            await self._audit("remote_on")

    def _step(self) -> None:
        if self._abort:
            raise RemoteUnavailable("START_FAILED")

    async def _bring_up(self) -> None:
        # Before the first heartbeat: a slow import would later look like a core that hangs.
        await self._call(self._load)
        self._step()
        if self._phones is not None:
            await self._call(self._phones.open)
        name = new_name()
        self._pipe = await self._call(Pipe.server, name, client_sid=self._client_sid)
        self._step()
        await self._call(self._service.start, name)
        self._step()
        attach, hello = await self._call(
            connect,
            self._pipe,
            self._service.pid,
            client_sid=self._client_sid,
            timeout=CONNECT_SECONDS,
        )
        self._gateway_pid = await self._call(self._pipe.client_pid)
        if hello["v"] != VERSION:
            raise RemoteUnavailable("GATEWAY_OUTDATED")
        if hello["port"] != self._port or await self._call(self._listeners, self._port) != [
            ("127.0.0.1", self._gateway_pid)
        ]:
            raise RemoteUnavailable("PORT_NOT_OWNED")
        if not self._probe_ok(hello):
            raise RemoteUnavailable("NETWORK_BLOCK_MISSING")
        self._step()
        period = self._period = self._new_period()
        self._authority = Authority(
            self._devices,
            self._confirmations,
            period.left,
            stage=self._stage,
            fixes=self._fixes,
            # Fails closed: without a known login, no request matches.
            login=lambda: (self._serve.login or "") if self._serve.publishes else None,
        )
        link = self._link = CoreLink(
            attach, self._authority, period.left, self._lost, handlers=self._handlers
        )
        link.start()
        if self._serve.publishes:
            await self._call(self._serve.enable, self._port)
            self._published = True
        self._step()
        if link.closed:
            raise WireError("PIPE_CLOSED")
        self._spawn(self._watch(link, period))
        if self._published:
            self._spawn(self._inspect(link))

    def _serving(self, link: CoreLink) -> bool:
        return self._link is link and self._state in ("starting", "on")

    async def _watch(self, link: CoreLink, period: Period) -> None:
        while self._serving(link):
            await asyncio.sleep(0.25)
            if period.left() <= 0:
                self._spawn(self._turn_off("expired", link))
                return
            if link.silent_for() > SILENT_SECONDS:
                self._spawn(self._turn_off("silent", link))
                return
            if self._published and not self._serve.running():
                self._spawn(self._turn_off("publishing_ended", link))
                return

    async def _inspect(self, link: CoreLink) -> None:
        """Another program can change Tailscale while remote is on. Checked apart from the time
        limit, because a Tailscale command can be slow."""
        missed, checked = 0, awake()
        while self._serving(link):
            await asyncio.sleep(0.25)
            if awake() - checked < INSPECT_SECONDS:
                continue
            code = await self._call(self._serve.problem)
            checked = awake()
            # One missing answer can be a busy moment. Every definite answer counts at once.
            missed = missed + 1 if code == "SERVE_NOT_CONFIRMED" else 0
            if code is not None and missed != 1:
                self._spawn(self._turn_off("unsafe", link, code))
                return

    def _lost(self, reason: str) -> None:
        """The pipe closed. Never restarted; the owner must turn remote on again."""
        if self._state == "on" and self._link is not None and self._link.closed:
            self._spawn(self._turn_off("lost", self._link))

    async def _turn_off(
        self, reason: str, only: CoreLink | None = None, code: str | None = None
    ) -> None:
        async with self._lock:
            if only is not None and not self._serving(only):
                return  # Already turned off, or being turned off, for another reason.
            if self._link is None and self._pipe is None:
                return
            await self._take_down(crashed=reason == "lost")
            if self._state == "off" and self._warning is None:
                code = code or {
                    "expired": "EXPIRED",
                    "lost": "GATEWAY_LOST",
                    "silent": "GATEWAY_SILENT",
                    "publishing_ended": "PUBLISHING_ENDED",
                }.get(reason)
                if code is not None:
                    self._warn(code)
            await self._audit(f"remote_{reason}")

    async def _take_down(self, *, crashed: bool = False) -> None:
        """Refuse, end sessions, stop publishing, then stop the gateway. Each step continues."""
        self._state = "stopping"
        self._warning = None
        if self._authority is not None:
            self._authority.end()
        if self._link is not None:
            self._link.refuse()
        taken = await self._intruder() if crashed else None
        await self._quietly(self._devices.end_sessions)
        if isinstance(self._confirmations, PhoneConfirmations):
            await self._quietly(self._confirmations.clear)
        if self._serve.publishes:
            if not await self._quietly(self._serve.disable):
                # Keep the port, so no other program can appear at the published address.
                self._state = "unavailable"
                self._warn("SERVE_NOT_CONFIRMED")
                if crashed:
                    await self._report(taken or await self._intruder())
                return
            self._published = False
        if crashed:
            await self._report(taken or await self._intruder())
        if self._link is not None:
            await self._link.close()
        if self._pipe is not None:
            self._pipe.close()
        stopped = await self._quietly(self._service.stop)
        await self._quietly(self._devices.flush)
        if self._authority is not None and self._authority.refused:
            await self._audit("remote_requests_refused", self._authority.refused)
        self._link = self._pipe = self._period = self._authority = None
        if stopped:
            self._state = "off"
        else:
            self._state = "unavailable"
            self._warn("GATEWAY_NOT_STOPPED")

    async def _quietly(self, action: Callable[[], object]) -> bool:
        try:
            return await self._call(action) is not False
        except Exception:
            return False

    async def _intruder(self) -> str | None:
        """After a crash: which other program holds the gateway's port, if any."""
        try:
            for _, pid in await self._call(self._listeners, self._port):
                if pid != self._gateway_pid:
                    return f"{await self._call(host.program, pid)} (process {pid})"
        except OSError:
            return "a program that could not be identified"
        return None

    async def _report(self, taken: str | None) -> None:
        if taken is None:
            return
        removed = await self._quietly(self._devices.revoke_all)
        self._warning = (
            f"The gateway stopped and its port was taken by {taken}. Remote access is off"
            + (
                " and the phone was revoked."
                if removed
                else ". The phone could NOT be revoked yet. Studio keeps trying. If this message "
                "stays, close Studio and delete the file that ends with .remote.db."
            )
            + " On the phone, clear this site's data and pair again."
        )
        await self._audit("remote_port_taken")


# Owner, 2026-12-29 (ADR-0017): Stage 5 is only for the phone test, in its disposable environment.
# While the decision about real API keys (ADR-0011) is open, the ordinary Studio works at most at
# Stage 4, with or without keys, whatever ENABLED_STAGE says. Ending this lock is a reviewed code
# change. No setting, environment variable, argument or request reads or changes it.
STAGE_5_LOCKED = True
LOCKED_STAGE = 4


def production(database: Database) -> RemoteController | None:
    """The only constructor used outside tests. It accepts no identity, stage or port.

    A core without a database file is a test. It must never change the real gateway or Tailscale.
    """
    if database.path is None:
        return None

    def audit(event: str, count: int) -> None:
        entry = AuditEntry(
            actor="owner",
            event_code=event,
            evidence_refs=(f"count:{count}",) if count else (),
            occurred_at=datetime.now(UTC),
        )
        database.write(lambda connection: TaskRecords(connection).append_audit(entry))

    return RemoteController(
        audit=audit,
        phones=Phones(database.path, audit),
        load=load_provider_modules,
        stage=min(ENABLED_STAGE, LOCKED_STAGE) if STAGE_5_LOCKED else ENABLED_STAGE,
    )
