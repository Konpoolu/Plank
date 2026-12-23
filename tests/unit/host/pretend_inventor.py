"""Stands in for `python -m plank.host.extract.child`: the real one, with an Inventor that misbehaves.

Started by the worker's tests as: pretend_inventor.py LAB_FOLDER ACTION FOLDER. The lab folder holds:
- plan.txt:    one word for each reader that will start, such as "hang"; "ok" when there are none left
- robot.json:  what a good reading gives
- started.txt: a line for everything that was started
- alive.txt:   rewritten all the time by the "Inventor" that a reader starts
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from plank.host.extract import child
from plank.host.inventor.fake import FakeInventorReader
from plank.host.inventor.reader import InventorError, InventorHealth

LAB = Path(sys.argv[1])
INVENTOR = """
import pathlib, sys, time
while True:
    pathlib.Path(sys.argv[1]).write_text(str(time.time()))
    time.sleep(0.02)
"""


def next_in_plan() -> str:
    file = LAB / "plan.txt"
    first, *rest = file.read_text().split() or ["ok"]
    file.write_text(" ".join(rest))
    return first


def note(text: str) -> None:
    with (LAB / "started.txt").open("a") as file:
        file.write(f"{text}\n")


class PretendReader(FakeInventorReader):
    def start(self, notes: Path, what: str) -> None:
        self.what = what
        command = [sys.executable, "-c", INVENTOR, str(LAB / "alive.txt")]
        nobody = subprocess.DEVNULL
        self.inventor = subprocess.Popen(command, stdin=nobody, stdout=nobody, stderr=nobody)
        notes.write_text(json.dumps({"inventor": self.inventor.pid}))

    def health(self) -> InventorHealth:
        if self.what == "will-not-start":
            os._exit(9)
        if self.what == "not-running":  # what the real reader says when Inventor does not start
            return InventorHealth(running=False, signed_in=None, build=None)
        return InventorHealth(running=True, signed_in=self.what != "signed-out", build="pretend")

    def read(self, workspace: Path, top_assembly: str):
        if self.what == "hang":
            time.sleep(600)
        if self.what in ("crash", "will-not-start"):
            os._exit(9)
        if self.what in ("refuse", "signed-out", "not-running"):
            raise InventorError("it shows a message")
        if self.what == "change-file":
            (workspace / top_assembly).write_bytes(b"saved by accident")
        if self.what == "broken":
            self.broken = {top_assembly.upper(): 1}
        return super().read(workspace, top_assembly)

    def edit(self, workspace: Path, folder: str, operations):
        if self.what == "hang":
            time.sleep(600)
        if self.what == "refuse":
            raise InventorError("the parameter does not exist")
        if self.what == "edit-another":  # as a rule in the file might
            (workspace / folder / "27ABC-000 Robot.iam").write_bytes(b"changed by a rule")
        if self.what == "edit-library":
            library = next(p for p in workspace.iterdir() if p.is_dir() and p.name != folder)
            next(f for f in library.rglob("*.ipt")).write_bytes(b"changed in the library")
        if self.what == "edit-nothing":
            return []
        return super().edit(workspace, folder, operations)

    def close(self) -> None:
        if self.what == "quit-hangs":
            time.sleep(600)
        self.inventor.kill()


def make_reader(request, notes, fake):
    what = next_in_plan()
    note(f"{sys.argv[2]} {what}")
    reader = PretendReader.from_extraction(LAB / "robot.json")
    reader.start(notes, what)
    return reader


def clean_up(notes, fake):
    note("clean-up")
    if (LAB / "clean-up fails").exists():
        sys.exit(1)
    os.kill(json.loads(notes.read_text())["inventor"], signal.SIGTERM)


if __name__ == "__main__":
    child.make_reader, child.clean_up = make_reader, clean_up
    sys.exit(child.main(sys.argv[2:]))
