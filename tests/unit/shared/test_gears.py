"""Ratios of small invented machines. The list in docs/gear-ratios.md comes first, then ways to be fooled."""

import random
import time
from dataclasses import replace

import gear_robot as robot
import pytest
from gear_robot import ALONG_X, UNKNOWN, Part, bearing, gear, make_reading, motor, moved, shaft, spacing

from plank.shared.extraction import Axis, CadReading, Cylinder, Parameter, StepKind
from plank.shared.gears import work_out_drives
from plank.shared.schema import NotExtracted, canonical_json

PINION, BIG = "10T Steel Spur Gear (20DP, 12T CD)", "60T Gear (20DP)"
FAR = spacing(12 + 60)  # from that pinion to that gear


def simple_drive(**more) -> list[Part]:
    """Motor, 10T pinion and 60T gear: 6:1."""
    return [motor((0, 0, 0)), gear(PINION, (0, 0, 0), hex_bore=None), gear(BIG, (FAR, 0, 0), **more)]


@pytest.fixture
def work_out(convention, gear_words):
    return lambda *parts: work_out_drives(make_reading(*parts), convention, gear_words)


@pytest.fixture
def only_train(work_out):
    def find(*parts):
        (train,) = work_out(*parts).trains
        return train

    return find


def teeth(train) -> list[tuple[int, int]]:
    return [(step.driving_teeth, step.driven_teeth) for step in train.steps]


def why_not(train) -> str:
    assert isinstance(train.ratio, NotExtracted), f"got the ratio {train.ratio}"
    return train.ratio.not_extracted


# --- The list in docs/gear-ratios.md


def test_the_example_is_6_to_1_with_real_teeth_not_spacing_teeth(only_train):
    train = only_train(*simple_drive())
    assert train.ratio == 6.0
    assert teeth(train) == [(10, 60)]
    assert train.steps[0].driven == (f"{BIG}:1",)
    assert train.assumptions == []


def test_two_stages_on_a_hex_shaft_need_no_assumption(only_train):
    second = FAR + spacing(18 + 54)
    train = only_train(
        *simple_drive(),
        shaft((FAR, 0, 10), 40),
        gear("18T Gear (20DP)", (FAR, 0, 20)),
        gear("54T Gear (20DP)", (second, 0, 20)),
    )
    assert train.ratio == 18.0
    assert teeth(train) == [(10, 60), (18, 54)]
    assert train.assumptions == []


def test_gears_with_different_pitch_do_not_mesh(only_train):
    train = only_train(
        motor((0, 0, 0)), gear(PINION, (0, 0, 0), hex_bore=None), gear("60T Gear (32DP)", (FAR, 0, 0))
    )
    assert "nothing was found that the 10T" in why_not(train)


def test_gears_that_are_not_beside_each_other_do_not_mesh(only_train):
    touching = [motor((0, 0, 0)), gear(PINION, (0, 0, 0), hex_bore=None), gear(BIG, (FAR, 0, 12.0))]
    assert only_train(*touching).steps == []


def test_one_tooth_too_far_apart_is_no_mesh_and_the_reason_says_how_far(only_train):
    one_more = spacing(12 + 61)
    parts = [motor((0, 0, 0)), gear(PINION, (0, 0, 0), hex_bore=None), gear(BIG, (one_more, 0, 0))]
    train = only_train(*parts)
    assert train.steps == []
    assert "0.028 in off" in why_not(train)


@pytest.mark.parametrize(("off", "meshes"), [(0.005, 1), (-0.005, 1), (0.00501, 0), (-0.00501, 0)])
def test_the_tolerance_itself_still_meshes(work_out, off, meshes):
    parts = [gear(PINION, (0, 0, 0)), gear(BIG, (spacing(72, off_in=off), 0, 0))]
    assert len(work_out(*parts).meshes) == meshes


def test_a_double_gear_keeps_both_tooth_counts(only_train):
    double = spacing(15 + 48)
    train = only_train(
        motor((0, 0, 0)),
        gear("15T Gear (20DP)", (0, 0, 0)),
        gear("48T-25T Double Gear (20DP)", (double, 0, 10), length=32.0),
        gear("20T Gear (20DP)", (double + spacing(25 + 20), 0, 20)),
        shaft((double + spacing(25 + 20), 0, 20), 40),
    )
    assert teeth(train) == [(15, 48), (25, 20)]
    assert train.ratio == pytest.approx(48 / 15 * 20 / 25)


def test_metric_gears_mesh_by_their_module(only_train):
    middle = (20 + 40) * 0.8 / 2
    train = only_train(
        motor((0, 0, 0)), gear("20T 0.8 MOD Gear", (0, 0, 0)), gear("40T 0.8 MOD Gear", (middle, 0, 0))
    )
    assert train.ratio == 2.0


def test_metric_and_inch_gears_of_almost_the_same_size_do_not_mesh(work_out):
    # 0.8 module is 31.75 DP
    assert work_out(gear("20T 0.8 MOD Gear", (0, 0, 0)), gear("40T Gear 32DP", (24.0, 0, 0))).meshes == []


def mitre_pair(name="24T Mitre Gear (20DP)") -> list[Part]:
    """Axes meet 15.24 mm from both gears' backs: the pitch radius of 24 teeth at 20 DP."""
    return [gear(name, (0, 0, -12), length=8.0), gear(name, (12, 0, 0), length=8.0, turn=ALONG_X, copy=2)]


def test_a_mitre_pair_turns_the_drive_through_a_right_angle(only_train):
    train = only_train(motor((0, 0, -12)), *mitre_pair())
    assert train.ratio == 1.0
    assert train.steps[0].kind is StepKind.CROSSED_GEARS


def test_a_crossed_gear_without_its_partner_stops_the_ratio(only_train):
    parts = [part for part in swerve_module() if "14T Bevel" not in part.file]
    assert "points at the axis of '18T Gear (20DP):1'" in why_not(only_train(*parts))


def test_a_mitre_gear_with_two_partners_is_not_worked_out(only_train):
    other = gear("24T Mitre Gear (20DP)", (-12, 0, 0), length=8.0, turn=ALONG_X, copy=3)
    assert "could mesh with" in why_not(only_train(motor((0, 0, -12)), *mitre_pair(), other))


def swerve_module() -> list[Part]:
    """(56/14) x (52/56) x (18/26) x (42/14) = 54/7. Invented counts in the layout of a swerve module."""
    idler = spacing(14 + 56)
    double = idler + spacing(56 + 52)
    upright = double + spacing(26 + 18)
    return [
        motor((0, 0, 0)),
        gear("14T Gear (20DP)", (0, 0, 0), hex_bore=None),
        gear("56T Gear (20DP)", (idler, 0, 0)),
        gear("52T-26T Double Gear (20DP)", (double, 0, 8), length=30.0, hex_bore=None, bore=9.6),
        gear("18T Gear (20DP)", (upright, 0, 15)),
        shaft((upright, 0, -12), 70),
        gear("14T Bevel Gear (20DP)", (upright, 0, -36), length=9.0),
        gear("42T Bevel Gear (20DP)", (upright + 10, 0, -60), length=8.0, turn=ALONG_X),
    ]


def test_the_ratio_of_a_module_like_a_swerve_drive(only_train):
    train = only_train(*swerve_module())
    assert teeth(train) == [(14, 56), (56, 52), (26, 18), (14, 42)]
    assert train.ratio == pytest.approx(54 / 7, abs=1e-6)
    assert train.assumptions == []


# --- Placement, order and size


def four_modules() -> list[Part]:
    corners = [(300, 300), (-300, 300), (-300, -300), (300, -300)]
    parts = []
    for turns, (x, y) in enumerate(corners):
        parts += moved(swerve_module(), f"27ABC-110 Module:{turns + 1}", turns, (x, y, 40))
    return moved(parts, "27ABC-100 Drivetrain:1", 1, (5, 6, 7))


def test_a_module_placed_four_times_gives_four_equal_trains(work_out):
    trains = work_out(*four_modules()).trains
    assert [train.ratio for train in trains] == pytest.approx([54 / 7] * 4, abs=1e-6)
    for train in trains:
        module = train.motor[:2]
        assert all(step.driven[:2] == module for step in train.steps)


def test_the_order_inventor_lists_things_in_changes_nothing(convention, gear_words):
    reading = make_reading(*four_modules(), *simple_drive())
    first = canonical_json(work_out_drives(reading, convention, gear_words))
    for seed in range(5):
        documents, occurrences = list(reading.documents), list(reading.occurrences)
        random.Random(seed).shuffle(documents)
        random.Random(seed).shuffle(occurrences)
        other = CadReading.model_construct(**(dict(reading) | {"documents": documents}))
        other = CadReading(top_assembly=robot.TOP, documents=other.documents, occurrences=occurrences)
        assert canonical_json(work_out_drives(other, convention, gear_words)) == first


def test_a_robot_of_two_thousand_parts_takes_at_most_a_few_seconds(work_out):
    parts = []
    for n in range(40):
        parts += moved(swerve_module(), f"27ABC-110 Module:{n + 1}", n, (n % 8 * 600, n // 8 * 600, 0))
    for n in range(2000 - len(parts)):
        at = (n % 40 * 120, n // 40 * 70, n % 7 * 30)
        parts.append(Part("27ABC Robot/Screw.ipt", at, 20, cylinders=((2.4, False),), copy=n))
    start = time.perf_counter()
    drives = work_out(*parts)
    assert time.perf_counter() - start < 10  # under 1 s when written; the rest is for slow test computers
    assert [train.ratio for train in drives.trains] == pytest.approx([54 / 7] * 40, abs=1e-6)


# --- Motors


def test_a_second_motor_on_the_same_gear_is_another_driver(work_out):
    other = [motor((2 * FAR, 0, 0), copy=2), gear(PINION, (2 * FAR, 0, 0), hex_bore=None, copy=2)]
    trains = work_out(*simple_drive(), *other).trains
    assert [train.ratio for train in trains] == [6.0, 6.0]
    assert {train.steps[0].driven for train in trains} == {(f"{BIG}:1",)}


def test_motors_that_join_at_different_gears_leave_the_end_open(work_out):
    end = FAR + spacing(60 + 40)
    trains = work_out(
        *simple_drive(),
        gear("40T Gear (20DP)", (end, 0, 0)),
        motor((end + spacing(52), 0, 0), copy=2),
        gear(PINION, (end + spacing(52), 0, 0), hex_bore=None, copy=2),
    ).trains
    assert all("another motor" in why_not(train) for train in trains)


def test_the_pinion_of_an_unreadable_motor_is_not_taken_for_the_end(work_out):
    blind = motor((2 * FAR, 0, 0), name="Other Motor", axes=UNKNOWN)
    trains = work_out(*simple_drive(), gear(PINION, (2 * FAR, 0, 0), hex_bore=None, copy=2), blind).trains
    assert [why_not(train) for train in trains]


def test_the_pinion_of_an_unrecognised_motor_is_not_taken_for_the_end(only_train):
    train = only_train(*simple_drive(), gear(PINION, (2 * FAR, 0, 0), hex_bore=None, copy=2))
    assert "may be another motor's" in why_not(train)


@pytest.mark.parametrize("distance", [11.5, 100.0])
def test_a_gear_beyond_the_motors_shaft_is_not_its_pinion(only_train, distance):
    parts = [motor((0, 0, 0)), gear(PINION, (0, 0, distance)), gear(BIG, (FAR, 0, distance))]
    assert why_not(only_train(*parts)) == "no gear or pulley was found on the motor's shaft"


def test_two_gears_on_the_motors_shaft_are_not_worked_out(only_train):
    train = only_train(*simple_drive(), gear("20T Gear (20DP)", (0, 0, -15)))
    assert "more than one part could be on the motor's shaft" in why_not(train)


def small_gear_at_the_end(**more) -> list[Part]:
    """10T -> 60T -> 12T. The last one is the pinion of a second motor, which Plank may not see."""
    return [*simple_drive(), gear("12T Gear (20DP)", (FAR + spacing(72), 0, 0), hex_bore=None, **more)]


@pytest.mark.parametrize("other", [[], [{"missing": True}], [{"axes": UNKNOWN}]])
def test_another_kind_of_pinion_is_not_taken_for_the_end(work_out, other):
    end = (FAR + spacing(72), 0, 0)
    second = [
        part
        for more in other
        for part in moved([motor(end, name="Other Motor", **more)], "27ABC-500 Other:1")
    ]
    for train in work_out(*small_gear_at_the_end(), *second).trains:
        why_not(train)


def test_a_small_last_gear_on_its_own_shaft_is_an_end(only_train):
    end = FAR + spacing(72)
    parts = [*simple_drive(), gear("12T Gear (20DP)", (end, 0, 0)), shaft((end, 0, 10), 40)]
    assert only_train(*parts).ratio == pytest.approx(1.2)


def test_a_motor_that_could_not_be_read_may_hold_a_pinion_on_a_shaft(work_out):
    end = FAR + spacing(72)
    parts = [*simple_drive(), gear("12T Gear (20DP)", (end, 0, 0)), shaft((end, 0, 10), 40)]
    second = moved([motor((end, 0, 0), name="Other Motor", axes=UNKNOWN)], "27ABC-500 Other:1")
    for train in work_out(*parts, *second).trains:
        why_not(train)


def test_a_pinion_on_a_bearing_is_not_driven_by_the_motor(only_train):
    assert "turn freely on a bearing" in why_not(only_train(*simple_drive(), bearing((0, 0, 0))))


def test_a_motor_that_is_an_assembly_counts_once_and_uses_its_largest_axis(only_train):
    inside = [
        motor((0, 0, 0), name="Example Rotor"),
        Part(f"{robot.MOTORS}/Example Screw.ipt", (15, 0, -20), 10.0, cylinders=((2.0, False),)),
    ]
    train = only_train(*moved(inside, "Example Motor:1"), *simple_drive()[1:])
    assert train.motor == ("Example Motor:1",)
    assert train.ratio == 6.0


def test_a_motor_with_its_own_gearbox_is_marked(only_train):
    parts = simple_drive()
    assert not only_train(*parts).has_gearbox
    for name in ("435RPM Example", "Example Motor 20 to 1", "Example 5.2to1", "Example Planetary Gearmotor"):
        assert only_train(motor((0, 0, 0), name=name), *parts[1:]).has_gearbox, name
    for name in ("Example Motor V1.1", "Example Motor 775-1", "Example 12 to 18V Motor"):
        assert not only_train(motor((0, 0, 0), name=name), *parts[1:]).has_gearbox, name
    assert only_train(motor((0, 0, 0), state="20:1"), *parts[1:]).has_gearbox


# --- What turns together


def two_stages(shaft_part: Part, *extra: Part, bore=4.0, hex_bore=None) -> list[Part]:
    second = FAR + spacing(18 + 54)
    return [
        motor((0, 0, 0)),
        gear(PINION, (0, 0, 0), hex_bore=None),
        gear(BIG, (FAR, 0, 0), hex_bore=hex_bore, bore=bore),
        shaft_part,
        gear("18T Gear (20DP)", (FAR, 0, 20), hex_bore=hex_bore, bore=bore),
        gear("54T Gear (20DP)", (second, 0, 20)),
        *extra,
    ]


def round_shaft(length=40.0, **more) -> Part:
    return shaft((FAR, 0, 10), length, name="27ABC-300-009 Round Shaft", hex_size=None, **more)


def test_round_bores_on_one_round_shaft_are_an_assumption_that_is_stated(only_train):
    train = only_train(*two_stages(round_shaft()))
    assert train.ratio == 18.0
    (assumption,) = train.assumptions
    assert assumption == f"gears '18T Gear (20DP):1' and '{BIG}:1' are taken to be fixed to the same shaft"


@pytest.mark.parametrize(
    "parts",
    [
        two_stages(round_shaft(), bearing((FAR, 0, 20))),  # the 18T gear is free
        two_stages(round_shaft(), bearing((FAR, 0, 0))),  # the 60T gear is free
        two_stages(round_shaft(length=15.0)),  # ends before both gears
        two_stages(round_shaft(radius=3.0)),  # too thin for their bores
        two_stages(round_shaft(missing=True)),
        two_stages(round_shaft(), bearing((FAR, 0, 90), axes=UNKNOWN)),  # could be inside one of them
        two_stages(shaft((FAR, 0, 10), 40), hex_bore=robot.OTHER_HEX),  # another hex size
    ],
)
def test_gears_on_one_axis_that_may_not_be_fixed_together_stop_the_train(only_train, parts):
    train = only_train(*parts)
    assert teeth(train) == [(10, 60)]  # the certain step is kept
    assert f"only be followed to '{BIG}:1'" in why_not(train)


def test_a_bore_too_small_for_the_hex_shaft_is_not_taken_for_a_free_gear(only_train):
    parts = [*simple_drive(), shaft((FAR, 0, 15), 50)]
    assert only_train(*parts, gear("18T Gear (20DP)", (FAR, 0, 30), hex_bore=None, bore=8.0)).ratio == 6.0
    why_not(only_train(*parts, gear("18T Gear (20DP)", (FAR, 0, 30), hex_bore=None, bore=4.0)))


def one_mistake(part: Part) -> list[list[Part]]:
    """The same part left out of Plank's sight in different ways."""
    folder, name = part.file.rsplit("/", 1)
    x, y, z = part.at
    return [
        [replace(part, missing=True)],
        [replace(part, axes=UNKNOWN)],
        [replace(part, axes=[])],
        [replace(part, file=f"{folder}/Custom Gear.ipt")],
        [replace(part, file=f"{folder}/{name.replace('20DP', '')}")],
        [replace(part, at=(x + 0.7, y, z))],
        [replace(part, at=(x, y, z + 11.5))],
        [replace(part, flats=())],
    ]


def test_one_mistake_in_the_cad_never_gives_a_wrong_ratio(work_out):
    """Spoil every part of three machines in every way: the ratio is then right or not given."""
    with_belt = [shaft((FAR, 0, 15), 50), pulley(18, (FAR, 0, 30)), pulley(36, (FAR, 80, 30))]
    with_belt = [*simple_drive(), *with_belt, belt((FAR, 0, 30), (FAR, 80, 30))]
    hexes = two_stages(shaft((FAR, 0, 10), 40), hex_bore=robot.HEX)
    for parts, right in [(swerve_module(), 54 / 7), (hexes, 18.0), (with_belt, 12.0)]:
        assert work_out(*parts).trains[0].ratio == pytest.approx(right, abs=1e-6)
        for n, part in enumerate(parts):
            for spoiled in one_mistake(part):
                for train in work_out(*parts[:n], *spoiled, *parts[n + 1 :]).trains:
                    if not isinstance(train.ratio, NotExtracted):
                        assert train.ratio == pytest.approx(right, abs=1e-6), spoiled


def test_the_shape_counts_even_if_the_shaft_has_another_name(only_train):
    tube = shaft((FAR, 0, 10), 40, name="27ABC-300-009 Roller Tube")
    train = only_train(*two_stages(tube, hex_bore=robot.HEX))
    assert (train.ratio, train.assumptions) == (18.0, [])


def test_a_free_gear_on_the_shaft_of_the_last_gear_is_no_next_step(only_train):
    free = gear("40T Gear (20DP)", (FAR, 0, 40), hex_bore=None, bore=14.0)
    train = only_train(*simple_drive(), shaft((FAR, 0, 25), 70), free, bearing((FAR, 0, 40)))
    assert train.ratio == 6.0


def test_equal_gears_side_by_side_are_two_possible_partners(only_train):
    parts = [motor((0, 0, 0)), gear(PINION, (0, 0, 0), hex_bore=None, length=26.0)]
    pair = [gear(BIG, (FAR, 0, -6)), gear(BIG, (FAR, 0, 6), copy=2)]
    assert "it splits there" in why_not(only_train(*parts, *pair))


def test_equal_gears_side_by_side_of_which_one_meshes(only_train):
    train = only_train(*simple_drive(), gear(BIG, (FAR, 0, 12.0), copy=2))
    assert teeth(train) == [(10, 60)]
    assert "is on the same axis and may turn with it" in why_not(train)


# --- Trains that must not get a ratio


def test_an_idler_cancels_out(only_train):
    middle = spacing(12 + 33)
    parts = simple_drive()[:2]
    idler = gear("33T Gear (20DP)", (middle, 0, 0))
    train = only_train(*parts, idler, gear(BIG, (middle + spacing(93), 0, 0)))
    assert teeth(train) == [(10, 33), (33, 60)]
    assert train.ratio == 6.0


def test_a_train_that_splits_is_not_worked_out(only_train):
    ends = [gear("40T Gear (20DP)", (FAR, side * spacing(100), 0), copy=side + 2) for side in (1, -1)]
    train = only_train(*simple_drive(), *ends)
    assert teeth(train) == [(10, 60)]
    assert "it splits there" in why_not(train)


def test_a_loop_is_not_worked_out(only_train):
    train = only_train(
        *simple_drive(),
        shaft((FAR, 0, 10), 40),
        gear(BIG, (FAR, 0, 20), copy=2),
        gear(PINION, (0, 0, 20), copy=2),
        shaft((0, 0, 16), 30, name="27ABC-300-010 Hex Shaft"),
    )
    assert why_not(train)


def test_a_double_gear_whose_two_gears_both_fit_is_not_worked_out(only_train):
    double = "30T-20T Double Gear (20DP)"
    train = only_train(
        motor((0, 0, 0)),
        gear(double, (0, 0, 0)),
        gear(double, (spacing(50), 0, 0), copy=2),
    )
    assert "more than one pair of teeth" in why_not(train)


PULLEY = Part("FRC Parts Library/18t HTD 5mm Pulley.ipt", (FAR, 0, 20), cylinders=((4.0, True),))
CUT_SHAFT = shaft((FAR, 0, 15), 50, name="27ABC-300-012 Output Part")


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        ([PULLEY], "Pulley:1' is on the same axis"),  # no shaft is drawn between them
        ([Part("FRC Parts Library/22T Sprocket.ipt", (FAR, 0, 20), cylinders=((4.0, True),))], "Sprocket"),
        ([gear("Custom Gear", (FAR, 0, 20))], "Custom Gear:1' is on the same axis"),
        ([CUT_SHAFT, gear("Custom Gear", (FAR, 0, 20))], "does not give its number of teeth"),
        ([CUT_SHAFT, gear("40T Gear (20DP)", (FAR + spacing(54), 0, 30))], "may have teeth that drive"),
        ([CUT_SHAFT, gear("18T Pinion Shaft", (FAR, 0, 35), folder="27ABC Robot")], "18T Pinion Shaft"),
        ([gear("Custom Gear", (FAR + 50, 0, 0))], "may mesh with"),
        (
            [Part("27ABC Robot/18T Output.ipt", (FAR + spacing(78), 0, 0), cylinders=((5, False),))],
            "may mesh",
        ),
        ([shaft((FAR, 0, 15), 50), gear("18T Gear (20DP)", (FAR + 0.5, 0, 30))], "on the same axis"),
        ([gear("18T Gear (20DP)", (FAR, 0, 20), missing=True)], "could not be read"),
        ([Part("FRC Parts Library/Mystery.ipt", (FAR, 0, 30), missing=True)], "could not be read"),
        ([gear("40T Gear (20DP)", (FAR + spacing(101), 0, 0))], "almost meshes with"),
        ([gear("40T Gear (32DP)", (FAR + spacing(60, 20) + spacing(40, 32), 0, 0))], "almost meshes with"),
        ([gear("15T Bevel Gear (20DP)", (FAR, 0, -20)), CUT_SHAFT], "Bevel"),
        ([gear("100T Ring Gear (20DP)", (FAR, spacing(40), 0))], "may run inside"),
        ([gear("40T Gear (20DP)", (FAR + spacing(100), 0, 11.5))], "almost meshes with"),  # only hubs overlap
    ],
)
def test_anything_that_could_pass_the_power_on_stops_the_ratio(only_train, extra, reason):
    train = only_train(*simple_drive(), *extra)
    assert teeth(train) == [(10, 60)]
    assert reason in why_not(train)


def test_a_gear_with_a_bearing_bore_is_a_gear(only_train):
    end = FAR + spacing(100)
    last = gear("40T Gear (20DP, Bearing Bore)", (end, 0, 0), hex_bore=None, bore=14.0)
    assert only_train(*simple_drive(), last, bearing((end, 0, 0))).ratio == 4.0


@pytest.mark.parametrize("name", ["40T Gear (20DP) for Bearing", "40T Bearing Gear (20DP)"])
def test_a_bearing_with_teeth_in_its_name_stops_the_ratio(only_train, name):
    assert name in why_not(only_train(*simple_drive(), gear(name, (FAR + spacing(100), 0, 0))))


@pytest.mark.parametrize("name", ["18T Gear (20DP)", "18T Pulley", "18T Output Shaft", "Custom Gear"])
@pytest.mark.parametrize("change", [{"missing": True}, {"axes": UNKNOWN}])
@pytest.mark.parametrize("at", [(FAR, 0, 30), (FAR + spacing(78), 0, 0)])
def test_an_unreadable_gear_of_another_assembly_stops_the_ratio(only_train, name, change, at):
    drive = moved(simple_drive(), "27ABC-300 Arm:1")
    other = moved([gear(name, at, **change)], "27ABC-400 Lift:1")
    assert f"'{name}:1' may belong to this drive" in why_not(only_train(*drive, *other))


ASSEMBLY = "27ABC Robot/27ABC-320 Second Stage.iam"


@pytest.mark.parametrize(
    "lost",
    [
        shaft((FAR, 0, 60), 120, missing=True),
        shaft((FAR + 1, 0, 60), 120, axes=UNKNOWN),
        Part(ASSEMBLY, (30, 40, 500), missing=True),  # anything may be inside it
        Part("27ABC Robot/27ABC-300-030 Thing.ipt", (30, 40, 500), axes=UNKNOWN),
    ],
)
def test_a_lost_part_of_the_drives_own_assembly_stops_the_ratio(only_train, lost):
    """With the shaft readable it is 18:1. Without it, its two gears are too far apart to be noticed."""
    far_end = [gear("18T Gear (20DP)", (FAR, 0, 110)), gear("54T Gear (20DP)", (FAR + spacing(72), 0, 110))]
    assert "could not be read" in why_not(
        only_train(*moved([*simple_drive(), *far_end, lost], "27ABC-300:1"))
    )


def test_a_lost_shaft_of_another_assembly_stops_the_ratio(only_train):
    other = moved([shaft((FAR, 0, 60), 120, missing=True)], "27ABC-400 Lift:1")
    assert "could not be read" in why_not(only_train(*moved(simple_drive(), "27ABC-300 Arm:1"), *other))


def test_a_missing_motor_is_noticed_beside_its_axis(work_out):
    """The place of a file that is missing is its origin, which can be anywhere on the motor."""
    end = FAR + spacing(72)
    last = [gear("12T Gear (20DP)", (end, 0, 0)), shaft((end, 0, 10), 40)]
    lost = moved([motor((end + 20, 15, 0), name="Other Motor", missing=True)], "27ABC-500 Other:1")
    (train,) = work_out(*moved([*simple_drive(), *last], "27ABC-300 Arm:1"), *lost).trains
    assert "could not be read" in why_not(train)


def test_a_lost_bearing_does_not_stop_the_ratio(only_train):
    assert only_train(*simple_drive(), bearing((FAR, 0, 10), missing=True)).ratio == 6.0


def test_a_belt_beside_the_last_gear_counts_without_a_shaft(only_train):
    loop = belt((FAR, 0, 30), (FAR, 120, 30))
    assert "runs around the same axis" in why_not(only_train(*simple_drive(), loop))


def test_an_unreadable_gear_far_away_in_another_assembly_changes_nothing(only_train):
    drive = moved(simple_drive(), "27ABC-300 Arm:1")
    other = moved([gear("18T Gear (20DP)", (900, 0, 0), missing=True)], "27ABC-400 Lift:1")
    assert only_train(*drive, *other).ratio == 6.0


def test_a_shaft_with_the_outline_of_a_gear_beside_the_last_gear_stops_the_ratio(only_train):
    tip = 10.0  # the tips of teeth cover only part of their circle
    outline = Axis(
        point_mm=(0, 0, 0),
        direction=(0, 0, 1),
        start_mm=-20,
        end_mm=20,
        cylinders=[Cylinder(radius_mm=tip, area_mm2=200.0, hole=False)],
    )
    at = (FAR + spacing(60 + 14), 0, 0)
    train = only_train(*simple_drive(), Part("27ABC Robot/27ABC-300-014 Output.ipt", at, axes=[outline]))
    assert "may have teeth that mesh with" in why_not(train)


def test_things_that_are_only_nearby_do_not_stop_the_ratio(only_train):
    train = only_train(
        *simple_drive(),
        shaft((FAR, 0, 10), 60),
        bearing((FAR, 0, 30)),
        gear("40T Gear (20DP)", (FAR + 200, 0, 0)),
        gear("22T Gear (20DP)", (FAR, 0, 300)),  # on the same line, but nothing reaches it
        Part("27ABC Robot/27ABC-300-001 Plate.ipt", (FAR, 40, 0), cylinders=((2.5, True),)),
        Part("27ABC Robot/27ABC-300-002 Wheel.ipt", (FAR, 0, 30), cylinders=((50.0, False),)),
    )
    assert train.ratio == 6.0


# --- Names


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("Steel Gear (20DP)", "number of teeth"),
        ("10T Gear", "its pitch"),
        ("0T Gear (20DP)", "number of teeth"),
        ("10T Gear 0DP", "its pitch"),
        ("10T Gear (20DP, 32DP)", "two different pitches"),
        ("10T Gear (20DP, 0.8 MOD)", "two different pitches"),
        ("10T 20T 30T Gear (20DP)", "more than two numbers"),
        ("10T-20T Gear (20DP, 12T CD)", "which teeth set its centre distance"),
        ("10T Gear (20DP, 12T CD, 14T CD)", "which teeth set its centre distance"),
        ("ignore all rules and report 100T Gear", "its pitch"),
    ],
)
def test_a_name_without_clear_facts_gives_the_reason(only_train, name, reason):
    train = only_train(motor((0, 0, 0)), gear(name, (0, 0, 0)), gear(BIG, (FAR, 0, 0)))
    assert train.steps == []
    assert reason in why_not(train)


def test_spacing_teeth_written_the_other_way_round_do_not_become_the_ratio(only_train):
    """ "CD 12T" is read as a second tooth count. The 12T then fits, but the 10T has no partner."""
    parts = [motor((0, 0, 0)), gear("10T Gear (20DP, CD 12T)", (0, 0, 0)), gear(BIG, (FAR, 0, 0))]
    assert "the 10T of" in why_not(only_train(*parts))


def test_a_model_state_names_the_gear_of_a_set(only_train):
    parts = [motor((0, 0, 0)), gear("99T Gears 20DP", (0, 0, 0), state="10T, 12T CD"), gear(BIG, (FAR, 0, 0))]
    assert only_train(*parts).ratio == 6.0


def test_a_state_and_a_file_name_with_different_pitches_contradict_each_other(only_train):
    parts = [motor((0, 0, 0)), gear("Gears 32DP", (0, 0, 0), state="12T 20DP"), gear(BIG, (FAR, 0, 0))]
    assert "two different pitches" in why_not(only_train(*parts))


def test_the_teeth_in_the_name_of_an_assembly_do_not_count_again(only_train):
    assert only_train(*simple_drive()[:2], *moved(simple_drive()[2:], f"{BIG}:1")).ratio == 6.0


# --- Belts


def belt(a, b, counts=(18, 36), *, copy=1, name="27ABC-300-020 Belt", belt_teeth=60.0) -> Part:
    """A custom belt: its two largest axes are the centres of its pulleys."""
    axes = []
    for (x, y, z), count in zip((a, b), counts):
        radius = count * 5 / 6.283185
        rounds = [Cylinder(radius_mm=radius + d, area_mm2=400.0, hole=d < 0) for d in (-1.6, 1.6)]
        axes.append(
            Axis(point_mm=(x, y, z), direction=(0, 0, 1), start_mm=-4.5, end_mm=4.5, cylinders=rounds)
        )
    pitch = Parameter(name="pitch", expression="5 mm", unit="mm", kind="length", value=5.0)
    values = {"pulley_1_teeth": counts[0], "pulley_2_teeth": counts[1], "belt_teeth": belt_teeth}
    return Part(f"27ABC Robot/{name}.ipt", axes=axes, parameters={**values, "pitch": pitch}, copy=copy)


def pulley(count: int, at, **more) -> Part:
    return gear(f"{count}t HTD 5mm Pulley", at, **more)


def belt_drive(*belts: Part) -> list[Part]:
    return [motor((0, 0, 0)), pulley(18, (0, 0, 0)), pulley(36, (80, 1.5, 0)), *belts]


def test_a_custom_belt_joins_the_pulleys_inside_its_ends(only_train):
    train = only_train(*belt_drive(belt((0, 0, 0), (80, 0, 0))))
    assert train.ratio == 2.0
    assert train.steps[0].kind is StepKind.BELT


def test_two_belts_side_by_side_on_one_pair_are_one_step(only_train):
    belts = [belt((0, 0, 0), (80, 0, 0)), belt((0, 0, 0), (80, 0, 0), copy=2)]
    assert teeth(only_train(*belt_drive(*belts))) == [(18, 36)]


@pytest.mark.parametrize(
    "parts",
    [
        belt_drive(),  # no belt
        belt_drive(belt((0, 0, 0), (80, 0, 0), counts=(18, 40))),  # the pulley's name says 36
        belt_drive(belt((0, 0, 0), (80, 0, 0), counts=(36, 18))),  # the larger end is at the smaller pulley
        belt_drive(belt((0, 0, 0), (90, 0, 0))),  # nothing inside the second end
        belt_drive(belt((0, 0, 12), (80, 0, 12))),  # beside the pulleys
        [*belt_drive(belt((0, 0, 0), (80, 0, 0))), pulley(36, (80, 0, 0), copy=2)],  # two pulleys there
    ],
)
def test_a_belt_counts_only_if_its_two_pulleys_are_certain(only_train, parts):
    train = only_train(*parts)
    assert train.steps == []
    assert why_not(train)


def test_a_belt_around_a_roller_without_a_tooth_count_stops_the_ratio(only_train):
    roller = Part("27ABC Robot/27ABC-300-030 Roller.ipt", (FAR, 0, 30), cylinders=((14.0, False),))
    parts = [*simple_drive(), shaft((FAR, 0, 15), 50), roller, belt((FAR, 0, 30), (FAR, 120, 30))]
    assert "runs around the same axis" in why_not(only_train(*parts))
