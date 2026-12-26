"""Started inside the rehearsal's core process: a test gateway, a simulated Tailscale and the
production phone store take the place of the real parts."""

import json
import sys
from contextlib import nullcontext
from pathlib import Path

from remote_fixture import TestService

from ai_assistant.remote import controller
from ai_assistant.remote.constants import GATEWAY_PORT
from ai_assistant.remote.phones import Phones
from ai_assistant.remote.serve import TailscaleServe
from ai_assistant.remote.winpipe import current_user_sid


class Service(TestService):
    """Like the Windows service, it goes on when the core ends."""

    def stop(self) -> bool:
        if self.process is not None:
            self.process.kill()
            self.process.wait(5)
        return True


class Installed:
    def installed(self) -> bool:
        return True


def fake_serve(folder: str) -> TailscaleServe:
    return TailscaleServe(
        GATEWAY_PORT,
        program=Path(sys._base_executable),
        prefix=("-I", str(Path(__file__).with_name("fake_tailscale.py")), folder),
        trust=lambda path: nullcontext(),
        service=Installed(),
    )


def install(folder: str) -> None:
    def production(database):
        def audit(event: str, count: int) -> None:
            with (Path(folder) / "audit.txt").open("a") as log:
                log.write(json.dumps([event, count]) + "\n")

        return controller.RemoteController(
            audit=audit,
            service=Service(GATEWAY_PORT, stage=2, follow=False, hold=2.0, many=True),
            serve=fake_serve(folder),
            phones=Phones(database.path, audit),
            client_sid=current_user_sid(),
        )

    controller.production = production
