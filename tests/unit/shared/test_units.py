import math

import pytest

from plank.shared import units
from plank.shared.units import UnitKind, to_plank


def test_inventor_values_become_plank_units():
    assert units.length_from_inventor(2.54) == pytest.approx(25.4)
    assert units.angle_from_inventor(math.pi) == pytest.approx(180)
    # 1 kg at 1 cm from the axis is 1 kg*cm2, which is 1 kg at 10 mm: 100 kg*mm2
    assert units.inertia_from_inventor(1) == pytest.approx(100)


def test_simulation_units():
    assert units.mm_to_m(1500) == pytest.approx(1.5)
    assert units.degrees_to_radians(180) == pytest.approx(math.pi)
    assert units.kg_mm2_to_kg_m2(1_000_000) == pytest.approx(1)


def test_gear_units():
    assert units.mm_to_inches(45.72) == pytest.approx(1.8)
    assert units.module_to_diametral_pitch(0.8) == pytest.approx(31.75)


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("in", "length"),
        ("mm", "length"),
        ("deg", "angle"),
        ("lbmass", "mass"),
        ("ul", "none"),
        ("Text", "text"),
    ],
)
def test_known_unit_names(name, kind):
    assert units.kind_of(name) == kind


@pytest.mark.parametrize("name", ["mm^2", "N m", "", "furlong"])
def test_unknown_unit_is_never_converted(name):
    assert units.kind_of(name) is UnitKind.OTHER
    with pytest.raises(ValueError):
        units.number_from_inventor(1, UnitKind.OTHER)


def test_parameter_numbers():
    assert units.number_from_inventor(10.16, UnitKind.LENGTH) == pytest.approx(101.6)
    assert units.number_from_inventor(5, UnitKind.NONE) == 5
    with pytest.raises(ValueError):
        units.number_from_inventor(5, UnitKind.TEXT)


@pytest.mark.parametrize(
    ("value", "unit", "plank"),
    [
        (0.5, "in", 12.7),
        (2, "cm", 20),
        (1, "ft", 304.8),
        (math.pi, "rad", 180),
        (500, "g", 0.5),
        (7, "ul", 7),
    ],
)
def test_typed_units_become_plank_units(value, unit, plank):
    assert to_plank(value, unit) == pytest.approx(plank)


def test_every_known_unit_converts():
    for kind in (UnitKind.LENGTH, UnitKind.ANGLE, UnitKind.MASS, UnitKind.NONE):
        for name in units._KINDS[kind]:
            to_plank(1, name)


@pytest.mark.parametrize("unit", ["text", "boolean", "mm^2", ""])
def test_other_units_do_not_convert(unit):
    with pytest.raises(ValueError):
        to_plank(1, unit)
