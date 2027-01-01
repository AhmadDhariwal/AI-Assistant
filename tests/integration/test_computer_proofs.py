"""Step 1 of part 2: what Windows really does, with real files, only below pytest's folder.

If one of these fails, the action that needs it is not built. See PART_2_DESIGN.md, section 7.
The unfinished copy is proved here with its own small code, because the copy itself is not built.
"""

import _winapi
import ctypes as c
import os
import subprocess
import sys
from ctypes import wintypes as w
from pathlib import Path
from threading import Barrier, Thread
from time import monotonic, sleep

import pytest

from ai_assistant.computer.changes import Handles
from ai_assistant.tools.registry import Denied

MARK = b"[ZoneTransfer]\r\nZoneId=3\r\n"


@pytest.fixture
def area(tmp_path):
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    (tmp_path / "one" / "report.pdf").write_bytes(b"the original")
    return tmp_path


def number(path: Path) -> int:
    return os.stat(path).st_ino


def rename(area: Path, source: str, target: str) -> None:
    """The call of the product, with both folders held."""
    handles = Handles()
    old, new = area / source, area / target
    with (
        handles.place(old.parent) as start,
        handles.place(new.parent) as end,
        handles.movable(start, old.name, directory=old.is_dir()) as item,
    ):
        handles.rename(item.handle, end, new.name)


# Create


def test_proof_create_folder_from_a_held_folder(area):
    handles = Handles()
    with handles.place(area / "one") as held:
        made = handles.create_folder(held, "2027")
    assert (area / "one" / "2027").is_dir() and list((area / "one" / "2027").iterdir()) == []
    assert made.final.endswith("\\one\\2027")
    assert int.from_bytes(made.file[:8], "little") == number(area / "one" / "2027")


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_proof_create_folder_never_replaces(area, kind):
    there = area / "one" / "2027"
    if kind == "file":
        there.write_bytes(b"older")
    else:
        there.mkdir()
        (there / "inside.txt").write_bytes(b"older")
    before = number(there)
    handles = Handles()
    with handles.place(area / "one") as held, pytest.raises(Denied, match="NAME_TAKEN"):
        handles.create_folder(held, "2027")
    assert number(there) == before
    assert (there if kind == "file" else there / "inside.txt").read_bytes() == b"older"


# Rename and move


@pytest.mark.parametrize("target", ["one/new.pdf", "two/report.pdf"])
def test_proof_a_file_keeps_its_identity(area, target):
    before = number(area / "one" / "report.pdf")
    rename(area, "one/report.pdf", target)
    assert not (area / "one" / "report.pdf").exists()
    assert number(area / target) == before and (area / target).read_bytes() == b"the original"


@pytest.mark.parametrize("target", ["one/new.pdf", "two/report.pdf"])
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_proof_an_existing_name_stays_byte_for_byte(area, target, kind):
    there = area / target
    if kind == "file":
        there.write_bytes(b"older")
    else:
        there.mkdir()
    before = number(there)
    with pytest.raises(Denied, match="NAME_TAKEN"):
        rename(area, "one/report.pdf", target)
    assert number(there) == before
    assert kind == "folder" or there.read_bytes() == b"older"
    assert (area / "one" / "report.pdf").read_bytes() == b"the original"


def test_proof_a_folder_moves_as_a_whole(area):
    (area / "one" / "Drafts" / "deep").mkdir(parents=True)
    (area / "one" / "Drafts" / "deep" / "a.txt").write_bytes(b"a")
    before = number(area / "one" / "Drafts" / "deep" / "a.txt")
    rename(area, "one/Drafts", "two/Drafts")
    assert number(area / "two" / "Drafts" / "deep" / "a.txt") == before
    assert not (area / "one" / "Drafts").exists()


def test_proof_a_folder_with_something_open_inside_stays(area):
    (area / "one" / "Drafts").mkdir()
    (area / "one" / "Drafts" / "a.txt").write_bytes(b"a")
    with (area / "one" / "Drafts" / "a.txt").open("rb"), pytest.raises(Denied):
        rename(area, "one/Drafts", "two/Drafts")
    assert (area / "one" / "Drafts" / "a.txt").read_bytes() == b"a"
    assert not (area / "two" / "Drafts").exists()
    rename(area, "one/Drafts", "two/Drafts")
    assert (area / "two" / "Drafts" / "a.txt").read_bytes() == b"a"


def test_proof_a_file_that_is_in_use_stays(area):
    with (area / "one" / "report.pdf").open("rb"), pytest.raises(Denied, match="IN_USE"):
        rename(area, "one/report.pdf", "two/report.pdf")
    assert (area / "one" / "report.pdf").read_bytes() == b"the original"


def test_proof_held_folders_and_the_item_cannot_be_exchanged(area):
    handles = Handles()
    with (
        handles.place(area / "one") as start,
        handles.place(area / "two") as end,
        handles.movable(start, "report.pdf") as item,
    ):
        for name in ("one", "two"):
            with pytest.raises(OSError):
                (area / name).rename(area / "away")
        with pytest.raises(OSError):
            (area / "one" / "report.pdf").rename(area / "away.pdf")
        with pytest.raises(OSError):
            (area / "one" / "report.pdf").write_bytes(b"other")
        handles.rename(item.handle, end, "report.pdf")
        # The same handle says where the item is now.
        assert handles.where(item.handle).final.endswith("\\two\\report.pdf")
    assert (area / "two" / "report.pdf").read_bytes() == b"the original"


def test_proof_links_are_not_followed(area):
    _winapi.CreateJunction(str(area / "two"), str(area / "one" / "link"))
    handles = Handles()
    with pytest.raises(Denied), handles.place(area / "one" / "link"):
        pass
    with (
        handles.place(area / "one") as held,
        pytest.raises(Denied),
        handles.movable(held, "link", directory=True),
    ):
        pass


def test_proof_two_programs_at_the_same_moment(area):
    """Another process takes the same name again and again. One wins, and nothing is lost."""
    rounds = 60
    for index in range(rounds):
        (area / "one" / f"{index}.txt").write_bytes(b"studio")
    code = (
        "import sys, time, pathlib\n"
        "two = pathlib.Path(sys.argv[1]); one = pathlib.Path(sys.argv[2])\n"
        "print('ready', flush=True)\n"
        f"for index in range({rounds}):\n"
        "    while not (one / f'go{index}').exists(): pass\n"
        "    try:\n"
        "        with (two / f'{index}.txt').open('xb') as file: file.write(b'other')\n"
        "        print('won', flush=True)\n"
        "    except OSError: print('lost', flush=True)\n"
    )
    other = subprocess.Popen(
        [sys.executable, "-I", "-c", code, str(area / "two"), str(area / "one")],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert other.stdout is not None
    try:
        assert other.stdout.readline() == "ready\n"
        won = []
        for index in range(rounds):
            # In turn: both at once, the other one first, Studio first.
            if index % 3 != 2:
                (area / "one" / f"go{index}").touch()
            limit = monotonic() + 10
            while index % 3 == 1 and not (area / "two" / f"{index}.txt").exists():
                assert monotonic() < limit
            try:
                rename(area, f"one/{index}.txt", f"two/{index}.txt")
                mine = True
            except Denied as error:
                assert str(error) == "NAME_TAKEN"
                mine = False
            won.append(mine)
            if index % 3 == 2:
                (area / "one" / f"go{index}").touch()
            theirs = other.stdout.readline() == "won\n"
            assert mine != theirs, index
            assert (area / "two" / f"{index}.txt").read_bytes() == (b"studio" if mine else b"other")
            assert (area / "one" / f"{index}.txt").exists() is not mine
        assert 20 <= sum(won) <= 40  # Both sides really won.
    finally:
        other.kill()
        other.wait(10)
        other.stdout.close()


def test_proof_two_changes_of_studio_at_the_same_moment(area):
    for index in range(40):
        for side in ("a", "b"):
            (area / "one" / f"{side}{index}").write_bytes(side.encode())
        start, results = Barrier(2), {}

        def move(side: str, index: int = index, start=start, results=results) -> None:
            start.wait(10)
            try:
                rename(area, f"one/{side}{index}", f"two/{index}")
                results[side] = "moved"
            except Denied as error:
                results[side] = str(error)

        threads = [Thread(target=move, args=(side,)) for side in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert sorted(results.values()) == ["NAME_TAKEN", "moved"], results
        winner = next(side for side, result in results.items() if result == "moved")
        assert (area / "two" / str(index)).read_bytes() == winner.encode()
        loser = "b" if winner == "a" else "a"
        assert (area / "one" / f"{loser}{index}").read_bytes() == loser.encode()


# The unfinished copy. Only the proof: Studio has no copy yet.


class Unfinished:
    """Create, mark, "remove it if I end", write, take that back, final name."""

    def __init__(self, folder: Path, name: str) -> None:
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateFileW.restype = w.HANDLE
        self.kernel.CreateFileW.argtypes = [
            *(w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
        ]
        self.kernel.SetFileInformationByHandle.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
        self.kernel.WriteFile.argtypes = [w.HANDLE, c.c_char_p, w.DWORD, c.c_void_p, c.c_void_p]
        self.kernel.FlushFileBuffers.argtypes = [w.HANDLE]
        self.kernel.CloseHandle.argtypes = [w.HANDLE]
        self.path = folder / name
        # Read, write and delete; shared with nobody; only if it does not exist.
        self.handle = self.kernel.CreateFileW(str(self.path), 0xC0010000, 0, None, 1, 0x80, None)
        assert self.handle != w.HANDLE(-1).value, c.get_last_error()

    def mark(self, data: bytes) -> bool:
        # Share "delete" (4): the own handle of this file has that right. Nobody else can open it.
        stream = self.kernel.CreateFileW(
            str(self.path) + ":Zone.Identifier", 0x40000000, 4, None, 1, 0, None
        )
        if stream == w.HANDLE(-1).value:
            return False
        count = w.DWORD()
        done = self.kernel.WriteFile(stream, data, len(data), c.byref(count), None)
        self.kernel.CloseHandle(stream)
        return bool(done)

    def remove_at_end(self, on: bool) -> None:
        value = c.c_ubyte(on)
        assert self.kernel.SetFileInformationByHandle(self.handle, 4, c.byref(value), 1)

    def write(self, data: bytes) -> None:
        count = w.DWORD()
        assert self.kernel.WriteFile(self.handle, data, len(data), c.byref(count), None)

    def flush(self) -> None:
        assert self.kernel.FlushFileBuffers(self.handle)

    def close(self) -> None:
        self.kernel.CloseHandle(self.handle)


COPIER = """
import sys, time
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from test_computer_proofs import MARK, Unfinished
copy = Unfinished(Path(sys.argv[1]), "studio-unfinished-1.part")
assert copy.mark(MARK)
copy.remove_at_end(True)
copy.write(b"x" * 1048576)
print("writing", flush=True)
time.sleep(60)
"""


def test_proof_a_killed_copy_leaves_no_file(area):
    process = subprocess.Popen(
        [sys.executable, "-c", COPIER, str(area / "two"), str(Path(__file__).parent)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    try:
        assert process.stdout.readline() == "writing\n"
        assert [item.name for item in os.scandir(area / "two")] == ["studio-unfinished-1.part"]
    finally:
        process.kill()
        process.wait(10)
        process.stdout.close()
    limit = monotonic() + 5
    while list(os.scandir(area / "two")) and monotonic() < limit:
        sleep(0.05)
    assert list(os.scandir(area / "two")) == []


def test_proof_a_stopped_copy_leaves_no_file(area):
    copy = Unfinished(area / "two", "studio-unfinished-1.part")
    copy.remove_at_end(True)
    copy.write(b"x" * 1048576)
    copy.close()
    assert list(os.scandir(area / "two")) == []


def test_proof_the_internet_mark_must_come_before_the_order_to_remove(area):
    copy = Unfinished(area / "two", "studio-unfinished-1.part")
    try:
        copy.remove_at_end(True)
        assert copy.mark(MARK) is False
    finally:
        copy.close()


@pytest.mark.parametrize("taken", [False, True])
def test_proof_a_finished_copy_gets_its_name_and_replaces_nothing(area, taken):
    final = area / "two" / "report.pdf"
    if taken:
        final.write_bytes(b"older")
    copy = Unfinished(area / "two", "studio-unfinished-1.part")
    handles = Handles()
    try:
        assert copy.mark(MARK)
        copy.remove_at_end(True)
        copy.write(b"the original")
        copy.flush()
        copy.remove_at_end(False)
        with handles.place(area / "two") as folder:
            if taken:
                with pytest.raises(Denied, match="NAME_TAKEN"):
                    handles.rename(copy.handle, folder, "report.pdf")
                copy.remove_at_end(True)
            else:
                handles.rename(copy.handle, folder, "report.pdf")
    finally:
        copy.close()
    assert [item.name for item in os.scandir(area / "two")] == ["report.pdf"]
    assert final.read_bytes() == (b"older" if taken else b"the original")
    if not taken:
        assert Path(str(final) + ":Zone.Identifier").read_bytes() == MARK
