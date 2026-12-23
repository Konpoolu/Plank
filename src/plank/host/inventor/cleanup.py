"""Puts the PC back in order after a reader that was stopped, crashed or hung.

The reader writes down what it does in a small file, its notes, before and right after each step. That is all
this needs, so it also works when the reader was killed at the worst moment.

There is no active project to put back: ours is active for its own Inventor only, and what Windows remembers
for the person using the PC never changes (docs/inventor-test-results.md).
"""

import logging
import os
import time
from pathlib import Path

from plank.host.inventor.processes import InventorProcess, end, running_inventors
from plank.shared.schema import Schema

log = logging.getLogger("plank.host.inventor")

STILL_COMING = 15  # seconds that Windows may take to start an Inventor that was already asked for
SURELY_STARTED = 60  # seconds after asking. One that started later was asked for by something else


class Notes(Schema):
    running_before: list[InventorProcess] = []
    asked_at: int | None = None  # when the reader asked for its Inventor, as processes.now() gives it
    inventor: InventorProcess | None = None  # None while it is still starting
    project_file: str | None = None  # the one the reader made
    projects_folder: str | None = None  # where Inventor keeps shortcuts to all projects it knows


def write_notes(path: Path, notes: Notes) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(notes.model_dump_json(), encoding="utf-8")
    os.replace(new, path)  # never half written


def clean_up(path: Path) -> None:
    """End the Inventor of these notes if it still runs, and take its project off Inventor's list.

    Safe to call twice, and without notes. It asks Windows and never Inventor, so it cannot hang behind one
    that does. Broken notes are only logged. If Windows does not answer, or the Inventor cannot be ended, it
    raises InventorError and the notes stay, so that a later call can finish the work.
    """
    try:
        notes = Notes.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError) as error:
        log.error("cannot read the notes in %s, so nothing was cleaned up: %s", path, error)
        return
    ours = notes.inventor or _still_starting(notes)
    if ours and end(ours):
        log.warning("ended the Inventor that Plank had started (process %s)", ours.id)
    if notes.project_file and notes.projects_folder:
        forget_project(Path(notes.project_file), Path(notes.projects_folder))
    path.unlink(missing_ok=True)


def _still_starting(notes: Notes) -> InventorProcess | None:
    """The reader stopped before it learned which Inventor is its own.

    Ending the wrong one could destroy someone's work, and a forgotten one only takes memory. So it must be
    the only new one, started by a program, and started right after the reader asked for it.
    """
    if notes.asked_at is None:
        return None  # nothing was started
    last = time.monotonic() + STILL_COMING
    while True:
        new = [i for i in running_inventors() if i.by_program and i not in notes.running_before]
        if new or time.monotonic() > last:
            break
        time.sleep(1)
    if not new:
        return None
    waited = (int(new[0].started) - notes.asked_at) / 10_000_000
    if len(new) == 1 and 0 <= waited <= SURELY_STARTED:
        return new[0]
    numbers = ", ".join(str(inventor.id) for inventor in new)
    log.error(
        "an Inventor that Plank started may still be running, but it is not certain which, so none was ended."
        " If nobody uses them, end these in the Task Manager: process %s",
        numbers,
    )
    return None


def forget_project(project_file: Path, projects_folder: Path) -> None:
    """Delete our project file and the shortcut to it. Other projects' shortcuts are only looked at."""
    for shortcut in projects_folder.glob(f"{project_file.stem}*.lnk"):
        if _target(shortcut).casefold() == str(project_file).casefold():
            shortcut.unlink(missing_ok=True)
    project_file.unlink(missing_ok=True)


def _target(shortcut: Path) -> str:
    import win32com.client

    return win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(shortcut)).TargetPath
