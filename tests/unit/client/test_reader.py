"""What the reader makes of a design, with invented objects in the place of Inventor's."""

import json
import subprocess
import sys

import pytest

from plank.client import inventor
from plank.client.inventor.reader import ASSEMBLY, _look, loaded
from plank.client.progress import Stopped

pytest.importorskip("pythoncom", reason="only Windows can talk to Inventor")

PART = 12290


class Thing:
    """Answers the two questions that `_ask` puts to an Inventor object."""

    def __init__(self, **properties):
        self.properties = properties

    def GetIDsOfNames(self, name):
        return name

    def Invoke(self, name, language, how, wanted, *arguments):
        value = self.properties[name]
        if isinstance(value, Exception):
            raise value
        return value[arguments[0] - 1] if arguments else value


def several(*things):
    return Thing(Count=len(things), Item=things)


def file(path, *sources, missing=False, kind=PART):
    document = Thing(DocumentType=kind, ReferencedDocumentDescriptors=several(*sources))
    return Thing(FullDocumentName=path, ReferenceMissing=missing, ReferencedDocument=document)


def placed(name, reference, *inside, suppressed=False):
    kind = ASSEMBLY if inside else PART
    return Thing(
        Name=name, Suppressed=suppressed, ReferencedDocumentDescriptor=reference, DefinitionDocumentType=kind,
        SubOccurrences=several(*inside),
    )  # fmt: skip


class Top:
    """The top assembly comes from pywin32's own wrapper, so it has ordinary attributes."""

    FullDocumentName = r"C:\CAD\Top.iam<Main>"
    DisplayName = "Top"

    def __init__(self, *occurrences):
        self.ComponentDefinition = self.Occurrences = self
        self._oleobj_ = several(*occurrences)


def test_only_active_parts_count():
    bolt = file(r"C:\CAD\Bolt.ipt")
    lost = file(r"C:\Old\Lost.ipt", missing=True)
    arm = file(r"C:\CAD\Arm.iam<Short>", kind=ASSEMBLY)
    found = _look(
        Top(
            placed("Arm:1", arm, placed("Bolt:1", bolt), placed("Lost:1", lost)),
            placed("Arm:2", arm, placed("Bolt:1", bolt), placed("Lost:1", lost)),
            placed("Off:1", file(r"C:\CAD\Off.iam", missing=True), placed("Bolt:1", lost), suppressed=True),
            placed("Virtual:1", None),
        )
    )
    assert found["used"] == [r"C:\CAD\Arm.iam", r"C:\CAD\Bolt.ipt", r"C:\CAD\Top.iam"]
    assert found["missing"] == [
        {"path": r"C:\Old\Lost.ipt", "used_in": "Top > Arm:1 > Lost:1", "placements": 2}
    ]
    assert found["unreadable"] == found["missing_sources"] == []


def test_a_part_that_was_made_from_a_missing_file():
    part = file(r"C:\CAD\Plate.ipt", file(r"C:\Old\Sketch.ipt", missing=True), file(r"C:\CAD\Here.ipt"))
    assert _look(Top(placed("Plate:1", part)))["missing_sources"] == [r"Plate.ipt: C:\Old\Sketch.ipt"]


def test_one_unreadable_part_does_not_hide_the_others():
    found = _look(Top(placed("Bad:1", RuntimeError("no answer")), placed("Bolt:1", file(r"C:\CAD\Bolt.ipt"))))
    assert found["unreadable"] == ["Top > Bad:1: no answer"]
    assert r"C:\CAD\Bolt.ipt" in found["used"]


def test_a_stop_while_inventor_starts_lets_the_reader_close_it(tmp_path, monkeypatch):
    """Killed too early, it left an Inventor out of sight, and every pull then said to close it."""
    starting = (
        "import sys, time; time.sleep(1)\n"
        "try: open(sys.argv[1], 'w')\n"
        "finally: open(sys.argv[2], 'w').write('Inventor closed')"
    )
    closed, readers = tmp_path / "closed.txt", []

    def start(*arguments):
        command = [sys.executable, "-c", starting, arguments[-1], str(closed)]
        readers.append(subprocess.Popen(command, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True))
        return readers[0]

    class StopsAtOnce:
        def step(self, name):
            pass

        def moved(self, size):
            raise Stopped()

    monkeypatch.setattr(inventor, "why_unavailable", lambda: None)
    monkeypatch.setattr(inventor, "_start", start)
    with pytest.raises(Stopped):
        inventor.read_references(tmp_path, tmp_path / "Top.iam", StopsAtOnce())
    assert "FileNotFoundError" in readers[0].communicate(timeout=30)[1] and closed.exists()


def test_which_open_files_are_not_saved(tmp_path, monkeypatch):
    import win32com.client

    def opened(path, dirty):
        return Thing(FullFileName=path, Dirty=dirty)

    app = type("App", (), {})()
    app.Documents = type("Documents", (), {})()
    app.Documents._oleobj_ = several(
        opened(r"C:\CAD\Arm.iam", True), opened(r"C:\CAD\Bolt.ipt", False), opened("", True)
    )
    monkeypatch.setattr(win32com.client, "GetActiveObject", lambda name: app)
    loaded(str(tmp_path / "answer.json"))
    assert json.loads((tmp_path / "answer.json").read_text()) == {
        "files": [r"C:\CAD\Arm.iam", r"C:\CAD\Bolt.ipt"],
        "unsaved": [r"C:\CAD\Arm.iam"],
    }
