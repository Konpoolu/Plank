"""The other process: only this one talks to Inventor, as a call to Inventor can hang and not be interrupted.

Started by `watchdog.py` as `python -m plank.host.extract.child ACTION FOLDER`. The folder holds:
- request.json: what to read, or to edit. Written by the watchdog
- notes.json:   which Inventor was started, and which project was active before. Written by the reader
- answer.json:  what was read, or why it could not be. Written here
"""

import argparse
import os
import sys
import threading
from pathlib import Path

from plank.host.extract.errors import describe
from plank.host.inventor.fake import FakeInventorReader
from plank.host.inventor.reader import InventorError, InventorReader
from plank.shared.convention import Convention
from plank.shared.edits import EditOrder, ReadBack
from plank.shared.extraction import CadReading
from plank.shared.gears import GearWords
from plank.shared.paths import RelativePath
from plank.shared.schema import Schema


class Request(Schema):
    workspace: str
    top_assembly: RelativePath  # from the workspace
    convention: Convention
    gear_words: GearWords
    shape_cache: str  # kept between jobs, because looking at the shapes of a whole robot takes over a minute
    edit: EditOrder | None = None  # only for the action "edit"


class Answer(Schema):
    running: bool | None = None  # False when Inventor does not start. None before anyone looked
    signed_in: bool | None = None  # None when it cannot be told
    build: str | None = None
    reading: CadReading | None = None
    broken: dict[str, int] = {}  # with a reading: InventorReader.broken
    read_back: list[ReadBack] | None = None  # after an edit: what Inventor holds
    problem: str | None = None  # why there is no reading, for people


# --- The only place that chooses between the real Inventor and the fake one ---


def make_reader(request: Request, notes: Path, fake: Path | None) -> InventorReader:
    if fake:
        return FakeInventorReader.from_extraction(fake)
    from plank.host.inventor.com import ComInventorReader

    shapes = Path(request.shape_cache)
    shapes.mkdir(parents=True, exist_ok=True)
    return ComInventorReader(request.convention, request.gear_words, notes, shapes)


def clean_up(notes: Path, fake: Path | None) -> None:
    """End the Inventor named in the notes, if it still runs, and make the earlier project active again."""
    if fake:
        return
    from plank.host.inventor.cleanup import clean_up as clean_up_inventor

    clean_up_inventor(notes)


# --- The actions ---


def read(folder: Path, fake: Path | None) -> None:
    request = _request(folder)
    reader = make_reader(request, folder / "notes.json", fake)
    try:
        try:
            reading = reader.read(Path(request.workspace), request.top_assembly)
            answer = _about(reader).model_copy(update={"reading": reading, "broken": reader.broken})
        except InventorError as error:
            answer = _about(reader).model_copy(update={"problem": str(error)})
        # Before Inventor quits, so that a good reading is not lost if quitting hangs
        _write_answer(folder, answer)
    finally:
        reader.close()


def edit(folder: Path, fake: Path | None) -> None:
    """Apply an approved proposal to the worker's own copy of the files (docs/edits.md)."""
    request = _request(folder)
    if request.edit is None:
        raise ValueError("this request holds no edit")
    reader = make_reader(request, folder / "notes.json", fake)
    design = request.top_assembly.split("/", 1)[0]
    try:
        try:
            read_back = reader.edit(Path(request.workspace), design, request.edit.operations)
            answer = _about(reader).model_copy(update={"read_back": read_back})
        except InventorError as error:
            answer = _about(reader).model_copy(update={"problem": str(error)})
        _write_answer(folder, answer)
    finally:
        reader.close()


def check(folder: Path, fake: Path | None) -> None:
    """Does Inventor start, and is Autodesk signed in?"""
    reader = make_reader(_request(folder), folder / "notes.json", fake)
    try:
        _write_answer(folder, _about(reader))
    finally:
        reader.close()


def _about(reader: InventorReader) -> Answer:
    health = reader.health()
    return Answer(running=health.running, signed_in=health.signed_in, build=health.build)


def _request(folder: Path) -> Request:
    return Request.model_validate_json((folder / "request.json").read_bytes())


def _write_answer(folder: Path, answer: Answer) -> None:
    new = folder / "answer.new"
    new.write_text(answer.model_dump_json(), encoding="utf-8")
    new.replace(folder / "answer.json")  # so that nobody sees half an answer


def _end_with_the_worker() -> None:
    """The worker holds the other end of our input. It closes when the worker ends, however that happens."""

    def wait():
        os.read(0, 1)
        os._exit(3)

    threading.Thread(target=wait, daemon=True).start()


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m plank.host.extract.child")
    parser.add_argument("--fake-reader", type=Path)  # an extraction.json to return instead of using Inventor
    parser.add_argument("action", choices=["read", "edit", "check", "clean-up"])
    parser.add_argument("folder", type=Path)
    options = parser.parse_args(arguments)
    _end_with_the_worker()
    try:
        if options.action == "clean-up":
            clean_up(options.folder / "notes.json", options.fake_reader)
        else:
            actions = {"read": read, "edit": edit, "check": check}
            actions[options.action](options.folder, options.fake_reader)
    except Exception as error:
        print(describe(error), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
