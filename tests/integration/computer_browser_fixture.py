"""Runs only inside the isolated server process: the simulated Windows adapter for Chrome tests."""

import os
from pathlib import Path


def install() -> None:
    assert os.environ["APP_ENV"] == "test"
    from ai_assistant.computer import files, windows

    class Written(windows.SimulatedComputer):
        def begin(self):
            errand = super().begin()
            send = errand.send

            def written(job) -> None:
                send(job)
                with Path("jobs").open("a", encoding="utf-8") as file:
                    file.write(f"{job.kind} {job.target}\n")

            errand.send = written
            return errand

    # Test folders are below AppData, which the owner can never add.
    files._NO_FOLDER = files._NO_FOLDER - {"appdata"}
    windows.production = lambda settings, path: Written()


def script() -> str:
    from ui01_fixture import script as original

    return original().replace(
        "from ui01_fixture import install\n",
        "from computer_browser_fixture import install as computer\ncomputer()\n"
        "from ui01_fixture import install\n",
    )
