"""Parts libraries as projects of their own, and getting only some of the files."""

import pytest
from plank_lab import ROBOT, Pc

BOLTS = {
    "Bolts/M3.ipt": b"m3",
    "Bolts/M4.ipt": b"m4",
    "Motors/Big motor.ipt": b"motor",
    "Motors/Old/Small motor.ipt": b"small",
}
TOP = "27ABC-000 Robot.iam"


@pytest.fixture
def parts(ana):
    """Ana's robot uses two libraries."""
    for project, folder, files in (("bolts", "Main Library", BOLTS), ("extra", "Second", {"A.ipt": b"a"})):
        ana.write(files, folder)
        ana.ok("create", project, folder, "--library")
        ana.ok("push", project, "-m", "first")
    ana.ok("libraries", "robot", "--add", "bolts", "--add", "EXTRA")
    ana.ok("push", "robot", "-m", "with libraries")
    return ana


def uses(pc, version):
    manifest = pc.server.manifest("robot", version)
    return {library.project: library.version for library in manifest.libraries}


def test_a_robot_names_the_version_of_each_library(parts):
    assert uses(parts, "v0001") == {}
    assert uses(parts, "v0002") == {"bolts": "v0001", "extra": "v0001"}
    parts.write({"Bolts/M5.ipt": b"m5"}, "Main Library")
    parts.ok("push", "bolts", "-m", "M5")
    parts.ok("push", "robot", "-m", "newer bolts")  # no file of the robot itself changed
    assert uses(parts, "v0003") == {"bolts": "v0002", "extra": "v0001"}
    assert "nothing to push" in parts.ok("push", "robot", "-m", "again")
    parts.ok("libraries", "robot", "--remove", "extra")
    parts.ok("push", "robot", "-m", "without extra")
    assert uses(parts, "v0004") == {"bolts": "v0002"}


def test_a_pull_keeps_the_choice_of_libraries_and_gets_those_of_others(parts, lab):
    ben = Pc(lab, "Ben")
    for project in ("robot", "bolts", "extra"):
        ben.ok("pull", project)
    parts.write({"N.ipt": b"n"}, "Third")
    parts.ok("create", "third", "Third", "--library")
    parts.ok("push", "third", "-m", "first")
    parts.ok("libraries", "robot", "--add", "third")
    parts.ok("push", "robot", "-m", "third")
    ben.ok("libraries", "robot", "--remove", "bolts")
    ben.ok("pull", "robot")
    ben.ok("pull", "third")
    ben.ok("push", "robot", "-m", "without bolts")
    assert uses(ben, "v0004") == {"extra": "v0001", "third": "v0001"}


def test_a_changed_library_is_pushed_first(parts):
    parts.write({"Bolts/M3.ipt": b"changed"}, "Main Library")
    parts.write({TOP: b"top 2"})
    output = parts.fails("push", "robot", "-m", "x")
    assert "bolts: changed Bolts/M3.ipt" in output and "plank push bolts" in output
    assert parts.lab.versions() == 2
    parts.ok("push", "bolts", "-m", "better M3")
    parts.ok("push", "robot", "-m", "now it works")
    assert uses(parts, "v0003")["bolts"] == "v0002"


def test_pull_says_which_libraries_are_needed(parts, lab):
    ben = Pc(lab, "Ben")
    output = ben.ok("pull", "robot")
    assert "plank pull bolts" in output and "plank pull extra" in output
    ben.write({TOP: b"from Ben"})
    assert "plank pull extra" in ben.fails("push", "robot", "-m", "x")  # he cannot have seen the whole robot
    ben.ok("pull", "bolts")
    assert "library" not in ben.ok("pull", "extra")
    assert ben.files("Main Library") == BOLTS
    ben.ok("push", "robot", "-m", "from Ben")


def test_an_older_library_never_replaces_a_newer_one(parts, lab):
    ben = Pc(lab, "Ben")
    for project in ("robot", "bolts", "extra"):
        ben.ok("pull", project)
    parts.write({"Bolts/M5.ipt": b"m5"}, "Main Library")
    parts.ok("push", "bolts", "-m", "M5")
    parts.ok("push", "robot", "-m", "uses M5")
    assert "built with v0002, this PC has v0001" in ben.ok("pull", "robot")
    ben.write({TOP: b"from Ben"})
    assert "plank pull bolts" in ben.fails("push", "robot", "-m", "x")
    assert parts.lab.versions() == 3


def test_wrong_links(parts):
    assert "is a design" in parts.fails("libraries", "robot", "--add", "robot")
    assert "is a library itself" in parts.fails("libraries", "bolts", "--add", "extra")
    assert "does not use" in parts.fails("libraries", "robot", "--remove", "other")
    parts.fails("libraries", "robot", "--add", "unknown")
    assert "built with v0001, this PC has v0001" in parts.ok("libraries", "robot")


def test_get_only_some_files(parts, lab):
    ben = Pc(lab, "Ben")
    ben.ok("pull", "bolts", "--only", "motors\\")
    motors = {path: data for path, data in BOLTS.items() if path.startswith("Motors")}
    assert ben.files("Main Library") == motors
    output = ben.ok("status", "bolts")
    assert "only gets: motors" in output and "no changes" in output  # missing files are not deletions
    parts.write({"Bolts/M3.ipt": b"new m3", "Motors/Big motor.ipt": b"new motor"}, "Main Library")
    parts.ok("push", "bolts", "-m", "second")
    ben.ok("pull", "bolts")  # the choice is remembered
    assert ben.files("Main Library") == motors | {"Motors/Big motor.ipt": b"new motor"}
    ben.ok("pull", "bolts", "--also", "Bolts/M3.ipt")
    assert ben.files("Main Library")["Bolts/M3.ipt"] == b"new m3"
    assert "has no file or folder" in ben.fails("pull", "bolts", "--only", "Nuts")
    ben.ok("pull", "bolts", "--everything")
    assert ben.files("Main Library") == parts.files("Main Library")


def test_a_push_from_some_files_keeps_the_rest(parts, lab):
    ben = Pc(lab, "Ben")
    ben.ok("pull", "bolts", "--only", "Motors")
    ben.write({"Motors/Big motor.ipt": b"from Ben", "Motors/Old/Small motor.ipt": None}, "Main Library")
    ben.ok("push", "bolts", "-m", "from Ben")
    parts.ok("pull", "bolts")
    expected = BOLTS | {"Motors/Big motor.ipt": b"from Ben"}
    del expected["Motors/Old/Small motor.ipt"]
    assert parts.files("Main Library") == expected
    assert parts.files() == ROBOT


def test_getting_fewer_files_leaves_the_others_here(parts):
    parts.ok("pull", "bolts", "--only", "Motors")
    assert parts.files("Main Library") == BOLTS
    parts.write({"Bolts/M3.ipt": None}, "Main Library")
    assert "no changes" in parts.ok("status", "bolts")  # making room on this PC is not deleting a part


def test_a_file_not_downloaded_is_not_replaced_by_accident(parts, lab):
    """Ben makes a file where the version has one that he never downloaded."""
    ben = Pc(lab, "Ben")
    ben.ok("pull", "bolts", "--only", "Motors")
    ben.write({"Bolts/M3.ipt": b"Ben's own"}, "Main Library")
    assert "changed  Bolts/M3.ipt" in ben.ok("status", "bolts")
    assert "did not check them out" in ben.fails("push", "bolts", "-m", "x", asks=True)
