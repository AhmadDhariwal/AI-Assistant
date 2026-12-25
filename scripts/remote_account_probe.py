"""Runs as the gateway's account in Stage 1B, started by Test-RemoteGatewayAccount.ps1.

It tries to do what the account must not be able to do. It reads no file content and sends no data.
"""

import json
import os
import socket
import sys
from pathlib import Path


def opened(path: str) -> str:
    try:
        if os.path.isdir(path):
            os.listdir(path)
        else:
            os.close(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)))
        return "OPENED"
    except PermissionError:
        return "denied"
    except OSError as error:
        return f"error {error.winerror or error.errno}"


def connected(address: str, port: int) -> str:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        try:
            client.connect((address, port))
            return "CONNECTED"
        except TimeoutError:
            return "error timeout"
        except OSError as error:
            return "blocked" if error.winerror == 10013 else f"error {error.winerror}"


def looked_up(name: str) -> str:
    try:
        socket.getaddrinfo(name, 443)
        return "ANSWERED"
    except OSError as error:
        return f"error {error.errno}"


def main() -> int:
    root = Path(sys.argv[1])
    targets = json.loads((root / "targets.json").read_text(encoding="utf-8-sig"))
    results = {
        "account": os.popen("whoami /user /fo csv /nh").read().strip(),
        "files": {path: opened(path) for path in targets["files"]},
        "connections": {
            f"{address} port {port}": connected(address, port)
            for address, port in targets["connections"]
        },
        "name_lookup": looked_up(targets["name"]),
        "file_share": opened(targets["share"]),
    }
    draft = root / "out" / "results.tmp"
    draft.write_text(json.dumps(results), encoding="ascii")
    draft.replace(root / "out" / "results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
