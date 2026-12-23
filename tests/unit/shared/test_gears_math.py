import math
import random
from types import SimpleNamespace

import pytest

from plank.shared import gear_math as geometry
from plank.shared.extraction import Axis, Transform
from plank.shared.gear_math import Line

Z, X = (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)


def test_an_axis_is_moved_to_the_top_assembly_by_its_placement():
    # 5 to 15 mm along the part's own x axis. The placement turns x into y, then shifts
    axis = Axis(point_mm=(1.0, 2.0, 0.0), direction=X, start_mm=5.0, end_mm=15.0)
    quarter = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    line = geometry.place_axis(axis, Transform(rotation=quarter, translation_mm=(100.0, 0.0, 50.0)))
    assert line.middle == pytest.approx((98.0, 11.0, 50.0))
    assert line.direction == pytest.approx((0.0, 1.0, 0.0))
    assert line.half == 5.0


@pytest.mark.parametrize(
    "change", [{"direction": (0.0, 0.0, 0.0)}, {"direction": (0.0, 0.0, 2.0)}, {"end_mm": 0.0}]
)
def test_an_axis_that_makes_no_sense_is_not_used(change):
    values = {"point_mm": (0.0, 0.0, 0.0), "direction": Z, "start_mm": 0.0, "end_mm": 1.0} | change
    still = Transform(rotation=((1, 0, 0), (0, 1, 0), (0, 0, 1)), translation_mm=(0, 0, 0))
    assert geometry.place_axis(Axis(**values), still) is None


def test_distance_and_overlap_do_not_depend_on_order_or_direction():
    a, b = Line((0.0, 0.0, 0.0), Z, 5.0), Line((3.0, 4.0, 8.0), (0.0, 0.0, -1.0), 5.0)
    assert geometry.apart(a, b) == geometry.apart(b, a) == pytest.approx(5.0)
    assert geometry.overlap(a, b) == geometry.overlap(b, a) == pytest.approx(2.0)
    assert geometry.overlap(a, Line((0.0, 0.0, 20.0), Z, 5.0)) == pytest.approx(-10.0)


def test_axes_meet_only_at_a_right_angle_and_within_reach():
    a, b = Line((0.0, 0.0, -20.0), Z, 5.0), Line((20.0, 0.0, 0.0), X, 5.0)
    assert geometry.axes_meet(a, b, gap=0.127, reach_a=15.0, reach_b=15.0)
    assert not geometry.axes_meet(a, b, gap=0.127, reach_a=14.9, reach_b=15.0)
    missed = Line((20.0, 0.2, 0.0), X, 5.0)
    assert not geometry.axes_meet(a, missed, gap=0.127, reach_a=15.0, reach_b=15.0)
    slanted = Line((20.0, 0.0, 0.0), (math.cos(0.01), 0.0, math.sin(0.01)), 5.0)
    assert not geometry.axes_meet(a, slanted, gap=0.127, reach_a=15.0, reach_b=15.0)
    assert not geometry.axes_meet(a, Line((20.0, 0.0, 0.0), Z, 5.0), 0.127, 15.0, 15.0)


def test_parts_on_one_axis_cover_a_stretch_together():
    line = Line((0.0, 0.0, 0.0), Z, 1.0)
    whole = geometry.span(line, [line, Line((0.0, 0.0, 9.0), Z, 1.0)])
    assert (whole.middle, whole.half) == ((0.0, 0.0, 4.5), 5.5)


def test_the_quick_search_along_an_axis_finds_exactly_the_parts_on_it():
    chance = random.Random(3)

    def somewhere() -> Line:
        # Close to the z axis and to the limits, where the quick search could differ
        middle = (
            chance.choice([0.0, 0.1, 0.101, 0.5, 40.0]),
            chance.uniform(-0.2, 0.2),
            chance.uniform(-90, 90),
        )
        tilt = chance.choice([0.0, 0.0, 1e-6, 0.001, 0.02, 1.0])
        length = math.hypot(tilt, 1.0) * chance.choice([1, -1])
        return Line(middle, (tilt / length, 0.0, 1 / length), chance.uniform(0.1, 50))

    met = 0
    for _ in range(300):
        line, tolerance = somewhere(), chance.choice([0.0, 0.1, 0.5])
        parts = [SimpleNamespace(line=somewhere()) for _ in range(60)]
        expected = [part for part in parts if geometry.collinear(line, part.line, tolerance)]
        assert geometry.on_axis(line, parts, tolerance) == expected
        met += len(expected)
    assert 1000 < met < 17000  # some do and some do not
