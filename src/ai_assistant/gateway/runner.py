"""One gateway run: take the port, prove the block, connect, serve, and never restart."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread

from ai_assistant.gateway.client import CoreClient
from ai_assistant.gateway.probe import network_block
from ai_assistant.gateway.server import Server, load_page
from ai_assistant.remote.constants import (
    DONE_FIXES,
    ENABLED_STAGE,
    GATEWAY_PORT,
    HOLD_PORT_SECONDS,
)
from ai_assistant.remote.wire import WireError, loads

_OWNER = re.compile(r"S-1-5-21-\d+-\d+-\d+-\d+")


class Gateway:
    """Tests pass their own identity and probe here. The service entry point passes none."""

    def __init__(
        self,
        owner_sid: str,
        *,
        port: int = GATEWAY_PORT,
        stage: int = ENABLED_STAGE,
        fixes: frozenset[str] = DONE_FIXES,
        probes: Callable[[], tuple[str, str]] = network_block,
        hold: float = HOLD_PORT_SECONDS,
        web: Path | None = None,
    ) -> None:
        self._owner_sid, self._port, self._probes = owner_sid, port, probes
        self._stage, self._fixes, self._hold = stage, fixes, hold
        self._web = load_page(web or Path(__file__).with_name("web"))
        self._stop = Event()
        self._lost = Event()

    def stop(self) -> None:
        self._stop.set()
        self._lost.set()

    def run(self, pipe: str) -> None:
        client = CoreClient(self._lost.set)
        server = Server(client, self._port, stage=self._stage, fixes=self._fixes, page=self._web)
        try:
            client.connect(pipe, owner_sid=self._owner_sid, port=server.port, probes=self._probes())
            Thread(target=client.beat, name="beat", daemon=True).start()
            Thread(target=server.run, name="accept", daemon=True).start()
            self._lost.wait()
            # The core is gone. Refuse everything, but keep the port while publishing is removed.
            self._stop.wait(self._hold)
        finally:
            client.close()
            server.close()


def installed_owner(path: Path | None = None) -> str:
    """The owner's SID, written by setup into the folder that only administrators can change."""
    source = path or Path(__file__).resolve().parents[3] / "gateway.json"
    try:
        with source.open("rb") as stream:
            value = loads(stream.read(1024)).get("owner_sid")
    except (OSError, WireError, json.JSONDecodeError):
        value = None
    if not isinstance(value, str) or not _OWNER.fullmatch(value):
        raise RuntimeError("Gateway setup is incomplete.")
    return value
