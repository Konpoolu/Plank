"""The only place where values from Inventor are rounded.

Two readings of the same file gave one mass that differed in the 16th digit. Equal files must give equal
bytes, so the digits that can change are cut off. They are about a billion times smaller than anything that
can be made or measured.
"""

from collections.abc import Iterable

from plank.shared.extraction import Vector

DECIMALS = 9  # of a mm, degree, kg or kg*mm2
DIGITS = 12  # for large values, which have fewer reliable decimals


def tidy(value: float) -> float:
    return float(f"{round(value, DECIMALS):.{DIGITS}g}") + 0.0  # + 0.0 turns -0.0 into 0.0


def tidy_vector(values: Iterable[float]) -> Vector:
    return tuple(tidy(value) for value in values)
