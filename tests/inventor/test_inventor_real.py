"""The reader against the real Inventor, with an invented robot whose values are worked out by hand here.

    python -m pytest -m inventor

Needs a Windows PC with Inventor, signed in, and takes some minutes. Inventor may be open: these tests start
their own and end only those. `test_inventors_of_others_still_run` checks that.
"""

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from invented_robot import ACROSS, BORE, BOXES, LENGTH

from plank.host.extract.child import Request
from plank.host.extract.watchdog import READER, Watchdog
from plank.host.inventor.cleanup import Notes, clean_up
from plank.host.inventor.processes import running_inventors
from plank.shared.edits import EditOrder
from plank.shared.schema import NotExtracted, canonical_json

MAKER = Path(__file__).with_name("invented_robot.py")
TOP = "27ABC Robot/27ABC-000 Robot.iam"
LIMIT = 240  # seconds for one start of Inventor


def inventor_is_installed() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Inventor.Application\CLSID"))
        return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.inventor,
    pytest.mark.skipif(not inventor_is_installed(), reason="Inventor is not installed on this computer"),
]


@pytest.fixture(scope="module", autouse=True)
def others():
    """The Inventors that were open before. They may be a person's, with unsaved work."""
    return running_inventors()


def run_maker(action: str, folder: Path) -> dict:
    try:
        subprocess.run([sys.executable, str(MAKER), action, str(folder)], check=True, timeout=LIMIT)
    finally:
        clean_up(folder / "notes.json")  # does nothing after a run that ended well
    return json.loads((folder / f"{action}.json").read_text(encoding="utf-8"))


def hashes(folder: Path) -> dict[str, str]:
    files = [file for file in folder.rglob("*") if file.suffix in (".ipt", ".iam")]
    return {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in files}


@pytest.fixture(scope="module")
def robot(tmp_path_factory, others):
    """The folder of the invented robot, and the density that Inventor gives its material."""
    folder = tmp_path_factory.mktemp("made")
    return folder, run_maker("make", folder)["density"]


def request_for(robot, folder: Path, request) -> Request:
    return Request(
        workspace=str(robot[0]),
        top_assembly=TOP,
        convention=request.getfixturevalue("convention"),
        gear_words=request.getfixturevalue("gear_words"),
        shape_cache=str(folder / "shapes"),
    )


_readings = {}  # one reading serves most tests, because each costs a start of Inventor


@pytest.fixture
def found(robot, tmp_path_factory, request):
    if not _readings:
        folder = tmp_path_factory.mktemp("read")
        before = hashes(robot[0])
        for number in ("first", "second"):  # the second takes the shapes from the cache
            answer = Watchdog(folder, LIMIT).read(request_for(robot, folder, request), lambda: None)
            assert answer.reading, answer.problem
            _readings[number] = answer
        _readings["files unchanged"] = before == hashes(robot[0])
    return _readings


@pytest.fixture
def reading(found):
    return found["first"].reading


def document(reading, name):
    return next(d for d in reading.documents if d.file_name == name)


def place(reading, *path):
    return next(o for o in reading.occurrences if o.path == path)


# --- Values ---


def by_hand(density: float):
    """Mass in kg, centre in mm, and the inertia matrix in kg*mm2 around the centre, from the three boxes."""
    sizes = [[high - low for low, high in zip(*box)] for box in BOXES]
    middles = [[(high + low) / 2 for low, high in zip(*box)] for box in BOXES]
    masses = [x * y * z * density / 1000 for x, y, z in sizes]
    total = sum(masses)
    centre = [sum(m * middle[i] for m, middle in zip(masses, middles)) / total for i in range(3)]

    def integral(i, j):
        own = [m * size[i] ** 2 / 12 if i == j else 0 for m, size in zip(masses, sizes)]
        moved = [m * (mid[i] - centre[i]) * (mid[j] - centre[j]) for m, mid in zip(masses, middles)]
        return 100 * sum(own + moved)

    squares = [integral(i, i) for i in range(3)]
    inertia = {
        "xx": squares[1] + squares[2],
        "yy": squares[0] + squares[2],
        "zz": squares[0] + squares[1],
        "xy": -integral(0, 1),
        "yz": -integral(1, 2),
        "xz": -integral(0, 2),
    }
    return total, [10 * c for c in centre], inertia


def test_mass_centre_and_inertia_agree_with_a_hand_calculation(robot, reading):
    mass, centre, inertia = by_hand(robot[1])
    read = document(reading, "27ABC-100-001 Block.ipt").mass
    assert read.overridden is False
    assert read.mass_kg == pytest.approx(mass, rel=1e-4)
    assert read.center_of_mass_mm == pytest.approx(centre, rel=1e-4)
    assert read.inertia_kg_mm2.model_dump() == pytest.approx(inertia, rel=1e-4)


def test_positions_at_every_depth(reading):
    assert place(reading, "Moved").transform.translation_mm == pytest.approx((200, -30, 15))
    inside = next(o for o in reading.occurrences if o.path[0] == "Arm" and len(o.path) == 2)
    assert inside.transform.translation_mm == pytest.approx((150, 0, 0))


def test_parameters_of_each_kind(reading):
    value = {p.name: p.value for p in document(reading, "27ABC-100-001 Block.ipt").parameters}
    assert value == {
        "PlateThickness": pytest.approx(6.35),
        "ArmAngle": pytest.approx(90),
        "Payload": pytest.approx(2),
        "Teeth": 18,
        "Finish": "Black",
        "Painted": True,
    }


def test_the_part_number_is_read(reading):
    assert document(reading, "27ABC-100-001 Block.ipt").properties["Part Number"] == "27ABC-100-001"


def test_the_shape_of_a_hex_shaft(reading):
    (axis,) = document(reading, "27ABC-100-002 Shaft.ipt").axes
    assert [(f.count, f.hole) for f in axis.flats] == [(6, False)]
    assert axis.flats[0].across_mm == pytest.approx(10 * ACROSS, abs=1e-3)
    assert [c.hole for c in axis.cylinders] == [True]
    assert axis.cylinders[0].radius_mm == pytest.approx(10 * BORE)
    assert axis.end_mm - axis.start_mm == pytest.approx(10 * LENGTH)


def test_a_joint_names_both_sides(reading):
    (joint,) = document(reading, "27ABC-000 Robot.iam").joints
    assert (joint.name, joint.type) == ("Hinge", "rotational")
    assert {joint.occurrence_a, joint.occurrence_b} == {("Hinged",), ("Still",)}


# --- Placements without a usable file ---


def test_missing_suppressed_and_virtual_parts(reading):
    assert sorted((m.name, m.placements) for m in reading.missing_files) == [
        ("27ABC-100-003 Lost.ipt", 1),
        ("27ABC-300 Lost Arm.iam", 1),
    ]
    for name, words in (("Lost", "is missing"), ("Lost Arm", "is missing"), ("Glue", "virtual component")):
        used = place(reading, name).document
        assert isinstance(used, NotExtracted)
        assert words in used.not_extracted
    assert "Switched off" not in {o.path[0] for o in reading.occurrences}


# --- The job around it ---


def test_two_readings_give_the_same_bytes(found):
    assert canonical_json(found["first"].reading) == canonical_json(found["second"].reading)


def test_the_files_stay_as_they_were(found):
    assert found["files unchanged"]


def test_the_build_and_the_sign_in_are_told(found):
    assert found["first"].build
    assert found["first"].signed_in is True


def test_an_edit_changes_only_its_file_and_reads_back_what_inventor_holds(robot, tmp_path, request):
    """Milestone 6: the worker's copy gets the new values; every other file keeps its bytes."""
    copy = tmp_path / "copy"
    shutil.copytree(robot[0], copy)
    before = hashes(copy)
    block = "27ABC-100-001 Block.ipt"
    order = EditOrder.model_validate({"proposal": 1, "operations": [
        {"op": "set_parameter", "file": block, "name": "PlateThickness", "value": "0.5", "unit": "in"},
        {"op": "set_parameter", "file": block, "name": "Finish", "value": "Red", "unit": "text"},
        {"op": "set_property", "file": block, "name": "Description", "value": "Invented block"},
    ]})  # fmt: skip
    edit = request_for((copy,), tmp_path, request).model_copy(update={"edit": order})
    answer = Watchdog(tmp_path, LIMIT).edit(edit, lambda: None)
    assert answer.read_back, answer.problem
    assert [item.value for item in answer.read_back] == ["0.5 in", '"Red"', "Invented block"]
    after = hashes(copy)
    assert {name for name in before if before[name] != after.get(name)} == {block}

    read = Watchdog(tmp_path / "again", LIMIT).read(request_for((copy,), tmp_path, request), lambda: None)
    edited = document(read.reading, block)
    assert {p.name: p.value for p in edited.parameters}["PlateThickness"] == pytest.approx(12.7)
    assert {p.name: p.value for p in edited.parameters}["Finish"] == "Red"
    assert edited.properties["Description"] == "Invented block"


def test_a_feature_that_inventor_cannot_compute_is_noticed(tmp_path, request):
    """Inventor gives no error for one, only another mass. Reading tells it, and an edit may not cause it."""
    made = run_maker("broken", tmp_path)
    assert made["wrong mass"] > made["mass"]  # its corners are not round
    folder = tmp_path / "27ABC Robot"
    ask = request_for((tmp_path,), tmp_path, request)
    read = Watchdog(tmp_path / "read", LIMIT).read(ask, lambda: None)
    assert read.broken == {"27ABC Robot/27ABC-100-002 Bad.ipt": 1}

    def edit(file, value):
        change = {"op": "set_parameter", "file": file, "name": "Corner", "value": value, "unit": "mm"}
        order = EditOrder.model_validate({"proposal": 1, "operations": [change]})
        return Watchdog(tmp_path / "edit", LIMIT).edit(ask.model_copy(update={"edit": order}), lambda: None)

    before = hashes(folder)
    refused = edit("27ABC-100-001 Good.ipt", "50")
    assert refused.read_back is None and "can no longer compute 'Fillet" in refused.problem
    assert hashes(folder) == before
    assert edit("27ABC-100-002 Bad.ipt", "4").read_back[0].value == "4 mm"  # an edit can correct one
    assert Watchdog(tmp_path / "read", LIMIT).read(ask, lambda: None).broken == {}


def test_rules_in_files_do_not_run(tmp_path):
    result = run_maker("rules", tmp_path)
    assert result["switched on"], "the rule never ran, so this test shows nothing"
    assert not result["as the reader leaves it"]
    assert result["on a change, switched on"] and not result["on a change, as the reader leaves it"]


def test_a_parameter_that_a_rule_uses_is_not_edited(tmp_path, request):
    """The rule does not run, so what it sets would stay old."""
    run_maker("rules", tmp_path)

    def edit(name):
        change = {
            "op": "set_parameter",
            "file": "27ABC-100-010 Ruled.ipt",
            "name": name,
            "value": "7",
            "unit": "mm",
        }
        order = EditOrder.model_validate({"proposal": 1, "operations": [change]})
        ask = request_for((tmp_path,), tmp_path, request).model_copy(update={"edit": order})
        return Watchdog(tmp_path / "edit", LIMIT).edit(ask, lambda: None)

    before = hashes(tmp_path)
    assert "rule 'Follow'" in edit("Width").problem and hashes(tmp_path) == before
    assert edit("Free").read_back[0].value == "7 mm"


def test_a_reference_part_does_not_count_in_the_mass_of_its_assembly(tmp_path):
    """What CAD.md says about such parts depends on this."""
    mass = run_maker("reference", tmp_path)
    assert mass["both"] == pytest.approx(2 * mass["one"])
    assert mass["second as reference"] == pytest.approx(mass["one"])


def test_a_reader_killed_at_any_moment_leaves_no_inventor(robot, tmp_path, request):
    job = request_for(robot, tmp_path, request)
    for number, moment in enumerate((known, opened)):
        folder = tmp_path / str(number)
        folder.mkdir()
        (folder / "request.json").write_text(job.model_dump_json(), encoding="utf-8")
        before = running_inventors()
        process = subprocess.Popen([*READER, "read", str(folder)], stdin=subprocess.PIPE)
        try:
            last = time.monotonic() + LIMIT
            while not moment(folder / "notes.json") and process.poll() is None and time.monotonic() < last:
                time.sleep(0.05)
            assert process.poll() is None, "it ended before it could be killed"
        finally:
            process.kill()
            process.wait()
            process.stdin.close()
            clean_up(folder / "notes.json")
        clean_up(folder / "notes.json")
        assert [i for i in running_inventors() if i.by_program and i not in before] == []
        assert not (robot[0] / "PlankHost.ipj").exists()


def notes_in(file: Path) -> Notes:
    try:
        return Notes.model_validate_json(file.read_bytes())
    except OSError:
        return Notes()


def known(file: Path) -> bool:
    return notes_in(file).inventor is not None


def opened(file: Path) -> bool:
    return notes_in(file).project_file is not None


def test_a_killed_reader_takes_its_inventor_with_it(robot, tmp_path, request):
    """Nobody cleans up here: a worker that was killed may not start again for days."""
    (tmp_path / "request.json").write_text(
        request_for(robot, tmp_path, request).model_dump_json(), encoding="utf-8"
    )
    process = subprocess.Popen([*READER, "read", str(tmp_path)], stdin=subprocess.PIPE)
    notes = tmp_path / "notes.json"
    try:
        last = time.monotonic() + LIMIT
        while not opened(notes) and process.poll() is None and time.monotonic() < last:
            time.sleep(0.05)
        ours = notes_in(notes).inventor
        assert ours in running_inventors()
        process.kill()
        process.wait()
        last = time.monotonic() + 15
        while ours in running_inventors() and time.monotonic() < last:
            time.sleep(0.5)
        assert ours not in running_inventors()
    finally:
        process.kill()
        process.stdin.close()
        clean_up(notes)  # takes the project off Inventor's list


def test_inventors_of_others_still_run(others):
    """Last in the file. Fails also if a person closed theirs during the tests: then run it again."""
    assert all(inventor in running_inventors() for inventor in others)


@pytest.fixture
def project_list(tmp_path):
    """Making an Inventor project writes a shortcut beside this person's own ones. Put back what was there."""
    import win32com.client

    app = win32com.client.DispatchEx("Inventor.Application")
    folder = Path(app.FileOptions.ProjectsPath)
    app.Quit()
    del app  # letting go of it later, when Inventor has ended, prints a frightening message
    before = {file: file.read_bytes() for file in folder.glob("Plank*.lnk")}
    yield
    for file in folder.glob("Plank*.lnk"):
        if file not in before:
            file.unlink()
    for file, data in before.items():
        file.write_bytes(data)


def test_the_check_on_a_designers_pc(robot, others, project_list, tmp_path):
    """The file manager's own reader, before a push. It must only look."""
    from plank.client.inventor import read_references
    from plank.client.progress import Progress

    workspace = tmp_path / "CAD"
    shutil.copytree(robot[0] / "27ABC Robot", workspace / "27ABC Robot")
    before = hashes(workspace)
    reading = read_references(workspace, workspace / TOP, Progress())
    used = {Path(path).name for path in reading.used}
    assert Path(TOP).name in used and used <= before.keys()
    missing = {Path(file.path).name for file in reading.missing}
    assert missing == {"27ABC-100-003 Lost.ipt", "27ABC-300 Lost Arm.iam"} and not reading.unreadable
    assert reading.project_made and Path(reading.project_file).parent == workspace.resolve()
    assert hashes(workspace) == before
    assert running_inventors() == others


def test_a_project_file_for_a_new_pc(others, project_list, tmp_path):
    """After a first pull. The person's active Inventor project stays active."""
    from plank.client.inventor import make_project_file
    from plank.client.progress import Progress

    before = active_project()
    assert running_inventors() == others
    made = make_project_file(tmp_path, Progress())
    assert running_inventors() == others  # it waits until its own has closed
    assert Path(made) == tmp_path / "Plank.ipj" and Path(made).is_file()
    assert active_project() == before
    assert make_project_file(tmp_path, Progress()) is None  # it has one now


def active_project() -> str:
    import win32com.client

    app = win32com.client.DispatchEx("Inventor.Application")
    try:
        return app.DesignProjectManager.ActiveDesignProject.FullFileName
    finally:
        app.Quit()
        del app  # as in project_list
        until_closed()


def until_closed() -> None:
    last = time.monotonic() + 30
    while any(inventor.by_program for inventor in running_inventors()) and time.monotonic() < last:
        time.sleep(0.5)


def test_unsaved_work_is_found(robot, others, tmp_path):
    """Asks a running Inventor, as a push does. The one here stands for the designer's own."""
    import win32com.client

    from plank.client.inventor import files_in_inventor, unsaved_in_inventor

    if others:
        pytest.skip("an Inventor is open, and with two the file manager asks neither")
    shutil.copytree(robot[0] / "27ABC Robot", tmp_path / "27ABC Robot")
    parts = sorted((tmp_path / "27ABC Robot").rglob("*.ipt"))[:2]
    app = win32com.client.DispatchEx("Inventor.Application")
    try:
        app.SilentOperation = True
        changed, _ = [app.Documents.Open(str(part), False) for part in parts]
        assert files_in_inventor() >= {part.resolve() for part in parts}
        assert unsaved_in_inventor() == set()
        changed.ComponentDefinition.Parameters.UserParameters.AddByExpression("PLANK_TEST", "1 in", "in")
        assert unsaved_in_inventor() == {parts[0].resolve()}
        changed.Save2(False)
        assert unsaved_in_inventor() == set()
    finally:
        changed = _ = None  # as in project_list, but before it closes
        app.Documents.CloseAll()
        app.Quit()
        del app
        until_closed()
