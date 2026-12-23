"""The check for missing files before a push, with a pretend Inventor that answers what the test says."""

import subprocess
import sys

import pytest
from plank_lab import FOLDER, ROBOT, Pc

from plank.client import inventor as inventor_module
from plank.client import pull, push
from plank.client.errors import Problem
from plank.client.inventor import MissingFile, Reading

TOP = "27ABC-000 Robot.iam"
ARM = "27ABC-300/27ABC-300 Arm.iam"
LIBRARY = "Main Library"
BOLTS = {"Bolts/M3.ipt": b"m3", "Bolts/M4.ipt": b"m4"}


class PretendInventor:
    def __init__(self, pc: Pc):
        self.pc, self.opened = pc, []
        self.used = [f"{FOLDER}/{TOP}", f"{FOLDER}/{ARM}", f"{LIBRARY}/Bolts/M3.ipt"]
        self.missing, self.sources, self.unreadable, self.project_made = [], [], [], False

    def read(self, workspace, top, progress) -> Reading:
        self.opened.append(top)
        return Reading(
            used=[str(workspace / path) for path in self.used],
            missing=self.missing,
            missing_sources=self.sources,
            unreadable=self.unreadable,
            project_file="Pretend.ipj",
            project_made=self.project_made,
            seconds=1,
        )


@pytest.fixture
def inventor(ana, monkeypatch):
    """Ana has Inventor, and a library that her robot uses but that nobody linked."""
    ana.write(BOLTS, LIBRARY)
    ana.ok("create", "bolts", LIBRARY, "--library")
    ana.ok("push", "bolts", "-m", "first")
    ana.write({TOP: b"top 2"})
    inventor = PretendInventor(ana)
    monkeypatch.setattr(push, "read_references", inventor.read)
    ana.has_inventor = True
    return inventor


def libraries(pc, version="v0002"):
    return [f"{x.project} {x.version}" for x in pc.server.manifest("robot", version).libraries]


def test_a_complete_design_is_pushed_and_names_its_library(ana, inventor):
    output = ana.ok("push", "robot", "-m", "second")
    assert "found every file" in output and "uses the parts library bolts" in output
    assert libraries(ana) == ["bolts v0001"]
    assert inventor.opened == [ana.workspace / FOLDER / TOP]
    v2, v1 = ana.ok("history", "robot").split("v0001")
    assert "not checked" in v1 and "not checked" not in v2


def test_a_missing_file_stops_the_push(ana, inventor):
    gone = r"D:\someone\CAD\Second Library\M4.ipt"
    inventor.missing = [MissingFile(path=gone, used_in="27ABC-000 > Arm:1 > M4:3", placements=2)]
    output = ana.fails("push", "robot", "-m", "x")
    assert "not found: M4.ipt, used 2 times, first in 27ABC-000 > Arm:1 > M4:3" in output
    assert "a file with this name is in Main Library/Bolts/M4.ipt" in output
    assert ana.lab.versions() == 1 and ana.server.locks("robot") == []  # nothing was reserved either
    ana.has_inventor = False
    ana.ok("push", "robot", "-m", "pushed anyway")
    assert "not checked" in ana.ok("history", "robot").split("v0001")[0]


def test_a_file_that_was_not_downloaded(ana, inventor, lab):
    ben = Pc(lab, "Ben")
    ben.ok("pull", "robot")
    ben.ok("pull", "bolts", "--only", "Bolts/M3.ipt")
    ben.write({TOP: b"from Ben"})
    ben.has_inventor = True
    inventor.missing = [MissingFile(path=r"C:\CAD\M4.ipt", used_in="M4:1", placements=1)]
    assert 'plank pull bolts --also "Bolts/M4.ipt"' in ben.fails("push", "robot", "-m", "x")


def test_files_from_somewhere_else_stop_the_push(ana, inventor):
    ana.write({"Part.ipt": b"x"}, "Old robot")
    inventor.used += ["Old robot/Part.ipt", "../Downloads/Motor.ipt", "Loose.ipt"]
    output = ana.fails("push", "robot", "-m", "x")
    assert output.count("not in this project or a parts library") == 3 and "Motor.ipt" in output


def test_a_used_file_cannot_be_left_out(ana, inventor):
    ana.write({"New.ipt": b"new"})
    inventor.used.append(f"{FOLDER}/New.ipt")
    output = ana.fails("push", "robot", "-m", "x", "--leave-out", "New.ipt")
    assert "not part of this push, but the design uses it: New.ipt" in output
    ana.ok("push", "robot", "-m", "x")


def test_only_library_files_in_use_matter(ana, inventor):
    ana.write({"Bolts/M4.ipt": b"re-saved"}, LIBRARY)
    ana.ok("push", "robot", "-m", "M4 is not used")
    ana.write({"Bolts/M3.ipt": b"re-saved"}, LIBRARY)
    ana.write({TOP: b"top 3"})
    assert "library bolts, so push that first: Bolts/M3.ipt" in ana.fails("push", "robot", "-m", "x")
    ana.ok("push", "bolts", "-m", "new bolts")
    ana.ok("push", "robot", "-m", "now it works")
    assert libraries(ana, "v0003") == ["bolts v0002"]


def test_a_library_that_was_never_pushed(ana, inventor):
    ana.write({"Nut.ipt": b"nut"}, "Nuts")
    ana.ok("create", "nuts", "Nuts", "--library")
    inventor.used.append("Nuts/Nut.ipt")
    assert "plank push nuts" in ana.fails("push", "robot", "-m", "x")


def test_names_are_warnings_only(ana, inventor):
    ana.write({"Copy of plate.ipt": b"x"})
    inventor.used += [f"{FOLDER}/Copy of plate.ipt", f"{FOLDER}/27ABC-300/Copy of plate.ipt"]
    inventor.sources, inventor.unreadable = ["Plate.ipt: C:\\Base.ipt"], ["Arm:1: no answer"]
    output = ana.ok("push", "robot", "-m", "x")
    assert "do not stop the push" in output and "does not follow the naming scheme" in output
    assert "have the same name" in output and "C:\\Base.ipt" in output and "Arm:1: no answer" in output
    assert "M3.ipt'" not in output  # library files have names of their own


def test_a_new_project_file_is_mentioned(ana, inventor):
    inventor.project_made = True
    assert "Plank made Pretend.ipj" in ana.ok("push", "robot", "-m", "x")


def test_restoring_keeps_whether_it_was_checked(ana, inventor):
    ana.ok("push", "robot", "-m", "checked")
    ana.ok("restore", "robot", "--version", "v0001")
    ana.ok("pull", "robot")
    ana.ok("restore", "robot", "--version", "v0002")
    assert [v.references_checked for v in ana.server.versions("robot")] == [True, False, True, False]
    assert ana.files().keys() == ROBOT.keys()


def test_without_inventor_the_designer_hears_why(ana, monkeypatch):
    monkeypatch.setattr("plank.client.inventor.why_unavailable", lambda: "Inventor is not here.")
    ana.write({TOP: b"top 2"})
    ana.has_inventor = True
    assert "Inventor is not here." in ana.fails("push", "robot", "-m", "x")
    assert ana.lab.versions() == 1


def test_a_file_that_inventor_has_open_is_not_replaced(ana, lab, monkeypatch):
    """Inventor does not lock it, and would later save its old copy over the new one."""
    ben = Pc(lab, "Ben")
    ben.ok("pull", "robot")
    ana.write({TOP: b"from Ana", "New.ipt": b"new"})
    ana.ok("push", "robot", "-m", "second")
    monkeypatch.setattr("plank.client.pull.files_in_inventor", lambda: {ben.workspace / FOLDER / TOP})
    output = ben.fails("pull", "robot")
    assert f"{FOLDER}/{TOP}" in output and "close them in Inventor" in output and ben.files() == ROBOT
    monkeypatch.setattr("plank.client.pull.files_in_inventor", set)
    ben.ok("pull", "robot")
    assert ben.files() == ana.files()


def test_an_inventor_that_does_not_answer_stops_a_pull(monkeypatch):
    monkeypatch.setattr(inventor_module, "_count_running", lambda: 1)
    monkeypatch.setattr(
        inventor_module, "_start", lambda *a: subprocess.Popen([sys.executable, "-c", ""], stderr=-1)
    )
    with pytest.raises(Problem, match="close every Inventor window"):
        inventor_module.files_in_inventor()


def test_a_removed_library_that_is_still_used_is_no_new_version(ana, inventor):
    ana.ok("push", "robot", "-m", "second")
    ana.ok("libraries", "robot", "--remove", "bolts")
    assert "nothing to push" in ana.ok("push", "robot", "-m", "without bolts")
    assert ana.lab.versions() == 2


def test_work_that_is_not_saved_is_a_warning(ana, inventor, monkeypatch):
    unsaved = {ana.workspace / FOLDER / ARM, ana.workspace.parent / "Elsewhere.ipt"}
    monkeypatch.setattr(push, "unsaved_in_inventor", lambda: unsaved)
    output = ana.ok("push", "robot", "-m", "x")
    assert f"not saved, so they are not in this push: {FOLDER}/{ARM}" in output and "Elsewhere" not in output


def test_an_inventor_that_cannot_be_asked_does_not_stop_a_push(ana, inventor, monkeypatch):
    def no_answer():
        raise Problem("no answer")

    monkeypatch.setattr(push, "unsaved_in_inventor", no_answer)
    assert "could not ask it for unsaved work" in ana.ok("push", "robot", "-m", "x")


def test_a_pull_on_a_new_pc_makes_the_project_file(ana, lab, monkeypatch):
    ben = Pc(lab, "Ben")
    monkeypatch.setattr(pull, "make_project_file", lambda workspace, progress: str(workspace / "Plank.ipj"))
    output = ben.ok("pull", "robot")
    assert "Plank.ipj" in output and "Make it the active project" in output

    def fails(workspace, progress):
        raise Problem("Inventor closed")

    monkeypatch.setattr(pull, "make_project_file", fails)
    assert "could not make one" in ben.ok("pull", "robot") and ben.files() == ana.files()


def test_no_project_file_is_made_where_there_is_one(tmp_path, monkeypatch):
    monkeypatch.setattr(inventor_module, "why_unavailable", lambda: None)
    monkeypatch.setattr(inventor_module, "_start", lambda *a: pytest.fail("started Inventor"))
    (tmp_path / "Team.ipj").write_text("")
    assert inventor_module.make_project_file(tmp_path, None) is None
