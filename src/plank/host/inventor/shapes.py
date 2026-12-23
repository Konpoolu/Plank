"""Finds the lines that round faces of a part share, which show how gears, shafts and motors are placed.

Only arithmetic on faces that were already read. Lengths are in mm. docs/gear-ratios.md explains the use.
"""

import itertools
import math
from dataclasses import dataclass, field

from plank.host.inventor.tidy import tidy, tidy_vector
from plank.shared.extraction import MOST_AXES, Axis, Cylinder, Flats, Vector

SAME_LINE = 0.01  # mm between two axes that count as one
SAME_SIZE = 0.02  # mm between two radii, or two sizes across flats, that count as one
SAME_DIRECTION = 1e-6  # how far from parallel, as the sine of the angle
SAME_TURN = 1.0  # degrees


@dataclass(frozen=True, order=True)
class RoundFace:
    point: Vector  # anywhere on its axis
    direction: Vector
    radius: float
    area: float
    hole: bool


@dataclass(frozen=True, order=True)
class FlatFace:
    point: Vector
    outward: Vector  # away from the material


@dataclass
class _Line:
    point: Vector  # the one nearest to the part's origin
    direction: Vector
    faces: list[RoundFace] = field(default_factory=list)

    @property
    def area(self) -> float:
        return sum(sorted(face.area for face in self.faces))  # sorted: the order of adding changes the sum


def axes_of(rounds: list[RoundFace], flats: list[FlatFace], corners: tuple[Vector, Vector]) -> list[Axis]:
    """The axes with the most round area, largest first. `corners` are those of the box around the part."""
    lines: list[_Line] = []
    flats = sorted(flats)  # the first face of a group speaks for it, so the order must always be the same
    for face in sorted(rounds):
        new = _line(face.point, face.direction)
        line = next((known for known in lines if _same_line(known, new)), None)
        if line is None:
            lines.append(line := new)
        line.faces.append(face)
    lines.sort(key=lambda line: (-tidy(line.area), tidy_vector(line.point), tidy_vector(line.direction)))
    return [_axis(line, flats, corners) for line in lines[:MOST_AXES]]


def _line(point: Vector, direction: Vector) -> _Line:
    """Write one line in one way only, whichever of its points and of its two directions Inventor gave."""
    length = math.sqrt(_dot(direction, direction))
    first = next(part for part in direction if abs(part) > SAME_DIRECTION * length)
    direction = _scaled(direction, math.copysign(1 / length, first))
    return _Line(_minus(point, _scaled(direction, _dot(point, direction))), direction)


def _same_line(one: _Line, other: _Line) -> bool:
    turned = _cross(one.direction, other.direction)
    return _length(turned) < SAME_DIRECTION and math.dist(one.point, other.point) < SAME_LINE


def _axis(line: _Line, flats: list[FlatFace], corners: tuple[Vector, Vector]) -> Axis:
    ends = [_dot(corner, line.direction) for corner in itertools.product(*zip(*corners))]
    return Axis(
        point_mm=tidy_vector(line.point),
        direction=tidy_vector(line.direction),
        start_mm=tidy(min(ends)),
        end_mm=tidy(max(ends)),
        cylinders=_cylinders(line.faces),
        flats=_polygons(line, flats),
    )


def _cylinders(faces: list[RoundFace]) -> list[Cylinder]:
    """A bore is often split in several faces: put those of one size together. Largest area first."""
    found = []
    for hole in (False, True):
        for group in _groups([face for face in faces if face.hole is hole], lambda face: face.radius):
            area = sum(sorted(face.area for face in group))
            found.append(Cylinder(radius_mm=tidy(group[0].radius), area_mm2=tidy(area), hole=hole))
    return sorted(found, key=lambda c: (-c.area_mm2, c.radius_mm, c.hole))


def _polygons(line: _Line, flats: list[FlatFace]) -> list[Flats]:
    """Hex shafts and bores: flat faces around the line, all at one distance and evenly turned.

    Without the last two rules, any flat side of a plate would count. `count` is the number of sides, also
    when a shaft has a groove that splits each side in two.
    """
    sides = []
    for flat in flats:
        if abs(_dot(flat.outward, line.direction)) > SAME_DIRECTION:
            continue
        distance = _dot(_minus(flat.point, line.point), flat.outward)
        if abs(distance) > SAME_SIZE:
            sides.append((2 * abs(distance), distance < 0, flat.outward))  # facing the line means a hole
    found = []
    for hole in (False, True):
        for group in _groups([side for side in sides if side[1] is hole], lambda side: side[0]):
            count = _even_turns(line.direction, [outward for _, _, outward in group])
            if count:
                found.append(Flats(across_mm=tidy(group[0][0]), count=count, hole=hole))
    return sorted(found, key=lambda f: (f.across_mm, f.hole))


def _even_turns(axis: Vector, outward: list[Vector]) -> int | None:
    """The number of sides if they are evenly turned around the axis, such as 6 times 60 degrees."""
    across = _cross(axis, outward[0])
    angles = sorted(math.degrees(math.atan2(_dot(o, across), _dot(o, outward[0]))) % 360 for o in outward)
    # 359.9999 is the first side again, which rounding can make of its own 0
    angles = sorted(0.0 if angle > 360 - SAME_TURN else angle for angle in angles)
    turns = [angle for before, angle in zip([-360.0, *angles], angles) if angle - before > SAME_TURN]
    even = all(abs(angle - number * 360 / len(turns)) < SAME_TURN for number, angle in enumerate(turns))
    return len(turns) if len(turns) >= 3 and even else None


def _groups(items: list, size) -> list[list]:
    """Put items of nearly the same size together, smallest first."""
    groups: list[list] = []
    for item in sorted(items, key=size):
        if groups and size(item) - size(groups[-1][0]) < SAME_SIZE:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


def _dot(a: Vector, b: Vector) -> float:
    return sum(x * y for x, y in zip(a, b))


def _minus(a: Vector, b: Vector) -> Vector:
    return tuple(x - y for x, y in zip(a, b))


def _scaled(a: Vector, factor: float) -> Vector:
    return tuple(x * factor for x in a)


def _cross(a: Vector, b: Vector) -> Vector:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _length(a: Vector) -> float:
    return math.sqrt(_dot(a, a))
