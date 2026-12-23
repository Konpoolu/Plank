"""The only place units are converted.

Plank stores mm, degrees, kg and kg*mm2. Inventor's API returns its internal units whatever the document
shows: cm, radians and kg (https://help.autodesk.com/cloudhelp/2024/ENU/Inventor-API/files/UOM_Overview.htm).
"""

import math
from enum import StrEnum

MM_PER_INCH = 25.4


class UnitKind(StrEnum):
    LENGTH = "length"
    ANGLE = "angle"
    MASS = "mass"
    NONE = "none"  # a plain number
    TEXT = "text"
    BOOLEAN = "boolean"  # true or false
    OTHER = "other"  # a unit Plank does not convert, such as an area


# Names Inventor gives in Parameter.Units. Autodesk publishes no list. Most of these were seen in real robots
# or tried in Inventor 2027. A missing name becomes OTHER, which is reported and never read as a wrong number.
_KINDS = {
    UnitKind.LENGTH: {"mm", "cm", "m", "micron", "in", "inch", "mil", "ft", "foot", "yd", "mi"},
    UnitKind.ANGLE: {"deg", "rad", "grad"},
    UnitKind.MASS: {"kg", "g", "lbmass", "ozmass", "slug"},
    UnitKind.NONE: {"ul"},
    UnitKind.TEXT: {"text"},
    UnitKind.BOOLEAN: {"boolean"},
}


def kind_of(inventor_unit: str) -> UnitKind:
    """Say what an Inventor unit name measures."""
    name = inventor_unit.strip().casefold()
    return next((kind for kind, names in _KINDS.items() if name in names), UnitKind.OTHER)


# From Inventor's internal units to Plank's


def length_from_inventor(cm: float) -> float:
    return cm * 10


def angle_from_inventor(radians: float) -> float:
    return math.degrees(radians)


def inertia_from_inventor(kg_cm2: float) -> float:
    return kg_cm2 * 100


def number_from_inventor(value: float, kind: UnitKind) -> float:
    """Convert a numeric user parameter."""
    if kind is UnitKind.LENGTH:
        return length_from_inventor(value)
    if kind is UnitKind.ANGLE:
        return angle_from_inventor(value)
    if kind in (UnitKind.MASS, UnitKind.NONE):
        return value
    raise ValueError(f"a parameter of kind '{kind}' has no number to convert")


# From a unit a person types (an Inventor unit name) to Plank's units: mm, degrees, kg. Exact definitions
_TO_PLANK = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "micron": 0.001,
    "in": MM_PER_INCH,
    "inch": MM_PER_INCH,
    "mil": MM_PER_INCH / 1000,
    "ft": MM_PER_INCH * 12,
    "foot": MM_PER_INCH * 12,
    "yd": MM_PER_INCH * 36,
    "mi": MM_PER_INCH * 63360,
    "deg": 1.0,
    "rad": 180 / math.pi,
    "grad": 0.9,
    "kg": 1.0,
    "g": 0.001,
    "lbmass": 0.45359237,
    "ozmass": 0.45359237 / 16,
    "slug": 14.593902937206364,
    "ul": 1.0,
}


def to_plank(value: float, inventor_unit: str) -> float:
    """A number in an Inventor unit, in Plank's unit of its kind. ValueError for text and others."""
    factor = _TO_PLANK.get(inventor_unit.strip().casefold())
    if factor is None:
        raise ValueError(f"Plank cannot convert the unit '{inventor_unit}'")
    return value * factor


# From Plank's units to MuJoCo's: metres, radians, kg and kg*m2


def mm_to_m(mm: float) -> float:
    return mm / 1000


def degrees_to_radians(degrees: float) -> float:
    return math.radians(degrees)


def kg_mm2_to_kg_m2(kg_mm2: float) -> float:
    return kg_mm2 / 1_000_000


# Gears


def mm_to_inches(mm: float) -> float:
    return mm / MM_PER_INCH


def module_to_diametral_pitch(module_mm: float) -> float:
    return MM_PER_INCH / module_mm
