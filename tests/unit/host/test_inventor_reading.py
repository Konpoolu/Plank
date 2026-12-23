import hashlib

import pytest
from fake_com import (
    ASSEMBLY,
    BUSY,
    GONE,
    ComError,
    Several,
    Thing,
    document,
    mass,
    parameter,
    placed,
    placed_but_missing,
    property_set,
)

from plank.host.inventor import calls
from plank.host.inventor.calls import Attempts
from plank.host.inventor.editing import apply_and_check, refuse_ruled
from plank.host.inventor.reader import InventorError
from plank.host.inventor.reading import CUSTOM, DESIGN, SUMMARY, read_assembly
from plank.host.inventor.shape_cache import ShapeCache
from plank.shared.edits import EditOrder
from plank.shared.extraction import Document
from plank.shared.schema import NotExtracted


@pytest.fixture(autouse=True)
def _forget_ids(monkeypatch):
    monkeypatch.setattr(calls, "_ids", {})  # the fakes' numbers must never reach the real Inventor


@pytest.fixture
def robot(tmp_path):
    return tmp_path / "27ABC Robot"


def read(top, workspace, sign=1):
    return read_assembly(top, workspace, ShapeCache(None), sign)[0]


def assembly(file, *occurrences, **more):
    return document(file, ASSEMBLY, Occurrences=Several(*occurrences), **more)


def reason(value):
    assert isinstance(value, NotExtracted)
    return value.not_extracted


def feature(name, health=11778):
    return Thing(Name=name, HealthStatus=health)


def test_parts_of_the_design_with_failed_features_are_told(robot, tmp_path):
    """Inventor gives no error and a wrong mass (tried 2026-12-21)."""
    good = document(robot / "Good.ipt", Features=Several(feature("Hole1"), feature("Off", 11784)))
    bad = document(robot / "Bad.ipt", Features=Several(feature("Hole1", 11783), feature("Fillet1", 11780)))
    odd = document(robot / "Odd.ipt", Features=ComError())  # not worth losing the reading for
    bought = document(tmp_path / "Library" / "Bolt.ipt", Features=Several(feature("Thread", 11783)))
    used = [placed(f"{n}:1", part) for n, part in enumerate((good, bad, odd, bought))]
    reading, broken = read_assembly(
        assembly(robot / "27ABC-000 Robot.iam", *used), tmp_path, ShapeCache(None), 1
    )
    assert broken == {"27ABC Robot/Bad.ipt": 2} and len(reading.documents) == 5


class Breaking(Thing):
    """A part whose features fail while its value is above a limit."""

    def __init__(self, **values):
        super().__init__()
        self.values = {name: Thing(Name=name, Expression="", HealthStatus=11778) for name in values}
        self.limits = values

    @property
    def ComponentDefinition(self):  # noqa: N802, the name is Inventor's
        def health(name):
            size = self.values[name].Expression.split(" ")[0]
            return 11783 if size and float(size) > self.limits[name] else 11778

        features = Several(
            feature("Always broken", 11783), *(feature(f"By {n}", health(n)) for n in self.values)
        )
        own = Thing(Item=lambda name: self.values[name])
        parameters = Several()
        parameters.UserParameters = own
        return Thing(Features=features, Parameters=parameters)

    def Update(self):  # noqa: N802
        pass


def test_an_edit_that_breaks_a_feature_is_refused():
    def change(name, value):
        operation = {"op": "set_parameter", "file": "Plate.ipt", "name": name, "value": value, "unit": "mm"}
        return EditOrder.model_validate({"proposal": 1, "operations": [operation]}).operations[0]

    part = Breaking(Corner=20, Width=100)
    assert apply_and_check(part, [(0, change("Corner", "5"))])[0].value == "5 mm"  # it was broken before
    with pytest.raises(InventorError, match="no longer compute 'By Corner' in 'Plate.ipt'"):
        apply_and_check(part, [(0, change("Corner", "50")), (1, change("Width", "80"))])


def test_a_parameter_that_a_rule_uses_is_not_edited():
    def change(name):
        operation = {"op": "set_parameter", "file": "Plate.ipt", "name": name, "value": "5", "unit": "mm"}
        return [(0, EditOrder.model_validate({"proposal": 1, "operations": [operation]}).operations[0])]

    rules = [Thing(Name="Sizes", Text='Width = Parameter("Depth") * 2\nIf holes > 3 Then Thick_2 = 1')]
    for name in ("Width", "depth", "Holes"):
        with pytest.raises(InventorError, match=f"rule 'Sizes' in 'Plate.ipt' uses '{name}'"):
            refuse_ruled(rules, change(name))
    refuse_ruled(rules, change("Thick"))
    refuse_ruled(None, change("Width"))


# --- Placements ---


def test_every_depth_is_read_and_positions_are_in_mm(robot, tmp_path):
    plate = document(robot / "27ABC-100-001 Plate.ipt")
    arm = assembly(robot / "27ABC-100 Arm.iam", placed("Plate:1", plate))
    top = assembly(
        robot / "27ABC-000 Robot.iam",
        placed("Arm:1", arm, x=1, below=[placed("Plate:1", plate, x=2.5)]),
        placed("Arm:2", arm, x=3, below=[placed("Plate:1", plate, x=4)]),
    )
    result = read(top, tmp_path)
    assert result.top_assembly == "27ABC Robot/27ABC-000 Robot.iam"
    assert {o.path: o.transform.translation_mm[0] for o in result.occurrences} == {
        ("Arm:1",): 10,
        ("Arm:1", "Plate:1"): 25,
        ("Arm:2",): 30,
        ("Arm:2", "Plate:1"): 40,
    }
    assert len(result.documents) == 3  # each file once, however often it is placed
    contents = (robot / "27ABC-100-001 Plate.ipt").read_bytes()
    read_plate = next(d for d in result.documents if d.file_name == "27ABC-100-001 Plate.ipt")
    assert read_plate.sha256 == hashlib.sha256(contents).hexdigest()


def test_a_suppressed_part_and_everything_below_it_is_left_out(robot, tmp_path):
    plate = document(robot / "27ABC-100-001 Plate.ipt")
    arm = assembly(robot / "27ABC-100 Arm.iam")
    top = assembly(
        robot / "27ABC-000 Robot.iam",
        placed("Arm:1", arm, below=[placed("Plate:1", plate)], suppressed=True),
        placed("Plate:2", plate, suppressed=True),
    )
    result = read(top, tmp_path)
    assert result.occurrences == []
    assert [d.file_name for d in result.documents] == ["27ABC-000 Robot.iam"]


def test_a_missing_part_is_named_and_its_mass_of_0_is_never_used(robot, tmp_path):
    lost = r"D:\Somebody\27ABC-100-002 Lost.ipt"
    top = assembly(
        robot / "27ABC-000 Robot.iam", placed_but_missing("Lost:1", lost), placed_but_missing("Lost:2", lost)
    )
    result = read(top, tmp_path)
    assert [(m.name, m.placements) for m in result.missing_files] == [("27ABC-100-002 Lost.ipt", 2)]
    for occurrence in result.occurrences:
        assert reason(occurrence.document) == "the file '27ABC-100-002 Lost.ipt' is missing"
    assert len(result.documents) == 1
    assert "Somebody" not in result.model_dump_json()  # the saved path belongs to someone's PC


def test_a_missing_sub_assembly_does_not_stop_the_rest(robot, tmp_path):
    plate = document(robot / "27ABC-100-001 Plate.ipt")
    top = assembly(
        robot / "27ABC-000 Robot.iam",
        placed_but_missing("Arm:1", r"D:\Old\27ABC-100 Arm.iam<Short>"),
        placed("Plate:1", plate),
    )
    result = read(top, tmp_path)
    assert result.missing_files[0].name == "27ABC-100 Arm.iam"
    assert [o.path for o in result.occurrences] == [("Arm:1",), ("Plate:1",)]


def test_a_virtual_component_has_no_file(robot, tmp_path):
    top = assembly(robot / "27ABC-000 Robot.iam", placed("Glue:1", Definition=Thing(Type=100675072)))
    result = read(top, tmp_path)
    assert "virtual component" in reason(result.occurrences[0].document)
    assert result.missing_files == []


def test_two_model_states_of_one_file_are_two_documents(robot, tmp_path):
    file = robot / "27ABC-100-003 Shaft.ipt"
    short = document(file, state="Short", MassProperties=mass(1.0))
    long = document(file, state="Long", MassProperties=mass(3.0))
    top = assembly(
        robot / "27ABC-000 Robot.iam",
        placed("Shaft:1", short),
        placed("Shaft:2", long),
        placed("Shaft:3", short),
    )
    result = read(top, tmp_path)
    shafts = {d.model_state: d for d in result.documents if d.model_state}
    assert {state: d.mass.mass_kg for state, d in shafts.items()} == {"Short": 1, "Long": 3}
    assert shafts["Short"].sha256 == shafts["Long"].sha256
    assert result.occurrences[1].document == "27ABC Robot/27ABC-100-003 Shaft.ipt<Long>"


def test_a_file_from_outside_the_workspace_stops_the_reading(robot, tmp_path):
    workspace = tmp_path / "version"
    stranger = document(tmp_path / "elsewhere" / "27ABC-100-001 Plate.ipt")
    top = assembly(workspace / "27ABC-000 Robot.iam", placed("Plate:1", stranger))
    with pytest.raises(InventorError, match="elsewhere.*outside this version's folder"):
        read(top, workspace)


# --- Values ---


def values_of(tmp_path, **how):
    part = document(tmp_path / "27ABC" / "27ABC-100-001 Plate.ipt", **how)
    top = assembly(tmp_path / "27ABC" / "27ABC-000 Robot.iam", placed("Plate:1", part))
    return next(d for d in read(top, tmp_path).documents if d.kind == "part")


def test_mass_properties_are_converted(tmp_path):
    found = values_of(tmp_path).mass
    assert found.mass_kg == 2
    assert found.center_of_mass_mm == (10, 20, 30)
    inertia = found.inertia_kg_mm2
    assert (inertia.xx, inertia.yy, inertia.zz) == (100, 200, 300)
    assert (inertia.xy, inertia.yz, inertia.xz) == (-10, -20, -30)


def test_the_sign_turns_only_the_products_of_inertia(tmp_path):
    part = document(tmp_path / "27ABC" / "27ABC-000 Robot.iam", ASSEMBLY)
    inertia = read(part, tmp_path, sign=-1).documents[0].mass.inertia_kg_mm2
    assert (inertia.xx, inertia.yy, inertia.zz) == (100, 200, 300)
    assert (inertia.xy, inertia.yz, inertia.xz) == (10, 20, 30)


def test_one_bad_value_is_reported_with_its_reason_and_the_others_stay(tmp_path):
    broken = mass(Mass=ComError(text="The body is  broken"))
    found = values_of(tmp_path, MassProperties=broken, needs_update=True)
    assert reason(found.mass.mass_kg) == "Inventor could not give a mass: The body is broken (error 80004005)"
    assert found.mass.center_of_mass_mm == (10, 20, 30)
    assert found.needs_update
    assert "below 0" in reason(values_of(tmp_path, MassProperties=mass(-1.0)).mass.mass_kg)


def test_each_kind_of_parameter(tmp_path):
    found = values_of(
        tmp_path,
        parameters=[
            parameter("Length", 2.54, "in"),
            parameter("Angle", 3.141592653589793, "deg"),
            parameter("Mass", 0.5, "lbmass"),
            parameter("Teeth", 18.0, "ul"),
            parameter("Name", "Short", "Text"),
            parameter("Painted", True, "Boolean"),
            parameter("Force", 5.0, "N"),
            parameter("Old", 5.0, "mm", health=11780),
        ],
    ).parameters
    value = {p.name: p.value for p in found}
    assert (value["Length"], value["Angle"], value["Mass"], value["Teeth"]) == (25.4, 180, 0.5, 18)
    assert value["Name"] == "Short"
    assert value["Painted"] is True
    assert "does not know the unit 'N'" in reason(value["Force"])
    assert "out of date" in reason(value["Old"])


def test_only_useful_properties_are_kept_and_never_people(tmp_path):
    sets = [
        property_set(SUMMARY, ["Revision Number", "Author"], ["B", "A. Person"]),
        property_set(DESIGN, ["Part Number", "Designer", "Vendor"], ["27ABC-100-001", "A. Person", ""]),
        property_set(CUSTOM, ["", "Finish", "Checked by", "Weeks"], [None, "Black", "A. Person", 3]),
        property_set("{SOMETHING-ELSE}", ["Secret"], ["x"]),
    ]
    found = values_of(tmp_path, properties=sets).properties
    assert found == {"Revision Number": "B", "Part Number": "27ABC-100-001", "Finish": "Black", "Weeks": "3"}


def test_properties_that_cannot_be_read_give_the_reason(tmp_path):
    broken = Thing(InternalName=CUSTOM, GetPropertyInfo=ComError(text="Damaged"))
    found = values_of(tmp_path, properties=[broken])
    assert "Damaged" in reason(found.properties)
    assert Document.model_validate_json(found.model_dump_json()) == found  # and it stays a reason in a file


def test_joints_name_both_sides(tmp_path):
    arm = placed("Arm:1")
    arm.OccurrencePath = Several(arm)

    def joint(name, kind, health=11778, **sides):
        sides = {"OccurrenceOne": arm, "OccurrenceTwo": None} | sides
        return Thing(
            Name=name, Suppressed=False, HealthStatus=health, Definition=Thing(JointType=kind), **sides
        )

    off = Thing(Name="Off", Suppressed=True)
    broken = joint("Broken", 102402, OccurrenceOne=ComError())
    joints = Several(joint("Pivot", 102402), joint("Sick", 102403, health=11780), off, broken)
    top = assembly(tmp_path / "27ABC" / "27ABC-000 Robot.iam", Joints=joints)
    found = {j.name: j for j in read(top, tmp_path).documents[0].joints}
    assert found.keys() == {"Pivot", "Sick", "Broken"}
    assert (found["Pivot"].type, found["Pivot"].occurrence_a, found["Pivot"].occurrence_b) == (
        "rotational",
        ("Arm:1",),
        None,
    )
    assert "out of date" in found["Sick"].type
    assert found["Broken"].type.startswith("not extracted: ")


def test_the_order_in_which_inventor_lists_things_does_not_matter(robot, tmp_path):
    one, two = (document(robot / f"27ABC-100-00{n} Plate.ipt") for n in (1, 2))
    copies = [placed("One:1", one), placed("Two:1", two)]
    top = robot / "27ABC-000 Robot.iam"
    assert read(assembly(top, *copies), tmp_path) == read(assembly(top, *reversed(copies)), tmp_path)


# --- Failures that are about Inventor and not about the design ---


def test_inventor_stopping_in_the_middle_is_an_error_and_not_a_missing_value(tmp_path):
    with pytest.raises(InventorError, match="stopped while it was being read"):
        values_of(tmp_path, MassProperties=mass(Mass=ComError(GONE)))


def busy(times, code, value=2.0):
    """Refuses so many times and then answers."""
    left = [ComError(code)] * times

    def answer():
        if left:
            raise left.pop()
        return value

    return answer


@pytest.mark.parametrize("code", BUSY)
def test_a_busy_inventor_is_asked_again(tmp_path, monkeypatch, code):
    monkeypatch.setattr(calls.time, "sleep", lambda seconds: None)
    tensor = busy(3, code, (1.0, 2.0, 3.0, -0.1, -0.2, -0.3))
    patient = values_of(tmp_path, MassProperties=mass(Mass=busy(3, code), XYZMomentsOfInertia=tensor))
    assert patient == values_of(tmp_path)


def test_an_inventor_that_stays_busy_stops_the_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(calls, "PATIENCE", -1)
    with pytest.raises(InventorError, match="busy"):
        values_of(tmp_path, MassProperties=mass(Mass=ComError(BUSY[0])))


def fail():
    raise ComError()


def test_many_failures_of_one_kind_stop_the_reading():
    attempts = Attempts()
    for number in range(20):
        attempts.read("a mass", "part", fail if number < 11 else lambda: 1.0)
    with pytest.raises(InventorError, match="a mass for 11 of 20 items"):
        attempts.check()


def test_some_failures_do_not_stop_the_reading():
    attempts = Attempts()
    for number in range(20):
        attempts.read("a mass", "part", fail if number < 10 else lambda: 1.0)  # half of them
    for _ in range(9):
        attempts.read("a position", "part", fail)  # all, but few
    attempts.check()
