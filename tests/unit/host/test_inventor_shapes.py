import math
import random

import pytest

from plank.host.inventor import shape_cache
from plank.host.inventor.reader import InventorError
from plank.host.inventor.self_test import HIGH, LONG, WIDE, sign_from
from plank.host.inventor.shape_cache import ShapeCache
from plank.host.inventor.shapes import FlatFace, RoundFace, axes_of
from plank.host.inventor.tidy import tidy, tidy_vector
from plank.shared.extraction import MOST_AXES, Inertia

X, Z = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
BOX = ((-50.0, -50.0, 0.0), (50.0, 50.0, 80.0))
SHA = "a" * 64


def round_face(radius, area, at=(0.0, 0.0), hole=False, height=0.0, direction=Z):
    return RoundFace((*at, height), direction, radius, area, hole)


def hexagon(across, hole=False, height=0.0, sides=6, at=(0.0, 0.0), turned=10.0):
    """The flat faces of a hex shaft along Z, or of a hex bore, where they face the axis."""
    faces = []
    for side in range(sides):
        turn = math.radians(60 * side + turned)
        away = (math.cos(turn), math.sin(turn), 0.0)
        point = (at[0] + across / 2 * away[0], at[1] + across / 2 * away[1], height)
        faces.append(FlatFace(point, tuple(-part if hole else part for part in away)))
    return faces


# --- Axes ---


def test_the_axis_with_the_most_round_area_comes_first():
    bolts = [round_face(2, 60, at=(20, n), hole=True) for n in range(8)]  # many, but small
    axes = axes_of([*bolts, round_face(10, 900), round_face(10, 600, height=30)], [], BOX)
    assert axes[0].point_mm == (0, 0, 0)
    assert [(c.radius_mm, c.area_mm2, c.hole) for c in axes[0].cylinders] == [(10, 1500, False)]
    assert (axes[0].start_mm, axes[0].end_mm) == (0, 80)
    assert len(axes) == MOST_AXES


def test_a_line_counts_once_whichever_way_it_points():
    opposite = round_face(5, 100, direction=(0.0, 0.0, -1.0), hole=True)
    (axis,) = axes_of([round_face(10, 900), opposite], [], BOX)
    assert axis.direction == (0, 0, 1)
    assert [(c.radius_mm, c.hole) for c in axis.cylinders] == [(10, False), (5, True)]


def test_parallel_lines_stay_apart():
    assert len(axes_of([round_face(5, 100), round_face(5, 100, at=(0.1, 0))], [], BOX)) == 2


def test_hex_shaft():
    (axis,) = axes_of([round_face(6.9, 300)], hexagon(12.7), BOX)
    assert [(f.across_mm, f.count, f.hole) for f in axis.flats] == [(12.7, 6, False)]


def test_hex_bore():
    (axis,) = axes_of([round_face(20, 900)], hexagon(12.7, hole=True), BOX)
    assert [(f.across_mm, f.count, f.hole) for f in axis.flats] == [(12.7, 6, True)]


def test_a_hexagon_is_seen_however_it_is_turned():
    """Rounding can put the first side at 359.9999 degrees. A real bevel gear lost its hex bore so."""
    for step in range(360):
        almost_z = (math.sin(step) * 1e-9, math.cos(step) * 1e-9, 1.0)
        bore = round_face(20, 900, direction=almost_z)
        sides = [FlatFace(f.point, (*f.outward[:2], 1e-9)) for f in hexagon(9.525, hole=True, turned=step)]
        (axis,) = axes_of([bore], sides, BOX)
        assert [f.count for f in axis.flats] == [6], step


def test_a_groove_that_splits_each_side_does_not_double_the_sides():
    flats = hexagon(12.7) + hexagon(12.7, height=40)
    (axis,) = axes_of([round_face(6.9, 300)], flats, BOX)
    assert [f.count for f in axis.flats] == [6]


def test_tiny_differences_do_not_split_one_hexagon():
    flats = [face for across in (12.7, 12.704) for face in hexagon(across)]
    (axis,) = axes_of([round_face(6.9, 300)], flats, BOX)
    assert len(axis.flats) == 1


def test_a_first_side_that_comes_again_a_hair_before_a_full_turn_counts():
    """Found in a real hex bore: 359.9999 degrees was thrown away instead of counted as 0."""
    flats = hexagon(12.7, hole=True)
    turn = math.radians(10 - 1e-5)
    away = (math.cos(turn), math.sin(turn), 0.0)
    again = FlatFace((6.35 * away[0], 6.35 * away[1], 40.0), tuple(-part for part in away))
    for faces in ([*flats, again], [*flats[1:], again]):
        (axis,) = axes_of([round_face(20, 900)], faces, BOX)
        assert [f.count for f in axis.flats] == [6]


def test_other_flat_sides_are_not_a_hexagon():
    plate = [FlatFace((30.0, 0.0, 0.0), X), FlatFace((-30.0, 0.0, 0.0), (-1.0, 0.0, 0.0))]
    ends = [FlatFace((0.0, 0.0, 80.0), Z)]
    (axis,) = axes_of([round_face(5, 100)], plate + ends + hexagon(12.7, sides=5), BOX)
    assert axis.flats == []


def test_a_hexagon_around_another_line_does_not_count():
    axes = axes_of([round_face(5, 100), round_face(4, 50, at=(30, 0))], hexagon(8, at=(30, 0)), BOX)
    assert [len(axis.flats) for axis in axes] == [0, 1]


def test_the_order_of_the_faces_does_not_change_the_result():
    rounds = [round_face(10 + n * 1e-7, 100 + n / 7, at=(n * 1e-6, 0)) for n in range(9)]
    rounds += [round_face(2, 60.1, at=(20, n), hole=True) for n in range(6)]
    flats = hexagon(12.7) + hexagon(12.7000001, height=40) + hexagon(8, hole=True)
    expected = axes_of(rounds, flats, BOX)
    shuffle = random.Random(27).shuffle
    for _ in range(20):
        shuffle(rounds)
        shuffle(flats)
        assert axes_of(rounds, flats, BOX) == expected


# --- Rounding ---


def test_noise_is_cut_off_and_nothing_else():
    assert tidy(0.1 + 0.2) == 0.3
    assert str(tidy(-1e-15)) == "0.0"  # not -0.0
    assert tidy(12345678.123456789) == 12345678.1235
    assert tidy_vector([25.4, -1.00000000000001]) == (25.4, -1)


# --- The sign of an inertia ---


def wedge(kg=0.07, xy=1.0, xx=1.0):
    """By hand, for a wedge of LONG x WIDE x HIGH cm, in kg*mm2."""
    return Inertia(
        xx=xx * 100 * kg * (WIDE**2 / 18 + HIGH**2 / 12),
        yy=100 * kg * (LONG**2 / 18 + HIGH**2 / 12),
        zz=100 * kg * (LONG**2 + WIDE**2) / 18,
        xy=xy * 100 * kg * LONG * WIDE / 36,
        yz=0,
        xz=0,
    )


def test_the_hand_calculation_is_right():
    """Adds up many small pieces of the wedge. The matrix entry is minus the integral of x*y."""
    steps = 400
    total = sum_xy = 0.0
    for i in range(steps):
        x = (i + 0.5) * LONG / steps
        for j in range(steps):
            y = (j + 0.5) * WIDE / steps
            if x / LONG + y / WIDE < 1:
                total += 1
                sum_xy += (x - LONG / 3) * (y - WIDE / 3)
    assert -100 * sum_xy / total == pytest.approx(wedge(kg=1).xy, rel=0.01)


def test_both_settings_of_inventor_are_recognised():
    assert sign_from(0.07, wedge(xy=1)) == 1
    assert sign_from(0.07, wedge(xy=-1)) == -1


@pytest.mark.parametrize("wrong", [wedge(xy=0), wedge(xy=1.1), wedge(xx=10)])
def test_a_wrongly_measured_block_stops_the_job(wrong):
    with pytest.raises(InventorError, match="measured a test block wrongly"):
        sign_from(0.07, wrong)


def test_a_block_without_mass_stops_the_job():
    with pytest.raises(InventorError):
        sign_from(0, wedge(kg=0))


# --- The shape cache ---


@pytest.fixture
def axes():
    return axes_of([round_face(6.9, 300)], hexagon(12.7), BOX)


def test_shapes_are_remembered_per_contents_and_model_state(tmp_path, axes):
    ShapeCache(tmp_path / "shapes").put(SHA, "Short", axes)
    cache = ShapeCache(tmp_path / "shapes")
    assert cache.get(SHA, "Short") == axes
    assert cache.get(SHA, None) is None
    assert cache.get("b" * 64, "Short") is None


def test_a_part_without_axes_is_remembered_too(tmp_path):
    cache = ShapeCache(tmp_path)
    cache.put(SHA, None, [])
    assert cache.get(SHA, None) == []


@pytest.mark.parametrize("damage", [b"", b"[{", b'[{"point_mm": 1}]', b"\xff\xfe"])
def test_a_damaged_file_is_read_again(tmp_path, axes, damage):
    cache = ShapeCache(tmp_path)
    cache.put(SHA, None, axes)
    (file,) = tmp_path.iterdir()  # also shows that no temporary file stays
    file.write_bytes(damage)
    assert cache.get(SHA, None) is None
    cache.put(SHA, None, axes)
    assert cache.get(SHA, None) == axes


def test_changed_shape_code_reads_everything_again(tmp_path, axes, monkeypatch):
    cache = ShapeCache(tmp_path)
    cache.put(SHA, None, axes)
    monkeypatch.setattr(shape_cache, "_code", lambda: "newer code")
    assert cache.get(SHA, None) is None


def test_without_a_folder_nothing_is_remembered(axes):
    cache = ShapeCache(None)
    cache.put(SHA, None, axes)
    assert cache.get(SHA, None) is None
