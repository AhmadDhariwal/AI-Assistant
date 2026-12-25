"""Publishing the gateway to the private network. Stage 1 has no working implementation."""

from typing import Protocol

from ai_assistant.remote.host import WindowsService


class Serve(Protocol):
    publishes: bool

    def clear(self) -> bool:
        """Remove any leftover setting. True only when none is confirmed to remain."""

    def enable(self, port: int) -> None: ...

    def disable(self) -> bool:
        """True only when publishing is confirmed to be off."""


class DisabledServe:
    """Never publishes. If Tailscale is present, this version cannot confirm it is off."""

    publishes = False

    def clear(self) -> bool:
        return not WindowsService("Tailscale").installed()

    def enable(self, port: int) -> None:
        raise RuntimeError("Publishing is not part of Stage 1.")

    def disable(self) -> bool:
        return True  # Nothing was enabled by this version.
