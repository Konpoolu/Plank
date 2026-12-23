"""Asks this PC's own Inventor which files a design uses. docs/file-manager.md explains why."""

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from importlib.util import find_spec
from pathlib import Path

from plank.client.errors import Problem
from plank.client.progress import Progress
from plank.shared.schema import Schema

log = logging.getLogger("plank.client.inventor")

TIME_LIMIT = 600  # seconds; a window that Inventor opens where nobody sees it would otherwise wait for ever

TIME_TO_QUIT = 20  # seconds


class MissingFile(Schema):
    path: str  # where the CAD says the file is, often a folder on someone else's PC
    used_in: str  # the first place in the design that needs it
    placements: int


class Reading(Schema):
    """What an active part of the design needs. Switched-off (suppressed) parts are not counted."""

    used: list[str]  # complete paths on this PC, as Inventor resolved them
    missing: list[MissingFile]
    missing_sources: list[str]  # files that a part was derived from; the part still works without them
    unreadable: list[str]  # places in the design that Inventor could not answer about
    project_file: str  # the Inventor project (.ipj) it was opened with
    project_made: bool = False  # the workspace had none, so it is new
    seconds: float


def why_unavailable() -> str | None:
    """None if this PC can check a design."""
    if os.name != "nt":
        return "Inventor only runs on Windows."
    if find_spec("win32com") is None:
        return "The program pywin32 is not installed. Install Plank again to get it."
    import winreg

    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Inventor.Application\CLSID"))
    except OSError:
        return "Inventor is not installed on this PC."
    return None


def read_references(workspace: Path, top: Path, progress: Progress) -> Reading:
    """Open the design in an Inventor of its own, out of sight, and close it without saving.

    It runs in another process, because a call to Inventor can hang and cannot be interrupted.
    """
    reason = why_unavailable()
    if reason:
        raise Problem(
            f"Plank cannot check this design for missing files. {reason} Push from a PC with Inventor, or"
            " push without the check. The history then says that nobody checked it."
        )
    progress.step("Inventor is looking for missing files. This can take a minute")
    with tempfile.TemporaryDirectory(prefix="plank-", ignore_cleanup_errors=True) as folder:
        answer, notes = Path(folder, "answer.json"), Path(folder, "notes.json")
        failed = None
        process = _start("read", str(workspace), str(top), str(answer), str(notes))
        try:
            failed = _wait(process, progress)
        finally:
            if process.poll() is None or not answer.exists():
                _clean_up(process, notes)
        if not answer.exists():
            log.error("the reader stopped: %s", failed)
            raise Problem(
                f"Inventor could not open {top.name} to check it. {failed} Nothing was pushed. Open the"
                f" design in Inventor yourself to see whether it shows a message, then push again. You can"
                f" also push without the check."
            )
        reading = Reading.model_validate_json(answer.read_text(encoding="utf-8"))
    log.info(
        "Inventor read %s in %.1f s: %s files used, %s missing, %s unreadable; project %s",
        top.name, reading.seconds, len(reading.used), len(reading.missing), len(reading.unreadable),
        reading.project_file,
    )  # fmt: skip
    return reading


def make_project_file(workspace: Path, progress: Progress) -> str | None:
    """Make an Inventor project for a workspace without one, as on a new PC. None if there was no need, or no
    Inventor on this PC."""
    if any(workspace.glob("*.ipj")) or why_unavailable():
        return None
    others = _count_running()
    progress.step("Inventor is making a project file for this folder. This can take a minute")
    with tempfile.TemporaryDirectory(prefix="plank-", ignore_cleanup_errors=True) as folder:
        answer, notes = Path(folder, "answer.json"), Path(folder, "notes.json")
        failed = None
        process = _start("project", str(workspace), str(answer), str(notes))
        try:
            failed = _wait(process, progress)
        finally:
            if process.poll() is None or not answer.exists():
                _clean_up(process, notes)
        if not answer.exists():
            raise Problem(f"Inventor could not make a project file. {failed}")
        made = json.loads(answer.read_text(encoding="utf-8"))["project_file"]
    # It closes some seconds after it was told to. The next pull would take it for the designer's
    end = time.monotonic() + TIME_TO_QUIT
    while _count_running() > others and time.monotonic() < end:
        time.sleep(0.5)
    return made


def files_in_inventor() -> set[Path]:
    """The files that a running Inventor has in memory.

    Inventor does not lock them, so Windows would let Plank replace one. The designer's next save would then
    put the old contents back, over a colleague's work.
    """
    return {Path(file).resolve() for file in _ask_running()["files"]}


def unsaved_in_inventor() -> set[Path]:
    """The files that a running Inventor has open with changes that are not on the disk."""
    return {Path(file).resolve() for file in _ask_running()["unsaved"]}


def _ask_running() -> dict:
    running = _count_running()
    if not running:
        return {"files": [], "unsaved": []}
    with tempfile.TemporaryDirectory(prefix="plank-", ignore_cleanup_errors=True) as folder:
        answer = Path(folder, "answer.json")
        process = _start("loaded", str(answer))
        try:
            errors = process.communicate(timeout=30)[1]
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            errors = "no answer in time"
        if running > 1 or not answer.exists():  # only the first of several can be asked
            log.warning("%s Inventor running; could not ask which files are open: %s", running, errors)
            raise Problem(
                "Inventor is running, and Plank cannot find out which files it has open, so nothing changed."
                " Save your work, close every Inventor window, then do this again. If there is no window,"
                " Plank itself is reading a design or closing Inventor on this PC: wait a minute."
            )
        return json.loads(answer.read_text(encoding="utf-8"))


def _count_running() -> int:
    if os.name != "nt":
        return 0
    command = ["tasklist", "/FI", "IMAGENAME eq Inventor.exe", "/FO", "CSV", "/NH"]
    listed = subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return listed.stdout.lower().count(b'"inventor.exe"')


def _start(*arguments: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "plank.client.inventor.reader", *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _wait(process: subprocess.Popen, progress: Progress) -> str:
    """Returns why there may be no answer. Raises Stopped if the designer stops it."""
    end = time.monotonic() + TIME_LIMIT
    while time.monotonic() < end:
        try:
            errors = process.communicate(timeout=0.5)[1]
            log.debug("the reader said: %s", errors)
            return (errors.strip().splitlines() or ["It closed without an answer."])[-1]
        except subprocess.TimeoutExpired:
            progress.moved(0)  # raises if the designer pressed Stop
    return f"It did not answer within {TIME_LIMIT // 60} minutes."


def _clean_up(process: subprocess.Popen, notes: Path) -> None:
    """End the reader and the Inventor it started, never the designer's own, and put their project back."""
    if process.poll() is None and not notes.exists():
        # Inventor is still starting and nobody knows its number, so it would stay for good, out of sight. The
        # reader closes it by itself: it cannot write its notes, because this folder is about to go.
        return
    process.kill()
    process.communicate()
    if not notes.exists():
        return
    left = json.loads(notes.read_text(encoding="utf-8"))
    if left.get("inventor"):
        # The name as well, in case Inventor has ended and Windows gave its number to another program
        ours = ["/FI", f"PID eq {left['inventor']}", "/FI", "IMAGENAME eq Inventor.exe"]
        command = ["taskkill", "/F", "/T", *ours]
        subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        log.warning("ended the Inventor that Plank had started")
    if left.get("project_before"):
        helper = _start("restore", left["project_before"])
        try:
            helper.communicate(timeout=120)
        except subprocess.TimeoutExpired:  # not killed: it closes its own Inventor when it is done
            log.warning("the active Inventor project is not put back yet")
        if helper.returncode:
            log.warning("could not make %s the active Inventor project again", left["project_before"])
