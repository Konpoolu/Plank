"""Which motor a NAME means, which ratio it gets, and what is reported."""

import pytest
from gear_robot import Part, gear, make_reading, motor, moved, number, spacing

from plank.shared.extraction import Parameter, RatioSource
from plank.shared.gears import check_ratios, work_out_drives
from plank.shared.schema import NotExtracted

ARM = "27ABC-300 Arm"
PLATE = Part("27ABC Robot/27ABC-300-001 Plate.ipt", (0, 90, 0), cylinders=((3.0, True),))


def arm(copy=1, shift=(0.0, 0.0, 0.0), **motor_settings) -> list[Part]:
    """An assembly with one motor and 6:1 gears."""
    parts = [
        motor((0, 0, 0), **motor_settings),
        gear("10T Gear (20DP, 12T CD)", (0, 0, 0)),
        gear("60T Gear (20DP)", (spacing(72), 0, 0)),
    ]
    return moved(parts, f"{ARM}:{copy}", shift=shift)


def plate(**parameters) -> list[Part]:
    return moved([Part(PLATE.file, PLATE.at, cylinders=PLATE.cylinders, parameters=parameters)], f"{ARM}:1")


@pytest.fixture
def named(convention, gear_words):
    """The named motors of a reading, and what is reported about it."""

    def find(*parts, **parameters):
        reading = make_reading(*parts, parameters=parameters)
        drives = work_out_drives(reading, convention, gear_words)
        return drives.motors, check_ratios(reading, drives, convention, gear_words)

    return find


def in_arm(**parameters) -> dict:
    return {ARM: parameters}


# --- The table "Which value is used"


@pytest.mark.parametrize("stated", [6.0, 6.02])
def test_a_parameter_the_gears_agree_with_is_confirmed(named, stated):
    (only,), reported = named(*arm(), **in_arm(MOTOR_ARM_RATIO=stated, MOTOR_ARM_PORT=5))
    assert (only.name, only.port, only.ratio) == ("ARM", 5.0, stated)
    assert (only.ratio_source, only.ratio_from_gears) == (RatioSource.CONFIRMED, 6.0)
    assert only.motor == (f"{ARM}:1", "Example Motor:1")
    assert reported == []


@pytest.mark.parametrize("stated", [5.0, 6.1, 1 / 6])
def test_a_parameter_the_gears_contradict_wins_and_is_reported(named, stated):
    (only,), (violation,) = named(*arm(), **in_arm(MOTOR_ARM_RATIO=stated))
    assert (only.ratio, only.ratio_source) == (stated, RatioSource.DISAGREES)
    assert (violation.rule, violation.file) == ("ratio-mismatch", "27ABC Robot/27ABC-300 Arm.iam")
    assert f"{stated:.4g}" in violation.message and "the gears give 6" in violation.message


@pytest.mark.parametrize("stated", [82.2, 6.1, 6.0, 5.99])
def test_the_gears_cannot_confirm_a_ratio_that_includes_the_motors_own_gearbox(named, stated):
    """6 may be right, if the gearbox is 1:1, or somebody forgot the gearbox. So it is not confirmed."""
    (only,), reported = named(*arm(name="435RPM Example"), **in_arm(MOTOR_ARM_RATIO=stated))
    assert (only.ratio, only.ratio_source, only.ratio_from_gears) == (stated, RatioSource.PARAMETER, 6.0)
    assert reported == []


@pytest.mark.parametrize("stated", [5.9, 1 / 6])
def test_the_whole_ratio_cannot_be_smaller_than_its_gears_alone(named, stated):
    (only,), (violation,) = named(*arm(name="435RPM Example"), **in_arm(MOTOR_ARM_RATIO=stated))
    assert only.ratio_source == RatioSource.DISAGREES
    assert "the gears give 6 after the motor's own gearbox" in violation.message


def test_a_parameter_counts_when_the_gears_give_nothing(named):
    (only,), reported = named(*arm()[:2], **in_arm(MOTOR_ARM_RATIO=12))
    assert (only.ratio, only.ratio_source) == (12.0, RatioSource.PARAMETER)
    assert isinstance(only.ratio_from_gears, NotExtracted)
    assert reported == []


def test_without_a_parameter_the_gears_count(named):
    (only,), _ = named(*arm(), **in_arm(MOTOR_ARM_PORT=5))
    assert (only.ratio, only.ratio_source) == (6.0, RatioSource.GEARS)


def test_with_neither_the_reason_is_given(named):
    (only,), _ = named(*arm()[:2], **in_arm(MOTOR_ARM_PORT=5))
    assert isinstance(only.ratio, NotExtracted)
    assert only.ratio_source is None


@pytest.mark.parametrize(
    "bad",
    [
        number("MOTOR_ARM_RATIO", 0),
        number("MOTOR_ARM_RATIO", -6),
        Parameter(name="MOTOR_ARM_RATIO", expression="6 in", unit="in", kind="length", value=152.4),
        Parameter(name="MOTOR_ARM_RATIO", expression="True", unit="Boolean", kind="boolean", value=True),
    ],
)
def test_a_ratio_parameter_that_cannot_be_used_is_not_replaced_by_the_gears(named, bad):
    (only,), reported = named(*arm(), *plate(MOTOR_ARM_RATIO=bad))
    assert "MOTOR_ARM_RATIO" in only.ratio.not_extracted
    assert (only.ratio_source, only.ratio_from_gears) == (None, 6.0)
    assert reported == []


# --- Which motor is meant


def test_parameters_in_a_part_describe_the_assembly_it_sits_in(named):
    (only,), _ = named(*arm(), *plate(MOTOR_ARM_PORT=5))
    assert only.motor == (f"{ARM}:1", "Example Motor:1")
    assert only.file == PLATE.file


def test_a_missing_port_is_named(named):
    (only,), _ = named(*arm(), **in_arm(MOTOR_ARM_RATIO=6))
    assert only.port.not_extracted == "there is no parameter 'MOTOR_ARM_PORT'"


def reason(motor) -> str:
    return motor.motor.not_extracted


def test_two_motors_in_the_assembly_cannot_be_told_apart(named):
    extra = moved([motor((0, 300, 0), copy=2)], f"{ARM}:1")
    (only,), _ = named(*arm(), *extra, **in_arm(MOTOR_ARM_RATIO=12))
    assert reason(only) == "cannot tell which of the 2 motors in 27ABC-300 Arm.iam it is"
    assert (only.ratio, only.ratio_source) == (12.0, RatioSource.PARAMETER)


def test_an_assembly_placed_twice_cannot_be_told_apart(named):
    (only,), _ = named(*arm(), *arm(copy=2, shift=(0, 0, 500)), **in_arm(MOTOR_ARM_PORT=5))
    assert "used in 2 places" in reason(only)


def test_names_in_the_top_assembly_are_never_guessed(named):
    both = {"27ABC-000 Robot": {"MOTOR_EXAMPLE_PORT": 1, "MOTOR_ARM_PORT": 2}}
    motors, _ = named(*arm(), motor((0, 300, 0), copy=2), **both)
    assert all("cannot tell which of the 2 motors" in reason(m) for m in motors)


def test_two_names_for_one_motor_leave_both_open(named):
    motors, _ = named(*arm(), **in_arm(MOTOR_ARM_PORT=1, MOTOR_WRIST_PORT=2))
    assert [reason(m) for m in motors] == [
        "ARM and WRIST could all mean the same motor, 'Example Motor:1'"
    ] * 2


def test_a_part_that_could_not_be_read_may_be_a_second_motor(named):
    lost = moved([Part("FRC Parts Library/Unknown.ipt", (0, 300, 0), missing=True)], f"{ARM}:1")
    (only,), _ = named(*arm(), *lost, **in_arm(MOTOR_ARM_PORT=5))
    assert "may be a second motor" in reason(only)


def test_an_assembly_without_a_motor(named):
    (only,), _ = named(*arm()[1:], **in_arm(MOTOR_ARM_PORT=5))
    assert reason(only) == "there is no motor in 27ABC-300 Arm.iam"


def test_contradicting_values_give_none(named):
    (only,), _ = named(*arm(), *plate(MOTOR_ARM_RATIO=7), **in_arm(MOTOR_ARM_RATIO=6))
    assert "has different values in different places" in only.ratio.not_extracted


def test_library_parts_name_no_motors(named):
    parts = [Part("FRC Parts Library/Plate.ipt", (0, 0, 90), parameters={"MOTOR_ARM_PORT": 1})]
    assert named(*arm(), *parts)[0] == []


# --- Belts whose name is wrong (K2 in docs/KNOWN-ISSUES.md)


@pytest.mark.parametrize(
    ("name", "inside", "reported"),
    [
        ("60 Tooth Belt", 56, 1),
        ("60 Tooth Belt", 60, 0),
        ("Custom Belt", 56, 0),
        ("60T Belt", 56.5, 0),
        ("60T Pulley", 56, 0),
    ],
)
def test_a_belt_whose_name_contradicts_its_parameter_is_reported(named, name, inside, reported):
    belt = Part(f"27ABC Robot/{name}.ipt", cylinders=((10.0, True),), parameters={"belt_teeth": inside})
    violations = named(belt)[1]
    assert len(violations) == reported
    for violation in violations:
        assert violation.rule == "name-mismatch"
        assert "60 teeth" in violation.message and "is 56" in violation.message


# --- Another company's settings


@pytest.mark.parametrize("groups", ["none", "no ratio"])
def test_a_convention_without_motor_parameters_means_no_such_names(convention, gear_words, groups):
    port = {"PORT": convention.groups["MOTOR"]["PORT"]}
    changed = convention.model_copy(update={"groups": {} if groups == "none" else {"MOTOR": port}})
    reading = make_reading(*arm(), parameters=in_arm(MOTOR_ARM_PORT=5, MOTOR_ARM_RATIO=7))
    drives = work_out_drives(reading, changed, gear_words)
    assert [(m.name, m.ratio) for m in drives.motors] == ([] if groups == "none" else [("ARM", 6.0)])
    assert check_ratios(reading, drives, changed, gear_words) == []


def test_another_company_can_call_its_motor_parameters_differently(convention, gear_words):
    members = convention.groups["MOTOR"]
    groups = {"DRIVE": {"CHANNEL": members["PORT"], "REDUCTION": members["RATIO"]}}
    words = gear_words.motor_parameters.model_copy(
        update={"group": "DRIVE", "port": "CHANNEL", "ratio": "REDUCTION"}
    )
    words = gear_words.model_copy(update={"motor_parameters": words})
    changed = convention.model_copy(update={"groups": groups})
    reading = make_reading(*arm(), parameters=in_arm(DRIVE_ARM_CHANNEL=5, DRIVE_ARM_REDUCTION=7))
    drives = work_out_drives(reading, changed, words)
    assert [(m.name, m.port, m.ratio) for m in drives.motors] == [("ARM", 5.0, 7.0)]
    (violation,) = check_ratios(reading, drives, changed, words)
    assert "'DRIVE_ARM_REDUCTION' is 7" in violation.message
