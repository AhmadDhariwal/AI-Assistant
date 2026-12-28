"""The core's own decision for every remote request. The gateway's checks are never trusted."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from threading import Lock

from ai_assistant.remote.clock import awake
from ai_assistant.remote.constants import (
    DONE_FIXES,
    ENABLED_STAGE,
    MAX_STREAMS,
    READS_PER_MINUTE,
    STOPS_PER_MINUTE,
    WRITES_PER_MINUTE,
)
from ai_assistant.remote.identity import Call, Claim, Confirmations, Device, Devices
from ai_assistant.remote.limits import Window
from ai_assistant.remote.permissions import (
    EMERGENCY_STOP,
    STATUS,
    Operation,
    Refused,
    check,
    core_body,
    find,
    needs_confirmation,
)


def _always() -> bool:
    return True


def _nothing(_: Mapping[str, object] | None) -> None:
    return None


@dataclass(frozen=True, slots=True)
class Admitted:
    operation: Operation
    device: Device | None
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)
    key: str | None = field(default=None, repr=False)
    credentials: dict[str, str] = field(default_factory=dict, repr=False)
    # Asked again directly before a write takes effect: it may have waited since it was admitted.
    still: Callable[[], bool] = field(default=_always, repr=False, compare=False)
    # Called with the real result of a confirmed step, or None. It can cover one further step.
    settle: Callable[[Mapping[str, object] | None], None] = field(
        default=_nothing, repr=False, compare=False
    )


class Authority:
    def __init__(
        self,
        devices: Devices,
        confirmations: Confirmations,
        left: Callable[[], float],
        *,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
        clock: Callable[[], float] = awake,
        login: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._devices, self._confirmations, self._left = devices, confirmations, left
        self._stage, self._fixes, self._clock, self._login = stage, fixes, clock, login
        self._windows: dict[tuple[int, str], Window] = {}
        self._streams: dict[int, int] = {}
        self._lock = Lock()
        self._ended = False
        self.refused = 0

    def admit(self, call: Call) -> Admitted:
        try:
            admitted = self._admit(call)
        except Refused:
            with self._lock:
                self.refused += 1
            raise
        return replace(admitted, still=lambda: self.still(admitted))

    def _admit(self, call: Call) -> Admitted:
        left = self._left()
        if self._ended or left <= 0:
            raise Refused(503, "REMOTE_OFF")
        # An extra check only: a local program can forge this name. It never replaces sign-in.
        login = self._login()
        if login is not None and call.credentials.get("login") != login:
            raise Refused(403, "WRONG_TAILNET_USER")
        operation = find(call.operation, stage=self._stage, fixes=self._fixes)
        check(operation, call.params, call.body, call.key)
        if operation is STATUS:
            return Admitted(operation, None, call.params, call.body)
        if operation.open:
            # Own allowance per operation, so failed sign-ins use up nothing else.
            limit = READS_PER_MINUTE if operation.read else WRITES_PER_MINUTE
            if not self._window(0, operation.name, limit).take():
                raise Refused(429, "RATE_LIMITED")
            return Admitted(operation, None, call.params, call.body, call.key, call.credentials)
        stop = operation.name == EMERGENCY_STOP
        device = self._devices.authenticate(call, stop_only=stop, signed=stop or operation.signed)
        if device is None or not self._devices.active(device):
            raise Refused(401, "UNAUTHORIZED")
        kind, limit = (
            ("stop", STOPS_PER_MINUTE)
            if stop
            else ("read", READS_PER_MINUTE)
            if operation.read
            else ("write", WRITES_PER_MINUTE)
        )
        if not self._window(device.id, kind, limit).take():
            raise Refused(429, "RATE_LIMITED")
        if operation.max_run > left:
            raise Refused(409, "NOT_ENOUGH_TIME_LEFT")
        # Last, so that a request refused for another reason does not use up the confirmation.
        settle = _nothing
        if needs_confirmation(operation, call.body):
            claim = Claim(device, operation.name, operation.covered_by, call.params, call.body)
            token = call.credentials.get("confirmation")
            if token is None or not self._confirmations.redeem(token, claim):
                raise Refused(403, "CONFIRMATION_REQUIRED")
            settle = partial(self._confirmations.settle, token, claim)
        return Admitted(
            operation,
            device,
            call.params,
            core_body(operation, call.body),
            call.key,
            settle=settle,
        )

    def _window(self, device: int, kind: str, limit: int) -> Window:
        with self._lock:
            return self._windows.setdefault((device, kind), Window(limit, self._clock))

    def still(self, admitted: Admitted) -> bool:
        """Checked again before a reply leaves and repeatedly while a stream is open."""
        return self._serving() and (
            admitted.device is None or self._devices.active(admitted.device)
        )

    def _serving(self) -> bool:
        return not self._ended and self._left() > 0

    def signed_in(self, device: Device) -> bool:
        return device.session > 0 and self._serving() and self._devices.active(device)

    def end(self) -> None:
        """Remote access is being turned off. This counts at once, also for requests that wait."""
        self._ended = True

    @property
    def streams(self) -> int:
        with self._lock:
            return sum(self._streams.values())

    def open_stream(self, admitted: Admitted) -> None:
        key = 0 if admitted.device is None else admitted.device.id
        with self._lock:
            if self._streams.get(key, 0) >= MAX_STREAMS:
                raise Refused(429, "TOO_MANY_STREAMS")
            self._streams[key] = self._streams.get(key, 0) + 1

    def close_stream(self, admitted: Admitted) -> None:
        key = 0 if admitted.device is None else admitted.device.id
        with self._lock:
            self._streams[key] -= 1
