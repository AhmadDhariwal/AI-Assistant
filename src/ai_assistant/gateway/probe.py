"""Prove that the network block works: the gateway must be unable to reach the core's port."""

import socket

from ai_assistant.remote.constants import CORE_PORT

_BLOCKED, _REFUSED = 10013, 10061


def probe(family: socket.AddressFamily, address: str, port: int = CORE_PORT) -> str:
    """Only "blocked" is a pass. A refusal by a closed port proves nothing."""
    with socket.socket(family, socket.SOCK_STREAM) as attempt:
        attempt.settimeout(2)
        try:
            attempt.connect((address, port))
        except OSError as error:
            return {_BLOCKED: "blocked", _REFUSED: "refused"}.get(error.errno or 0, "error")
        return "open"


def network_block() -> tuple[str, str]:
    return probe(socket.AF_INET, "127.0.0.1"), probe(socket.AF_INET6, "::1")
