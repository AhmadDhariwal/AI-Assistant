"""Started inside the rehearsal's core process: a test gateway, a simulated Tailscale and the
production phone store take the place of the real parts."""

import json
import sys
from contextlib import nullcontext
from pathlib import Path

from remote_fixture import TestService

from ai_assistant.llm.adapters import load_provider_modules
from ai_assistant.remote import controller
from ai_assistant.remote.constants import DONE_FIXES, GATEWAY_PORT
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


# What the later stages need. Turning them on for real is a reviewed code change.
FIXES = {2: DONE_FIXES, 3: DONE_FIXES | {"C2"}, 4: DONE_FIXES | {"C2", "C3", "C4"}}


def install(folder: str, stage: int) -> None:
    def production(database):
        def audit(event: str, count: int) -> None:
            with (Path(folder) / "audit.txt").open("a") as log:
                log.write(json.dumps([event, count]) + "\n")

        return controller.RemoteController(
            audit=audit,
            service=Service(
                GATEWAY_PORT,
                stage=stage,
                fixes=sorted(FIXES[stage]),
                follow=False,
                hold=2.0,
                many=True,
            ),
            serve=fake_serve(folder),
            phones=Phones(database.path, audit),
            stage=stage,
            fixes=FIXES[stage],
            load=load_provider_modules,
            client_sid=current_user_sid(),
        )

    controller.production = production
