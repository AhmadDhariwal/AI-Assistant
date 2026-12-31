"""Imitates the few Tailscale commands that Studio uses, as real processes with a state folder.

It follows v1.106.6: a foreground setting exists only while its command runs, ``serve reset`` also
ends foreground commands, and the status is ``{}`` when empty. It never touches the network.
"""

import json
import os
import sys
import time
from pathlib import Path


def foreground(state: Path) -> dict[str, object]:
    found = {}
    for file in state.glob("fg-*.json"):
        try:
            file.unlink()  # Works only when the command that holds it has ended.
        except PermissionError:
            try:
                found[file.stem] = json.loads(file.read_text())
            except (OSError, ValueError):
                pass  # Just being written, or its command has ended in this moment.
        except FileNotFoundError:
            pass
    return found


def main() -> int:
    state, arguments = Path(sys.argv[1]), sys.argv[2:]
    with (state / "log.txt").open("a") as log:
        log.write(" ".join(arguments) + "\n")
    behaviour = json.loads((state / "behaviour.json").read_text())
    if behaviour.get("broken"):
        return 1
    time.sleep(behaviour.get("slow", 0))
    config = state / "config.json"
    if arguments == ["status", "--json"]:
        print((state / "status.json").read_text())
    elif arguments == ["debug", "prefs"]:
        print((state / "prefs.json").read_text())
    elif arguments == ["debug", "netmap"]:
        print((state / "netmap.json").read_text())
    elif arguments == ["metrics", "print"]:
        print((state / "metrics.txt").read_text())
    elif arguments == ["serve", "status", "--json"]:
        content = json.loads(config.read_text() or "{}")  # Empty while a reset writes it.
        inner = foreground(state)
        print(json.dumps({**content, "Foreground": inner} if inner else content))
    elif arguments == ["serve", "reset"]:
        config.write_text("{}")
        (state / "cancel").write_text(str(time.time()))
    elif len(arguments) == 3 and arguments[:2] == ["serve", "--https=443"]:
        host = json.loads((state / "status.json").read_text())["Self"]["DNSName"].rstrip(".")
        entry = {
            "TCP": {"443": {"HTTPS": True}},
            "Web": {f"{host}:443": {"Handlers": {"/": {"Proxy": arguments[2]}}}},
        }
        started = time.time()
        with (state / f"fg-{os.getpid()}.json").open("x") as held:
            held.write(json.dumps(entry))
            held.flush()
            cancel = state / "cancel"
            while not (cancel.exists() and float(cancel.read_text() or 0) > started):
                time.sleep(0.01)
    else:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
