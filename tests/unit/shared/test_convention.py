import pytest
from pydantic import ValidationError

from plank.shared.convention import Convention, category_of, check_convention
from plank.shared.extraction import CadReading, Document, Occurrence, Parameter
from plank.shared.schema import NotExtracted, canonical_json

ROBOT = "27ABC Robot"
TOP = f"{ROBOT}/27ABC-000 Robot.iam"
MOTOR = "FRC Parts Library/Electronics/Motors/M.ipt"
SENSOR = "FRC Parts Library/Electronics/Sensors/S.ipt"
KINDS = {"ul": "none", "Text": "text", "in": "length", "deg": "angle", "kg": "mass", "mm^2": "other"}


def param(name, value, unit="ul"):
    return Parameter(name=name, expression=str(value), unit=unit, kind=KINDS[unit], value=value)


def doc(path, *parameters, material="Steel", overridden=False, state=None):
    unread = NotExtracted(not_extracted="not needed in this test")
    return Document(
        path=path,
        model_state=state,
        kind="assembly" if path.endswith(".iam") else "part",
        sha256="0" * 64,
        material=None if path.endswith(".iam") else material,
        mass={
            "mass_kg": 1,
            "overridden": overridden,
            "center_of_mass_mm": unread,
            "inertia_kg_mm2": unread,
        },
        parameters=list(parameters),
    )


def place(document, *path):
    return Occurrence(path=path, document=document, transform=NotExtracted(not_extracted="not needed"))


def check(convention, *documents, top=None, placed=(), missing=()):
    top = top or doc(TOP)
    reading = CadReading(
        top_assembly=top.key,
        documents=[top, *documents],
        occurrences=list(placed),
        missing_files=list(missing),
    )
    return [(v.rule, v.message) for v in check_convention(reading, convention)]


def rules(found):
    return [rule for rule, _ in found]


def project(name):
    return f"{ROBOT}/{name}"


# Fixture robot


def test_fixture_robot_has_exactly_its_planned_faults(reading, convention):
    assert [v.rule for v in check_convention(reading, convention)] == [
        "missing-file",
        "missing-parameter",
        "no-material",
        "undescribed-part",
    ]


def test_correct_project_has_no_violations(convention):
    assert (
        check(convention, doc(project("27ABC-200 Intake.iam")), doc(project("27ABC-200-001 Plate.ipt"))) == []
    )


# File names


@pytest.mark.parametrize(
    ("name", "rule"),
    [
        ("Plate.ipt", "file-name"),
        ("27ABC-200-001.ipt", "file-name"),  # no description
        ("27XYZ-200-001 Plate.ipt", "project-code"),
        ("27ABC-200 Plate.ipt", "part-number"),
        ("27ABC-200 Plate.IPT", "part-number"),
    ],
)
def test_bad_file_names(convention, name, rule):
    assert rules(check(convention, doc(project(name)))) == [rule]


def test_library_names_are_not_checked(convention):
    assert check(convention, doc("FRC Parts Library/Bolts/any old name.ipt")) == []


def test_top_assembly_number(convention):
    assert rules(check(convention, top=doc(project("27ABC-100 Robot.iam")))) == ["file-name"]


def test_two_files_with_one_number(convention):
    found = check(convention, doc(project("27ABC-200-001 A.ipt")), doc(project("27ABC-200-001 B.ipt")))
    assert rules(found) == ["repeated-number"]


def test_one_file_in_two_model_states_is_one_file(convention):
    path = project("27ABC-200-001 A.ipt")
    assert check(convention, doc(path, state="Open"), doc(path, state="Closed")) == []
    generic = [doc(path, state=s, material="Generic") for s in ("Open", "Closed")]
    assert rules(check(convention, *generic)) == ["no-material"]


def test_same_file_name_in_two_folders(convention):
    found = check(convention, doc("FRC Parts Library/a/Bolt.ipt"), doc("FTC Parts Library/b/bolt.ipt"))
    assert rules(found) == ["repeated-file-name"]


def test_overridden_mass_does_not_need_a_material(convention):
    path = project("27ABC-200-001 A.ipt")
    assert check(convention, doc(path, material="Generic", overridden=True)) == []


# Parameters


def in_arm(*parameters):
    return doc(project("27ABC-300 Arm.iam"), *parameters)


@pytest.mark.parametrize(
    "good",
    [
        [param("MOTOR_ARM_PORT", 5.0)],
        [param("MOTOR_ARM_PORT", 0.0)],
        [param("MOTOR_ARM_PORT", "armMotor", "Text"), param("MOTOR_ARM_RATIO", 60.0)],
        [param("MOTOR_LEFT_ARM_PORT", 5.0)],  # the NAME may contain "_"
        [param("LIMIT_ARM_MIN", -10.0, "deg"), param("LIMIT_ARM_MAX", 90.0, "deg")],
        [param("LIMIT_LIFT_MIN", 0.0, "in"), param("LIMIT_LIFT_MAX", 90.0, "in")],
        [param("width", 5.0, "in"), param("MOTOR_PORT", 1.5)],  # not ours
        [param("MOTOR_A_PORT", 5.0), param("SENSOR_A_PORT", 5.0)],  # motors and sensors count separately
    ],
)
def test_correct_parameters(convention, good):
    assert check(convention, in_arm(*good)) == []


@pytest.mark.parametrize(
    ("bad", "rule", "words"),
    [
        ([param("MOTOR_ARM_RATIO", 60.0)], "missing-parameter", "MOTOR_ARM_PORT"),
        ([param("MOTOR_ARM_PORT", "  ", "Text")], "parameter-value", "empty"),
        ([param("MOTOR_ARM_PORT", 5.5)], "parameter-value", "whole number"),
        ([param("MOTOR_ARM_PORT", -1.0)], "parameter-value", "whole number"),
        ([param("MOTOR_ARM_PORT", 5.0, "in")], "parameter-value", "unit 'in'"),
        ([param("WHEEL_REAR_DIAMETER", 4.0)], "parameter-value", "should be length"),
        ([param("LIMIT_A_MIN", 9.0, "deg"), param("LIMIT_A_MAX", 1.0, "deg")], "limit-order", "wrong way"),
        ([param("LIMIT_A_MIN", 1.0, "in"), param("LIMIT_A_MAX", 9.0, "deg")], "limit-order", "length and a"),
        ([param("WHEEL_REAR_DIAMETER", 0.0, "in")], "parameter-value", "more than 0"),
        (
            [param("WHEEL_REAR_DIAMETER", NotExtracted(not_extracted="COM error"), "in")],
            "parameter-value",
            "COM error",
        ),
        (
            [param("WHEEL_REAR_DIAMETER", NotExtracted(not_extracted="unit"), "mm^2")],
            "parameter-value",
            "'mm^2'",
        ),
        ([param("Motor_Arm_Port", 5.0)], "parameter-name", "capitals"),
        ([param("MOTOR_A_PORT", 5.0), param("MOTOR_B_PORT", 5.0)], "shared-value", "A, B"),
        ([param("MOTOR_A_PORT", 5.0), param("MOTOR_B_PORT", "5", "Text")], "shared-value", "A, B"),
    ],
)
def test_wrong_parameters(convention, bad, rule, words):
    found = check(convention, in_arm(*bad))
    assert rules(found) == [rule]
    assert words in found[0][1]


def test_same_parameter_in_two_files(convention):
    def two(a, b):
        return check(
            convention,
            in_arm(param("MOTOR_ARM_PORT", a)),
            doc(project("27ABC-300-001 Plate.ipt"), param("MOTOR_ARM_PORT", b)),
        )

    assert two(5.0, 5.0) == []
    assert rules(two(5.0, 6.0)) == ["conflicting-parameter"]


def test_which_files_need_a_check_out(convention):
    needs = convention.files.needs_check_out
    assert needs("27ABC-000 Robot.iam") and needs("a/OldVersions.ipt") and needs("a/My OldVersions/x.ipt")
    assert not needs("OldVersions/x.0001.ipt") and not needs("a/oldversions/b/x.ipt")


def test_library_parameters_are_ignored(convention):
    assert check(convention, doc("FRC Parts Library/x.ipt", param("MOTOR_ARM_RATIO", 1.0))) == []


def test_expected_names(convention):
    wanted = convention.model_copy(update={"expected": {"MOTOR": ["ARM", "LIFT"]}})
    found = check(wanted, in_arm(param("MOTOR_ARM_PORT", 5.0)))
    assert rules(found) == ["missing-expected"]
    assert "MOTOR_LIFT" in found[0][1]


# Counting library motors and sensors


def test_every_placed_motor_needs_parameters(convention):
    placed = [place(MOTOR, "M:1"), place(MOTOR, "M:2"), place(SENSOR, "S:1")]
    arm = in_arm(param("MOTOR_ARM_PORT", 5.0), param("SENSOR_ARM_PORT", 1.0))
    found = check(convention, doc(MOTOR), doc(SENSOR), arm, placed=placed)
    assert found == [("undescribed-part", "2 motor(s) placed, but only 1 described by parameters")]


def test_motor_made_of_parts_counts_once(convention):
    whole = "FRC Parts Library/Electronics/Motors/Big.iam"
    inside = "FRC Parts Library/Electronics/Motors/Rotor.ipt"
    placed = [place(whole, "Big:1"), place(inside, "Big:1", "Rotor:1"), place(inside, "Big:1", "Rotor:2")]
    found = check(convention, doc(whole), doc(inside), placed=placed)
    assert found == [("undescribed-part", "1 motor(s) placed, but only 0 described by parameters")]


def test_motor_inside_a_mount_assembly_still_counts(convention):
    mount = "FRC Parts Library/Electronics/Motors/Motor Mount.iam"
    placed = [place(mount, "Mount:1"), place(MOTOR, "Mount:1", "M:1")]
    assert rules(check(convention, doc(mount), doc(MOTOR), placed=placed)) == ["undescribed-part"]


def test_things_in_the_motor_folder_that_are_not_motors(convention):
    pinion = "FRC Parts Library/Electronics/Motors/10T Pinion.ipt"
    assert check(convention, doc(pinion), placed=[place(pinion, "P:1")]) == []


# Measured mass


def with_mass(convention, excludes=None, unit="kg", mass=50.0):
    parameters = [param("MEASURED_MASS", mass, unit)]
    if excludes is not None:
        parameters.append(param("MEASURED_MASS_EXCLUDES", excludes, "Text"))
    others = [doc(project("27ABC-110 Bumpers.iam")), doc("FRC Parts Library/Battery.ipt")]
    return check(convention, *others, top=doc(TOP, *parameters))


@pytest.mark.parametrize("excludes", ["none", "None", "27ABC-110 Bumpers; Battery", "bumpers;", "Battery"])
def test_correct_measured_mass(convention, excludes):
    assert with_mass(convention, excludes) == []


def test_wrong_measured_mass(convention):
    assert rules(with_mass(convention)) == ["missing-parameter"]
    assert rules(with_mass(convention, "")) == ["parameter-value"]
    assert rules(with_mass(convention, "Batery; Bumpers")) == ["unknown-part"]
    assert rules(with_mass(convention, "none", unit="in")) == ["parameter-value"]
    assert rules(with_mass(convention, "none", mass=0.0)) == ["parameter-value"]


# The configuration


def test_order_of_input_does_not_matter(reading, convention):
    backwards = CadReading.model_construct(
        **dict(reading) | {"documents": reading.documents[::-1], "occurrences": reading.occurrences[::-1]}
    )
    assert check_convention(backwards, convention) == check_convention(reading, convention)


def test_another_company_can_use_other_names(convention):
    data = convention.model_dump(mode="json")
    data["files"] |= {"pattern": r"^(?P<description>ACME .+)$", "part_number_required": []}
    data["groups"]["PUMP"] = {"FLOW": {"unit": "none"}, "VALVE": {"unit": "none"}}
    acme = Convention.model_validate(data)
    top = doc("Press/ACME Press.iam", param("PUMP_MAIN_FLOW", 3.0))
    assert check(acme, top=top) == [("missing-parameter", "missing required parameter 'PUMP_MAIN_VALVE'")]


def test_convention_can_be_sent_to_the_host(convention):
    assert Convention.model_validate_json(canonical_json(convention)) == convention


@pytest.mark.parametrize(
    "change",
    [
        {"expected": {"MOTER": ["ARM"]}},
        {"name_facts": {"teeth": r"\d+T"}},  # no group named "value"
        {"name_facts": {"teeth": "("}},  # not a valid pattern
        {"libraries": {"folders": [], "categories": {"pump": []}}},
        {"top_assembly_parameters": {"A": {"unit": "mass", "needs": "B"}}},
    ],
)
def test_mistakes_in_the_configuration_are_refused(convention, change):
    with pytest.raises(ValidationError):
        Convention.model_validate(convention.model_dump(mode="json") | change)


# Facts in file names


@pytest.mark.parametrize(
    ("name", "facts"),
    [
        (
            "10T Steel Spur Gear (20DP, 12T CD, Falcon Bore)",
            {"teeth": [10], "diametral_pitch": [20], "center_distance_teeth": [12]},
        ),
        ("50T-27T Double Gear (20DP)", {"teeth": [50, 27], "diametral_pitch": [20]}),
        ("27ABC-500-018 Hood 10T Gear 20DP.ipt", {"teeth": [10], "diametral_pitch": [20]}),
        ("0.8 MOD 24 Tooth Gear", {"teeth": [24], "module_mm": [0.8]}),
        ("Main Plate", {}),
    ],
)
def test_facts_in_names(convention, name, facts):
    assert convention.facts_in_name(name) == facts


def test_a_top_parameter_in_small_letters_is_reported(reading, convention):
    top = next(d for d in reading.documents if d.key == reading.top_assembly)
    top.parameters[:] = [p.model_copy(update={"name": p.name.lower()}) for p in top.parameters]
    messages = [v.message for v in check_convention(reading, convention) if v.rule == "parameter-name"]
    assert "parameter 'measured_mass' is not used, because it is not in capitals" in messages


def test_a_library_folder_with_other_capitals_is_the_same_folder(convention):
    assert category_of("frc parts library/Electronics/Motors/M.ipt", convention) == "motor"
