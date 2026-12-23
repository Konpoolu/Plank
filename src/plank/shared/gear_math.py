"""The geometry behind gear ratios: where parts are, and which of them touch, mesh or turn together.

No names and no settings here, only positions and sizes, in mm. `gear_trains.py` decides what each part is and
follows the power. docs/gear-ratios.md explains the rules.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from plank.shared.extraction import Axis, Transform, Vector
from plank.shared.units import MM_PER_INCH

# Two directions count as parallel within 0.26 degrees and as crossing within 0.06. Real robots are exact
PARALLEL = 0.99999
CROSSING = 0.001
TOUCHING_MM = 0.5  # parts closer than this along an axis may be fastened to each other
SAME_FLATS_MM = 0.1  # a hex shaft and the hex hole that fits it
ROUNDING_MM = 1e-6  # so that a distance exactly at a limit passes whatever its last decimal is
SAME_PITCH = 1e-6  # relative: 0.8 module is 31.75 DP, which does not run with 32 DP


def _dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _minus(a: Vector, b: Vector) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


@dataclass(frozen=True)
class Line:
    """An axis in the top assembly, and how much of it the part covers."""

    middle: Vector  # half way along the part
    direction: Vector  # length 1
    half: float  # half the part's length along the axis

    def across(self, point: Vector) -> float:
        """Distance from a point to this line."""
        gap = _minus(point, self.middle)
        along = _dot(gap, self.direction)
        return math.sqrt(max(_dot(gap, gap) - along * along, 0.0))


class HasLine(Protocol):
    line: Line


def place_axis(axis: Axis, transform: Transform) -> Line | None:
    """Move an axis from the part's own coordinates to the top assembly. None if its numbers make no sense."""
    # Written out, because a robot has thousands of axes and loops over three numbers are slow
    start, end, along = axis.start_mm, axis.end_mm, axis.direction
    row_x, row_y, row_z = transform.rotation
    x, y, z = _dot(row_x, along), _dot(row_y, along), _dot(row_z, along)
    length = math.sqrt(x * x + y * y + z * z)
    if abs(length - 1) > 0.001 or end <= start:
        return None
    (px, py, pz), (dx, dy, dz), (tx, ty, tz) = axis.point_mm, along, transform.translation_mm
    half_way = (start + end) / 2
    own = (px + half_way * dx, py + half_way * dy, pz + half_way * dz)
    middle = (_dot(row_x, own) + tx, _dot(row_y, own) + ty, _dot(row_z, own) + tz)
    return Line(middle, (x / length, y / length, z / length), (end - start) / 2)


def parallel(a: Line, b: Line) -> bool:
    return abs(_dot(a.direction, b.direction)) > PARALLEL


def apart(a: Line, b: Line) -> float:
    """Distance between two parallel lines. The larger of both views, so that their order cannot matter."""
    return max(a.across(b.middle), b.across(a.middle))


def overlap(a: Line, b: Line) -> float:
    """How far two parts on parallel axes lie beside each other. Negative is the gap between them."""
    along = abs(_dot(_minus(b.middle, a.middle), a.direction))
    return min(a.half + b.half - along, 2 * a.half, 2 * b.half)


def within(a: Line, b: Line, distance: float) -> bool:
    """A quick first test: False if the axes of two parts beside each other must be further apart."""
    return math.dist(a.middle, b.middle) <= distance + a.half + b.half


def collinear(a: Line, b: Line, tolerance: float) -> bool:
    limit = tolerance + ROUNDING_MM
    return a.across(b.middle) <= limit and b.across(a.middle) <= limit and parallel(a, b)


def on_axis[Part: HasLine](line: Line, parts: Iterable[Part], tolerance: float) -> list[Part]:
    """The parts for which `collinear(line, part.line, tolerance)` holds, in the same order.

    Nearly all parts of a robot are far from any one axis. So the distance is first worked out here, without a
    call for each part.
    """
    middle, limit = line.middle, tolerance + ROUNDING_MM
    (mx, my, mz), (dx, dy, dz) = middle, line.direction
    almost = limit * limit * 1.001
    found = []
    for part in parts:
        px, py, pz = part.line.middle
        x, y, z = px - mx, py - my, pz - mz
        along = x * dx + y * dy + z * dz
        square = x * x + y * y + z * z - along * along
        if square > almost:
            continue
        # The rest of `collinear`
        if math.sqrt(max(square, 0.0)) <= limit and part.line.across(middle) <= limit:
            if parallel(line, part.line):
                found.append(part)
    return found


def span(line: Line, parts: list[Line]) -> Line:
    """The stretch of `line` that parts on it cover together."""
    ends = []
    for part in parts:
        along = _dot(_minus(part.middle, line.middle), line.direction)
        ends += [along - part.half, along + part.half]
    centre = (min(ends) + max(ends)) / 2
    middle = tuple(m + centre * d for m, d in zip(line.middle, line.direction))
    return Line(middle, line.direction, (max(ends) - min(ends)) / 2)


def passes_through(shaft: Line, part: Line) -> bool:
    """Does the shaft reach past the middle of the part? Both must be on one axis."""
    return abs(_dot(_minus(part.middle, shaft.middle), shaft.direction)) <= shaft.half


# --- Gears --------------------------------------------------------------------------------------------


def pitch_radius(teeth: float, pitch: float) -> float:
    """The circle on which a gear rolls. `pitch` is the diametral pitch (DP)."""
    return teeth / (2 * pitch) * MM_PER_INCH


def same_pitch(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=SAME_PITCH)


def axes_meet(a: Line, b: Line, gap: float, reach_a: float, reach_b: float) -> bool:
    """Do two axes cross at a right angle, no further from each part than it can reach?"""
    turn = _dot(a.direction, b.direction)
    if abs(turn) > CROSSING:
        return False
    between = _minus(b.middle, a.middle)
    square = 1 - turn * turn
    along_a = (_dot(between, a.direction) - turn * _dot(between, b.direction)) / square
    along_b = (turn * _dot(between, a.direction) - _dot(between, b.direction)) / square
    point_a = tuple(m + along_a * d for m, d in zip(a.middle, a.direction))
    point_b = tuple(m + along_b * d for m, d in zip(b.middle, b.direction))
    return (
        math.dist(point_a, point_b) <= gap + ROUNDING_MM
        and abs(along_a) - a.half <= reach_a + ROUNDING_MM
        and abs(along_b) - b.half <= reach_b + ROUNDING_MM
    )


def flats_fit(outside: tuple[float, ...], hole: tuple[float, ...]) -> bool:
    """Is one of these shafts' hex (or square) the size of one of these holes?"""
    return any(abs(a - b) <= SAME_FLATS_MM for a in outside for b in hole)
