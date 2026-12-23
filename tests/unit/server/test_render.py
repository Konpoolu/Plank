"""What the Markdown says, read as a programmer's AI tool would read it."""

import random
import re
import runpy
import time

import pytest
from small_robots import (
    LIBRARY,
    RELEASE,
    cad_md,
    document,
    missing,
    number,
    placed,
    robot,
    row,
    section,
    text,
)

from plank.server.cache import render
from plank.server.cache.robot import part_file_names
from plank.shared.convention import check_convention
from plank.shared.extraction import (
    Drives,
    DriveStep,
    DriveTrain,
    Extraction,
    JointReading,
    MissingFile,
    NamedMotor,
    Parameter,
    Violation,
)
from plank.shared.schema import NotExtracted, canonical_json

TOP = document("27ABC-000 Robot.iam", kg=6.0)
ARM = document("27ABC-300/27ABC-300 Arm.iam", kg=3.0, parameters=[number("MOTOR_ARM_PORT", 5.0)])
MOTOR = document(f"{LIBRARY}/Electronics/Motors/Example Motor.ipt")


# --- The fixture robot --------------------------------------------------------------------------------


def test_the_invented_robot_gives_exactly_the_expected_files(fixtures):
    made = runpy.run_path(str(fixtures / "expected" / "make_expected.py"))["make_files"]()
    folder = fixtures / "expected"
    expected = {f.relative_to(folder).as_posix(): f.read_bytes() for f in folder.rglob("*.md")}
    assert {path: page.encode() for path, page in made.items()} == expected


def test_the_extraction_is_stored_unchanged(fixtures, convention):
    stored = (fixtures / "robot.json").read_bytes()
    files = render(Extraction.model_validate_json(stored), RELEASE, convention)
    assert files["extraction.json"].encode() == stored


def test_the_order_in_which_inventor_lists_things_changes_nothing(fixtures, convention):
    data = Extraction.model_validate_json((fixtures / "robot.json").read_bytes()).model_dump(mode="json")
    before = render(Extraction.model_validate(data), RELEASE, convention)
    for name in ("documents", "occurrences", "violations"):
        random.Random(1).shuffle(data[name])
    after = render(Extraction.model_validate(data), RELEASE, convention)
    del after["extraction.json"], before["extraction.json"]
    assert after == before


# --- Motors -------------------------------------------------------------------------------------------

PLACE = ("Arm:1", "Example Motor:1")


def train(ratio, *teeth, gearbox=False, kinds=None, assumptions=(), motor=PLACE) -> DriveTrain:
    kinds = kinds or ["gears"] * len(teeth)
    steps = [
        DriveStep(
            kind=kind,
            driving=("Arm:1", f"Gear {driving}T:1"),
            driven=("Arm:1", f"Gear {driven}T:1"),
            driving_teeth=driving,
            driven_teeth=driven,
        )
        for kind, (driving, driven) in zip(kinds, teeth)
    ]
    return DriveTrain(
        motor=motor, has_gearbox=gearbox, steps=steps, ratio=ratio, assumptions=list(assumptions)
    )


def named(source, ratio, from_gears, port=5.0, motor=PLACE) -> NamedMotor:
    return NamedMotor(
        name="ARM",
        file=ARM.path,
        port=port,
        motor=motor,
        ratio=ratio,
        ratio_source=source,
        ratio_from_gears=from_gears,
    )


def motors_of(convention, trains=(), motors=()) -> str:
    places = [placed("Arm:1", ARM), placed("Arm:1 > Example Motor:1", MOTOR)]
    drives = Drives(trains=list(trains), motors=list(motors))
    return section(cad_md(robot(TOP, [ARM, MOTOR], places, drives=drives), convention), "Motors")


@pytest.mark.parametrize(
    "name, speed",
    [
        ("435RPM 18.7 kg.cm", "435 rpm at the motor's output shaft"),
        ("Bare 6000 rpm Motor", "6000 rpm at the motor's output shaft"),
        ("Motor 6,000RPM", None),  # not 0
        ("Motor 100-300 RPM", None),  # neither
        ("Motor 100RPM 300RPM", None),
        ("Example Motor", None),
    ],
)
def test_a_motor_has_the_speed_that_its_name_gives(convention, name, speed):
    motor = document(f"{LIBRARY}/Electronics/Motors/{name}.ipt")
    drives = Drives(trains=[train(3.0, (10, 30), gearbox=True)])
    places = [placed("Arm:1", ARM), placed("Arm:1 > Example Motor:1", motor)]
    text = section(cad_md(robot(TOP, [ARM, motor], places, drives=drives), convention), "Motors")
    assert ("Motor speed, from its file name" in text) == bool(speed)
    if speed:
        assert f"| {speed} |" in text
        # 435 is readable for an AI outside and the ratio is hidden, so their quotient must not stand here
        assert "145" not in text and "2000" not in text


def test_the_arm_ratio_and_port_are_in_one_row(convention):
    confirmed = named("parameter, confirmed by gears", 18.0, 18.0)
    shown = motors_of(convention, [train(18.0, (10, 60), (18, 54))], [confirmed])
    cells = row(shown, "ARM")
    assert cells[1] == "5"
    assert cells[2] == '18:1, to the last driven part, named "Gear 54T:1"'
    assert cells[3] == "parameter, confirmed by gears"
    assert cells[4] == "Arm:1 > Example Motor:1"
    to_last = '18:1, to the last driven part, named "Gear 54T:1"'
    assert f"| ARM | {to_last} | 10T -> 60T, 18T -> 54T = 18:1 | none |" in shown


def test_a_disagreement_shows_both_values_where_the_ratio_is_read(convention):
    motor = named("parameter, but the gears disagree", 12.0, 10.0)
    cells = row(motors_of(convention, [train(10.0, (10, 100))], [motor]), "ARM")
    assert cells[2] == "**unclear**: 12:1 by parameter, 10:1 by the gears"
    assert "ask a designer" in cells[3]


def test_a_ratio_after_a_gearbox_says_so_in_the_same_cell(convention):
    after_gearbox = train(2.0, (20, 40), gearbox=True, assumptions=["the gears share a shaft"])
    shown = motors_of(convention, [after_gearbox], [named("worked out from gears", 2.0, 2.0)])
    for cells in (row(shown, "ARM"), row(shown, "Arm:1 > Example Motor:1")):
        assert "2:1, to the last driven part" in cells[2]
        assert "output of the motor's own gearbox, whose ratio is not included" in cells[2]
    assert "assumptions" in row(shown, "ARM")[3]
    assert row(shown, "Arm:1 > Example Motor:1")[4] == "the gears share a shaft"


def test_a_parameter_for_a_motor_with_a_gearbox_must_include_it(convention):
    reason = missing("no gear on its shaft")
    shown = motors_of(convention, [train(reason, gearbox=True)], [named("parameter", 12.0, reason)])
    cells = row(shown, "ARM")
    assert cells[2] == "12:1"
    assert "not extracted: no gear on its shaft" in cells[3]
    assert "which the parameter must include" in cells[3]


def test_the_gears_after_a_gearbox_are_shown_beside_the_parameter(convention):
    after_gearbox = train(6.0, (10, 60), gearbox=True)
    cells = row(motors_of(convention, [after_gearbox], [named("parameter", 82.2, 6.0)]), "ARM")
    assert cells[2] == "82.2:1"
    assert "the gears after it give 6:1, which is only a part of that" in cells[3]


def test_an_unfinished_train_never_shows_a_ratio(convention):
    shown = motors_of(convention, [train(missing("the train splits"), (10, 60), (18, 54))])
    assert row(shown, "Arm:1 > Example Motor:1")[1:4] == [
        "no name",
        "not extracted: the train splits",
        "unfinished: 10T -> 60T, 18T -> 54T, then unknown",
    ]


def test_belts_and_gears_at_an_angle_are_named(convention):
    shown = motors_of(convention, [train(4.0, (10, 20), (15, 30), kinds=["crossed gears", "belt"])])
    assert "10T -> 20T (gears at a right angle), 15T -> 30T (belt) = 4:1" in shown


@pytest.mark.parametrize(
    ("value", "written"), [(60.0, "60:1"), (425 / 72, "5.9028:1"), (0.5, "0.5:1"), (100.0, "100:1")]
)
def test_ratios_have_at_most_four_decimals(convention, value, written):
    assert f" = {written} |" in motors_of(convention, [train(value, (10, 60))])


def test_unknown_values_of_a_named_motor_give_their_reason(convention):
    none = missing("no gears")
    motor = named(None, none, none, port=missing("empty"), motor=missing("2 motors fit"))
    assert row(motors_of(convention, motors=[motor]), "ARM")[1:5] == [
        "not extracted: empty",
        "not extracted: no gears",
        "no ratio",
        "not extracted: 2 motors fit",
    ]


def test_a_port_that_is_text_keeps_its_exact_name(convention):
    motor = named("parameter", 12.0, missing("no gears"), port="arm_motor")
    assert row(motors_of(convention, motors=[motor]), "ARM")[1] == '"arm_motor"'


def test_a_motor_parameter_without_a_named_motor_is_still_shown(convention):
    """So that a value is never lost, whatever the gear calculation does."""
    shown = motors_of(convention)
    assert row(shown, "ARM")[1:3] == ["5", "not given"]
    assert "The robot does have motors" in shown


def test_properties_that_could_not_be_read_give_the_reason(convention):
    unread = NotExtracted(not_extracted="the file is damaged")
    plate = document("27ABC-300-001 Plate.ipt").model_copy(update={"properties": unread})
    files = render(robot(TOP, [plate], [placed("Plate:1", plate)]), RELEASE, convention)
    shown = section(files["parts/27ABC-300-001 Plate.md"], "Properties")
    assert "not extracted: the file is damaged." in shown
    assert "None." not in shown


# --- Values typed as parameters -----------------------------------------------------------------------


def shown_with(convention, *parameters, more=()) -> str:
    plate = document("27ABC-300-001 Plate.ipt", parameters=list(parameters))
    documents = [plate, *more]
    return cad_md(robot(TOP, documents, [placed(f"{d.file_name}:1", d) for d in documents]), convention)


def test_groups_show_units_and_where_they_come_from(convention):
    shown = shown_with(
        convention,
        number("WHEEL_DRIVE_DIAMETER", 101.6, "in", "length"),
        number("LIMIT_ARM_MIN", -10.0, "deg", "angle"),
        number("LIMIT_ARM_MAX", 95.5, "deg", "angle"),
        text("SENSOR_LIFT_PORT", "lift encoder"),
    )
    assert row(section(shown, "Wheels"), "DRIVE")[1] == "101.600 mm"
    assert row(section(shown, "Limits"), "ARM")[1:3] == ["-10.000 degrees", "95.500 degrees"]
    assert row(section(shown, "Sensors"), "LIFT")[1] == '"lift encoder"'
    assert "(<parts/27ABC-300-001 Plate.md>)" in section(shown, "Wheels")
    assert "no parameter in this CAD describes a mount" in section(shown, "Mounts")


def test_a_length_without_a_unit_is_not_passed_off_as_mm(convention):
    cells = row(section(shown_with(convention, number("MOUNT_CAMERA_X", 4.0)), "Mounts"), "CAMERA")
    assert cells[1] == "4 (**wrong type**: this is a number without a unit, but should be length)"
    assert cells[2] == "not given"


def test_two_files_with_different_values_show_both(convention):
    other = document("27ABC-300-002 Other.ipt", parameters=[number("SENSOR_LIFT_PORT", 8.0)])
    shown = shown_with(convention, number("SENSOR_LIFT_PORT", 7.0), more=[other])
    cell = row(section(shown, "Sensors"), "LIFT")[1]
    assert cell == "**conflicting values**: 7 in 27ABC-300-001 Plate.ipt; 8 in 27ABC-300-002 Other.ipt"


def test_another_company_gets_its_own_sections(convention):
    groups = {"LIGHT_BOX": {"PIN": convention.groups["SENSOR"]["PORT"]}}
    other = convention.model_copy(update={"groups": groups})
    shown = shown_with(other, number("LIGHT_BOX_FRONT_PIN", 3.0))
    assert row(section(shown, "Light boxes"), "FRONT")[1] == "3"
    assert "\n## Sensors\n" not in shown


def test_a_company_that_gives_motors_no_names_or_no_ratios(convention):
    """Only the table of named motors goes away. What the gears say stays."""
    groups = {name: rules for name, rules in convention.groups.items() if name != "MOTOR"}
    unnamed = convention.model_copy(update={"groups": groups})
    shown = motors_of(unnamed, [train(6.0, (10, 60))])
    assert "Named motors" not in shown and "named motors" not in shown
    assert row(shown, "Arm:1 > Example Motor:1")[2].startswith("6:1")

    ports = convention.model_copy(update={"groups": {"MOTOR": {"PORT": convention.groups["MOTOR"]["PORT"]}}})
    no_ratio = missing("no gear or pulley was found")
    shown = motors_of(ports, [train(no_ratio)], [named(None, no_ratio, no_ratio)])
    assert row(shown, "ARM")[1:4] == ["5", "not extracted: no gear or pulley was found", "no ratio"]
    assert "as typed" not in shown


def test_true_and_false_are_words_and_tiny_values_are_not_zero(convention):
    plate = document(
        "27ABC-300-001 Plate.ipt",
        parameters=[
            Parameter(name="has_flange", expression="True", unit="Boolean", kind="boolean", value=True),
            number("gap", 0.0001, "mm", "length"),
            number("offset", -0.0, "mm", "length"),
            Parameter(name="area", expression="1 mm^2", unit="mm^2", kind="other", value=missing("unit")),
        ],
    )
    files = render(robot(TOP, [plate], [placed("Plate:1", plate)]), RELEASE, convention)
    shown = files["parts/27ABC-300-001 Plate.md"]
    assert row(shown, "has_flange")[1] == "yes (true)"
    assert row(shown, "gap")[1] == "0.0001 mm"
    assert row(shown, "offset")[1] == "0.000 mm"
    assert row(shown, "area")[1] == "not extracted: unit"


# --- Tree, parts and violations -----------------------------------------------------------------------


def test_equal_assemblies_share_a_line_and_library_ones_are_not_opened(convention):
    module = document("27ABC-210 Module.iam")
    wheel = document(f"{LIBRARY}/Wheels/Wheel.iam")
    roller = document(f"{LIBRARY}/Wheels/Roller.iam")
    tread = document(f"{LIBRARY}/Wheels/Tread.ipt")
    places = []
    for copy in (1, 2):
        places += [
            placed(f"Module:{copy}", module),
            placed(f"Module:{copy} > Wheel:1", wheel),
            placed(f"Module:{copy} > Wheel:1 > Roller:1", roller),
            placed(f"Module:{copy} > Wheel:1 > Roller:1 > Tread:1", tread),
            placed(f"Module:{copy} > Tread:1", tread),
            placed(f"Module:{copy} > Lost:1", missing("file not found")),
        ]
    shown = cad_md(robot(TOP, [module, wheel, roller, tread], places), convention)
    assert section(shown, "Assembly tree").strip().splitlines()[2:] == [
        "- [27ABC-000 Robot.iam](<parts/27ABC-000 Robot.md>), the top assembly: 0 directly, 4 in all",
        "  - 2 x [27ABC-210 Module.iam](<parts/27ABC-210 Module.md>), named Module:1, Module:2: 1 directly,"
        " 2 in all, and 1 directly inside that could not be read",
        "    - 1 x Wheel.iam, from a library: 0 directly, 1 in all",
    ]
    assert row(section(shown, "Library parts"), "Tread.ipt")[2] == "4"
    assert "| not extracted: file not found | 2 | Module:1 > Lost:1 |" in shown


def test_parts_are_grouped_by_number_and_odd_names_are_kept(convention):
    names = ["27ABC-1000 Climber.iam", "27ABC-900 Electronics.iam", "27ABC-900-001 Box.ipt", "box.ipt"]
    documents = [document(name) for name in names]
    shown = section(cad_md(robot(TOP, documents), convention), "Parts")
    assert re.findall(r"^### (.*)", shown, re.M) == [
        "Assembly 000: Robot",
        "Assembly 900: Electronics",
        "Assembly 1000: Climber",
        "Files that do not follow the naming scheme",
    ]


def test_doubtful_masses_say_so_beside_the_number(convention):
    documents = [
        document("27ABC-300-001 A.ipt", kg=0.5, material="Generic"),
        document("27ABC-300-002 B.ipt", kg=0.0, typed_in=True),
        document("27ABC-300-003 C.ipt", kg=0.0004, material=missing("no material")),
        document("27ABC-300-004 D.ipt", kg=missing("Inventor refused")),
    ]
    shown = section(cad_md(robot(TOP, documents), convention), "Parts")
    assert [row(shown, f"[27ABC-300-00{n}")[2:] for n in (1, 2, 3, 4)] == [
        ["0.500 (unreliable: no real material)", "Generic"],
        ["0 (typed in by hand: counted as 0)", "Steel"],
        ["under 0.001", "not extracted: no material"],
        ["not extracted: Inventor refused", "Steel"],
    ]


def test_joints_name_both_sides(convention):
    sides = {"occurrence_a": ("Arm:1", "Plate:1"), "occurrence_b": None}
    joint = JointReading(name="Pivot", type="rotational", **sides)
    files = render(robot(document("27ABC-000 Robot.iam", joints=[joint])), RELEASE, convention)
    for path in ("CAD.md", "parts/27ABC-000 Robot.md"):
        assert "| Pivot | rotational | Arm:1 > Plate:1 | the assembly itself |" in files[path]


def test_many_violations_of_one_rule_are_cut_short_but_none_is_lost(convention):
    broken = [Violation(rule="file-name", file=f"{n:03}.ipt", message="bad name") for n in range(20)]
    one = Violation(rule="missing-file", file=None, message="gone")
    files = render(robot(TOP, violations=[one, *broken]), RELEASE, convention)
    shown = section(files["CAD.md"], "Violations")
    assert "### file-name: 20" in shown
    assert shown.count("bad name") == 15
    assert "5 more are not shown here. All are in [violations.md](<violations.md>)." in shown
    assert files["violations.md"].count("bad name") == 20
    assert "| - | gone |" in files["violations.md"]


def test_empty_sections_say_so_in_words(convention):
    shown = cad_md(robot(TOP), convention)
    for title in ("Motors", "Joints", "Library parts", "Violations"):
        assert "None" in section(shown, title)
    for title in ("Sensors", "Mounts", "Wheels", "Limits"):
        assert "Not given" in section(shown, title)


def test_nothing_unreadable_is_left_blank(convention):
    """Everything in a part file that may be NotExtracted."""
    unknown = missing("the test says so")
    plate = document("27ABC-300-001 Plate.ipt", kg=unknown, typed_in=unknown, material=unknown)
    mass = plate.mass.model_copy(update={"center_of_mass_mm": unknown, "inertia_kg_mm2": unknown})
    plate = plate.model_copy(update={"mass": mass})
    lost = placed("Plate:1", plate).model_copy(update={"transform": unknown})
    top = document("27ABC-000 Robot.iam", kg=unknown, typed_in=unknown)
    gone = [MissingFile(name="Gone.ipt", placements=3)]
    files = render(robot(top, [plate], [lost], missing_files=gone), RELEASE, convention)
    # Mass, typed in, material, centre of mass, inertia twice, position, rotation
    assert files["parts/27ABC-300-001 Plate.md"].count("not extracted: the test says so") == 8
    assert row(files["CAD.md"], "Calculated by Inventor")[1] == "not extracted: the test says so"
    assert "Missing files: 1, placed 3 times" in files["CAD.md"]


def test_a_part_without_material_or_reason_gets_no_invented_reason(convention):
    plate = document("27ABC-300-001 Plate.ipt", material=None)
    files = render(robot(TOP, [plate], [placed("Plate:1", plate)]), RELEASE, convention)
    said = "not extracted: extraction.json holds no material and no reason"
    assert row(files["CAD.md"], "[27ABC-300-001 Plate.ipt]")[3] == said
    assert row(files["parts/27ABC-300-001 Plate.md"], "Material")[1] == said


def test_reasons_are_whole_because_their_point_is_at_the_end(convention):
    long = f"the power could only be followed to '{'Pulley ' * 40}', so the end is not certain"
    broken = [Violation(rule="name-mismatch", file=None, message=long)]
    shown = motors_of(
        convention, [train(missing(long), assumptions=[long])], [named("parameter", 60.0, missing(long))]
    )
    assert shown.count(long) == 3 and "cut here" not in shown
    assert long in section(cad_md(robot(TOP, violations=broken), convention), "Violations")


def test_a_measured_mass_that_is_no_mass_shows_only_the_start_of_a_long_text(convention):
    """A reason may be long, but what a designer typed inside it may not."""
    top = document("27ABC-000 Robot.iam", parameters=[text("MEASURED_MASS", "heavy " * 100)])
    shown = row(section(cad_md(robot(top), convention), "Mass"), "Measured by the team")[1]
    assert shown.endswith("... (cut here)") and len(shown) < 250


# --- Names of part files ------------------------------------------------------------------------------


def test_part_files_never_share_a_name():
    documents = [
        document("A/Plate.ipt"),
        document("B/plate.ipt"),  # the same name in another folder, and in small letters
        document("A/Plate.iam"),
        document("C/Arm.ipt"),
        document("C/Arm.ipt", model_state="Short"),
        document(f"C/{'x' * 200} 1.ipt"),
        document(f"C/{'x' * 200} 2.ipt"),
        document("C/Träger [1] (2) 50% #3.ipt"),
        document("C/con .ipt"),
        document("C/....ipt"),
    ]
    names = part_file_names(documents)
    assert len({name.casefold() for name in names.values()}) == len(documents)
    assert all(re.fullmatch(r"parts/[\w .,()+&='~-]+\.md", name) for name in names.values())
    assert all(len(name.encode()) < 200 for name in names.values())
    assert names[documents[3].key] == "parts/Arm.md"
    assert names[documents[4].key] == "parts/Arm (Short).md"
    assert names[documents[7].key] == "parts/Träger -1- (2) 50- -3.md"
    assert names[documents[8].key] == "parts/part con.md"


def test_a_name_made_to_look_like_another_part_file_does_not_replace_it():
    first, second = document("A/Plate.ipt"), document("B/Plate.ipt")
    taken = part_file_names([first, second])[first.key].removeprefix("parts/").removesuffix(".md")
    copycat = document(f"C/{taken}.ipt")
    assert len(set(part_file_names([first, second, copycat]).values())) == 3


def test_files_with_the_same_name_are_shown_with_their_folder(convention):
    documents = [document("A/Plate.ipt"), document("B/Plate.ipt"), document("C/Arm.ipt")]
    shown = cad_md(robot(TOP, documents), convention)
    assert "| [27ABC Robot/A/Plate.ipt](<" in shown
    assert "| [Arm.ipt](<" in shown


def test_every_link_leads_to_a_file(convention, fixtures):
    data = (fixtures / "robot.json").read_bytes()
    files = render(Extraction.model_validate_json(data), RELEASE, convention)
    links = set(re.findall(r"\]\(<(.*?)>\)", files["CAD.md"]))
    assert links == set(files) - {"CAD.md", "extraction.json", "violations.md"}


# --- Size ---------------------------------------------------------------------------------------------


def big_robot(convention) -> Extraction:
    """2,000 placed copies of 225 files with names that break the rules, and 20 motors."""
    assemblies = [document(f"Robot Parts/Assembly number {n} of the robot.iam") for n in range(25)]
    parts = [
        document(f"Robot Parts/A quite long name of a part {n}.ipt", material="Generic") for n in range(120)
    ]
    library = [document(f"{LIBRARY}/Hardware/A standard part with a long name {n}.ipt") for n in range(78)]
    small = [*parts, *library]
    reason = missing("no gear shares the axis of this motor and lies within its length")
    places = [
        *(placed(f"Assembly {n}:1", assembly) for n, assembly in enumerate(assemblies)),
        *(placed(f"Assembly {n % 25}:1 > Part:{n}", small[n % len(small)]) for n in range(1955)),
        *(placed(f"Assembly {n}:1 > Example Motor:1", MOTOR) for n in range(20)),
    ]
    trains = [train(reason, motor=(f"Assembly {n}:1", "Example Motor:1")) for n in range(20)]
    reading = robot(TOP, [*assemblies, *small, MOTOR], places, drives=Drives(trains=trains))
    return reading.model_copy(update={"violations": check_convention(reading, convention)})


def test_a_big_robot_stays_small_enough_to_load_whole(convention):
    extraction = big_robot(convention)
    assert (len(extraction.documents), len(extraction.occurrences)) == (225, 2000)
    start = time.perf_counter()
    files = render(extraction, RELEASE, convention)
    seconds = time.perf_counter() - start
    size = len(files["CAD.md"].encode())
    print(f"CAD.md: {size / 1000:.1f} kB, {len(files)} files in {seconds:.2f} s")
    assert size < 60_000
    assert seconds < 10  # about 0.1 s on an ordinary PC
    assert files["extraction.json"] == canonical_json(extraction)


def test_files_that_need_an_update_are_named(convention):
    top = document("27ABC-000 Robot.iam", needs_update=True)
    markdown = cad_md(robot(top), convention)
    assert "Files saved without their last update" in markdown
    assert "needs_update" not in markdown and "27ABC-000 Robot.iam" in section(markdown, "Parts")
    page = render(robot(top), RELEASE, convention)["parts/27ABC-000 Robot.md"]
    assert "**Saved without its last update" in page
