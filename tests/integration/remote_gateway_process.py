"""A real gateway process with a TEST identity. Production code has no way to pass these."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    options = json.loads(sys.stdin.readline())
    sys.path[:0] = [str(ROOT / "src"), options["packages"]]
    from threading import Thread

    from ai_assistant.gateway import server
    from ai_assistant.gateway.probe import network_block
    from ai_assistant.gateway.runner import Gateway

    if options["many"]:  # For tests that send more than a person would in one minute.
        server.WRITES_PER_MINUTE = server.READS_PER_MINUTE = 1000
    if options.get("lets_all_through"):  # A wrong gateway. Then only the core decides.
        from ai_assistant.remote.permissions import BY_NAME

        server.find = lambda name, **_: BY_NAME[name]
    gateway = Gateway(
        options["owner_sid"],
        port=options["port"],
        stage=options["stage"],
        fixes=frozenset(options["fixes"]),
        probes=network_block if options["real_probe"] else lambda: ("blocked", "blocked"),
        hold=options["hold"],
        web=Path(options["web"]),
    )

    def wait_for_stop() -> None:
        sys.stdin.read()
        gateway.stop()

    if options["follow"]:
        Thread(target=wait_for_stop, daemon=True).start()
    gateway.run(options["pipe"])


if __name__ == "__main__":
    main()
