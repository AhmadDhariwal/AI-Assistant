"""A real gateway process with a TEST identity. Production code has no way to pass these."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    options = json.loads(sys.stdin.readline())
    sys.path[:0] = [str(ROOT / "src"), options["packages"]]
    from threading import Thread

    from ai_assistant.gateway.probe import network_block
    from ai_assistant.gateway.runner import Gateway

    gateway = Gateway(
        options["owner_sid"],
        port=options["port"],
        stage=options["stage"],
        fixes=frozenset(options["fixes"]),
        probes=network_block if options["real_probe"] else lambda: ("blocked", "blocked"),
        hold=options["hold"],
    )

    def wait_for_stop() -> None:
        sys.stdin.read()
        gateway.stop()

    Thread(target=wait_for_stop, daemon=True).start()
    gateway.run(options["pipe"])


if __name__ == "__main__":
    main()
