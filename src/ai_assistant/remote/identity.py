"""Interfaces for the phone's device, session and confirmation. phones.py has the real device."""

from collections.abc import Mapping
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
    session: int = 0  # Which sign-in. A stream ends with the sign-in that opened it.


@dataclass(frozen=True, slots=True)
class Claim:
    """The exact request that a fresh confirmation must have been given for."""

    device: Device
    operation: str
    covered_by: str | None
    params: dict[str, object] = field(repr=False)
    body: dict[str, object] | None = field(repr=False)


class Devices(Protocol):
    def authenticate(self, call: Call, *, stop_only: bool, signed: bool) -> Device | None:
        """Check the session, and for ``signed`` the device key and replay.

        ``stop_only`` accepts the device key alone.
        """

    def active(self, device: Device) -> bool: ...
    def end_sessions(self) -> None:
        """In memory only, so it can never delay turning off."""

    def flush(self) -> None:
        """Move the failure counts to the audit log."""

    def revoke_all(self) -> None: ...


class Confirmations(Protocol):
    def redeem(self, token: str, claim: Claim) -> bool:
        """Use a confirmation once. False if expired, used, or given for something else."""

    def settle(self, token: str, claim: Claim, result: Mapping[str, object] | None) -> None:
        """What the confirmed step really gave, or None if it failed."""


class NoDevices:
    """No phone exists, so nothing can sign in."""

    def authenticate(self, call: Call, *, stop_only: bool, signed: bool) -> Device | None:
        return None

    def active(self, device: Device) -> bool:
        return False

    def end_sessions(self) -> None:
        return None

    def flush(self) -> None:
        return None

    def revoke_all(self) -> None:
        return None


class NoConfirmations:
    def redeem(self, token: str, claim: Claim) -> bool:
        return False

    def settle(self, token: str, claim: Claim, result: Mapping[str, object] | None) -> None:
        return None
