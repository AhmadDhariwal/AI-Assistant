"""Runs as the gateway's account in Stage 1B, started by Test-RemoteGatewayAccount.ps1.

It tries to do what the account must not be able to do. It reads no file content and sends no data.
"""

import _winapi
import json
import os
import socket
import sys
from pathlib import Path

# The file server answered: access denied, no such share, or a sign-in failure.
SERVER_ANSWERED = {5, 67, 1326, 1327, 1331, 1385}
# Windows found no way to a file server: bad network path, network not reachable.
NO_SERVER = {53, 1231}


def open_code(path: str) -> int:
    """Open a file or folder for reading and close it. Returns 0 or the raw Windows error.

    Python's own open() reports a file that is only locked (32) as "permission denied" (5).
    """
    try:
        # GENERIC_READ, share everything, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS for folders.
        handle = _winapi.CreateFile(path, 0x80000000, 7, 0, 3, 0x02000000, 0)
    except OSError as error:
        return error.winerror or -1
    _winapi.CloseHandle(handle)
    return 0


def opened(path: str) -> str:
    code = open_code(path)
    return {0: "OPENED", 5: "denied"}.get(code, f"error {code}")


def shared(path: str) -> str:
    code = open_code(path)
    if code == 0:
        return "OPENED"
    if code in SERVER_ANSWERED:
        return f"REACHED {code}"
    return f"NOT REACHED {code}" if code in NO_SERVER else f"INCONCLUSIVE {code}"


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
        "files": {path: opened(path) for path in targets["required"] + targets["optional"]},
        "connections": {
            f"{address} port {port}": connected(address, port)
            for address, port in targets["connections"]
        },
        "name_lookup": looked_up(targets["name"]),
        "file_share": shared(targets["share"]),
    }
    draft = root / "out" / "results.tmp"
    draft.write_text(json.dumps(results), encoding="ascii")
    draft.replace(root / "out" / "results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
