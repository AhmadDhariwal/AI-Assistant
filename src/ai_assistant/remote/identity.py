"""Interfaces for the phone's device, session and confirmation. Stage 2 adds the real ones."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Call:
    """One request from the gateway. Every field is untrusted."""

    operation: str
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)
    credentials: dict[str, str] = field(repr=False)
    key: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Device:
    id: int


@dataclass(frozen=True, slots=True)
class Claim:
    """The exact request that a fresh confirmation must have been given for."""

    device: Device
    operation: str
    covered_by: str | None
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)


class Devices(Protocol):
    def authenticate(self, call: Call, *, stop_only: bool) -> Device | None:
        """Check session, device key and replay. ``stop_only`` accepts the device key alone."""

    def active(self, device: Device) -> bool: ...
    def end_sessions(self) -> None: ...
    def revoke_all(self) -> None: ...


class Confirmations(Protocol):
    def redeem(self, token: str, claim: Claim) -> bool:
        """Use a confirmation once. False if expired, used, or given for something else."""


class NoDevices:
    """Production in Stage 1: no phone exists, so nothing can sign in."""

    def authenticate(self, call: Call, *, stop_only: bool) -> Device | None:
        return None

    def active(self, device: Device) -> bool:
        return False

    def end_sessions(self) -> None:
        return None

    def revoke_all(self) -> None:
        return None


class NoConfirmations:
    def redeem(self, token: str, claim: Claim) -> bool:
        return False
