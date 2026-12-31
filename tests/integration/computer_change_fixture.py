"""Studio with real folders below pytest's folder, for the actions that change files."""

import os
from contextlib import contextmanager
from pathlib import Path

from computer_fixture import Studio, home_folder, studio


def folders(tmp_path: Path, monkeypatch) -> Path:
    home = home_folder(tmp_path, monkeypatch)
    for name in ("work", "archive", "shown"):
        (home / name).mkdir()
    (home / "work" / "report.pdf").write_bytes(b"%PDF original")
    (home / "work" / "Drafts" / "deep").mkdir(parents=True)
    (home / "work" / "Drafts" / "deep" / "a.zip").write_bytes(b"a")
    (home / "shown" / "seen.pdf").write_bytes(b"%PDF seen")
    return home


def allow(made: Studio) -> None:
    made.settings(
        open=True,
        change=True,
        folders=[
            {"name": "Work", "path": str(made.home / "work"), "change": True},
            {"name": "Archive", "path": str(made.home / "archive"), "change": True},
            {"name": "Shown", "path": str(made.home / "shown"), "change": False},
        ],
    )


@contextmanager
def changing(tmp_path: Path, monkeypatch, *, home: Path | None = None, **more):
    (tmp_path / "data").mkdir(exist_ok=True)
    with studio(
        tmp_path,
        monkeypatch,
        home=home or folders(tmp_path, monkeypatch),
        allow=False,
        place=tmp_path / "data" / "computer-control.json",
        **more,
    ) as made:
        if home is None:
            allow(made)
        yield made


def tree(home: Path) -> dict[str, tuple[int, bytes | None]]:
    """Every name with its identity and content. Two equal trees: nothing happened."""
    found = {}
    for place, names, files in os.walk(home):
        for name in (*names, *files):
            path = Path(place) / name
            data = path.read_bytes() if name in files else None
            found[path.relative_to(home).as_posix()] = (os.lstat(path).st_ino, data)
    return found
