"""`calculate`: the only arithmetic that AI answers use. A small parser of its own: nothing is run as code.

It reads numbers with units, + - * / ^, brackets and the functions below. Every number carries what it
measures, so adding a length to a mass is refused instead of giving a wrong answer. An angle is something
measured too: rpm does not turn into m/s until somebody says how far one turn goes, as in `pi * 4 in / 1 rev`.

    expression := product (("+" | "-") product)*
    product    := signed (("*" | "/") signed)*
    signed     := "-" signed | power
    power      := value ("^" signed)?
    value      := number [unit ["^" whole number]] | unit | constant | function "(" expression, ... ")"
                | "(" expression ")" [unit ["^" whole number]]
"""

import math
import re
from dataclasses import dataclass
from fractions import Fraction

from plank.shared.units import MM_PER_INCH

LONGEST = 300  # characters
DEEPEST = 20  # brackets inside brackets
LARGEST_POWER = 100

MEASURES = ("length", "angle", "mass", "time")
BASE_UNITS = ("mm", "deg", "kg", "s")
Measure = tuple[Fraction, ...]  # the power of each of MEASURES: an area is (2, 0, 0, 0)


class CannotCalculate(ValueError):
    """The message says what is wrong with the expression."""


@dataclass(frozen=True)
class Quantity:
    value: float  # in BASE_UNITS
    measure: Measure


def _measure(length=0, angle=0, mass=0, time=0) -> Measure:
    return tuple(Fraction(power) for power in (length, angle, mass, time))


PLAIN = _measure()
ANGLE = _measure(angle=1)
_LENGTH, _MASS, _TIME = _measure(1), _measure(mass=1), _measure(time=1)
_FORCE, _TORQUE = _measure(1, mass=1, time=-2), _measure(2, mass=1, time=-2)
_POUND = 0.45359237  # kg, exact by definition
_GRAVITY = 9806.65  # mm/s^2, the standard value that defines a pound of force

UNITS = {
    "mm": Quantity(1, _LENGTH),
    "cm": Quantity(10, _LENGTH),
    "m": Quantity(1000, _LENGTH),
    "in": Quantity(MM_PER_INCH, _LENGTH),
    "ft": Quantity(12 * MM_PER_INCH, _LENGTH),
    "deg": Quantity(1, ANGLE),
    "rad": Quantity(math.degrees(1), ANGLE),
    "rev": Quantity(360, ANGLE),
    "kg": Quantity(1, _MASS),
    "g": Quantity(0.001, _MASS),
    "lb": Quantity(_POUND, _MASS),
    "s": Quantity(1, _TIME),
    "ms": Quantity(0.001, _TIME),
    "min": Quantity(60, _TIME),
    "rpm": Quantity(6, _measure(angle=1, time=-1)),
    "N": Quantity(1000, _FORCE),
    "lbf": Quantity(_POUND * _GRAVITY, _FORCE),
    "Nm": Quantity(1_000_000, _TORQUE),
}
CONSTANTS = {"pi": math.pi}

_TOKEN = re.compile(
    r"\s*(\d+(?:\.\d*)?(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?|[a-z]+\d?|\*\*|[-+*/^(),])",
    re.ASCII | re.IGNORECASE,
)


def calculate(expression: str, units: str = "") -> str:
    """The result as text, such as "1.2344 m/s". Without `units` it is in mm, degrees, kg and seconds."""
    try:
        result = _Parser(expression).whole()
        if units.strip():
            wanted = _Parser(units).whole()
            if result.measure != wanted.measure:
                raise CannotCalculate(
                    f"the result is {_name(result.measure)}, but {units.strip()!r} is {_name(wanted.measure)}"
                )
            value, unit = result.value / wanted.value, units.strip()
        else:
            value, unit = result.value, _base_unit(result.measure)
    except (OverflowError, ZeroDivisionError):
        raise CannotCalculate("the result is not a number: it divides by 0 or is far too large") from None
    if not math.isfinite(value):
        raise CannotCalculate("the result is far too large")
    return f"{value + 0.0:.10g} {unit}".rstrip()


def _name(measure: Measure) -> str:
    """Such as "length x time^-1"."""
    named = [f"{name}^{power}" if power != 1 else name for name, power in zip(MEASURES, measure) if power]
    return " x ".join(named) or "a plain number"


def _base_unit(measure: Measure) -> str:
    return " * ".join(f"{unit}^{p}" if p != 1 else unit for unit, p in zip(BASE_UNITS, measure) if p)


class _Parser:
    def __init__(self, text: str):
        if len(text) > LONGEST:
            raise CannotCalculate(f"it is longer than {LONGEST} characters. Split it into steps")
        self.tokens, self.at, self.depth = _tokens(text), 0, 0

    def whole(self) -> Quantity:
        result = self._sum()
        if self._next():
            raise CannotCalculate(f"did not expect {self._next()!r} there. Write every * yourself")
        return result

    def _next(self) -> str:
        return self.tokens[self.at] if self.at < len(self.tokens) else ""

    def _take(self, *wanted: str) -> str:
        """The next piece if it is one of `wanted`, otherwise ""."""
        found = self._next()
        if found not in wanted:
            return ""
        self.at += 1
        return found

    def _expect(self, wanted: str) -> None:
        if not self._take(wanted):
            raise CannotCalculate(f"expected {wanted!r} but found {self._next() or 'the end'!r}")

    def _sum(self) -> Quantity:
        left = self._product()
        while sign := self._take("+", "-"):
            right = self._product()
            if left.measure != right.measure:
                raise CannotCalculate(
                    f"cannot add or subtract {_name(left.measure)} and {_name(right.measure)}"
                )
            left = Quantity(left.value + right.value * (1 if sign == "+" else -1), left.measure)
        return left

    def _product(self) -> Quantity:
        left = self._signed()
        while sign := self._take("*", "/"):
            left = _times(left, self._signed(), 1 if sign == "*" else -1)
        return left

    def _signed(self) -> Quantity:
        self.depth += 1  # also stops "------1" from going too deep
        if self.depth > DEEPEST:
            raise CannotCalculate("too many brackets or signs inside each other")
        if self._take("-"):
            inside = self._signed()
            result = Quantity(-inside.value, inside.measure)
        else:
            result = self._power()
        self.depth -= 1
        return result

    def _power(self) -> Quantity:
        base = self._value()
        return _power(base, self._signed()) if self._take("^", "**") else base

    def _value(self) -> Quantity:
        token = self._next()
        self.at += 1
        if token[:1].isdigit() or token[:1] == ".":
            return self._with_unit(Quantity(float(token), PLAIN))
        if token == "(":
            inside = self._sum()
            self._expect(")")
            return self._with_unit(inside)
        if self._next() == "(" and token in FUNCTIONS:  # before the units: "min" is both
            return self._function(token)
        if token in UNITS:
            return UNITS[token]
        if token in CONSTANTS:
            return Quantity(CONSTANTS[token], PLAIN)
        if token[:1].isalpha():
            raise CannotCalculate(
                f"does not know {token!r}. Units: {', '.join(UNITS)}. Functions: {', '.join(FUNCTIONS)}."
                " Put in numbers for everything else"
            )
        raise CannotCalculate(f"expected a number but found {token or 'the end'!r}")

    def _with_unit(self, number: Quantity) -> Quantity:
        """The unit belongs to its number before anything else happens: 5 mm^2 is 5 square millimetres."""
        if self._next() not in UNITS:
            return number
        unit = UNITS[self._next()]
        self.at += 1
        if self._take("^", "**"):
            sign = -1 if self._take("-") else 1
            power = self._next()
            if not power.isdigit():
                raise CannotCalculate("the power of a unit must be a whole number")
            self.at += 1
            unit = _power(unit, Quantity(sign * float(power), PLAIN))
        return _times(number, unit, 1)

    def _function(self, name: str) -> Quantity:
        self._expect("(")
        given = [self._sum()]
        while self._take(","):
            given.append(self._sum())
        self._expect(")")
        least, most, function = FUNCTIONS[name]
        if not least <= len(given) <= most:
            raise CannotCalculate(f"{name} got {len(given)} values, which is the wrong number")
        try:
            return function(*given)
        except ValueError as error:
            if isinstance(error, CannotCalculate):
                raise
            raise CannotCalculate(f"{name} has no result for that value") from None


def _tokens(text: str) -> list[str]:
    tokens, at, text = [], 0, text.strip()
    while at < len(text):
        found = _TOKEN.match(text, at)
        if not found:
            raise CannotCalculate(f"cannot read {text[at : at + 10].strip()!r}")
        tokens.append(found[0].strip())
        at = found.end()
    if not tokens:
        raise CannotCalculate("there is nothing to calculate")
    return tokens


def _times(left: Quantity, right: Quantity, power: int) -> Quantity:
    value = left.value * right.value if power == 1 else left.value / right.value
    return Quantity(value, tuple(a + b * power for a, b in zip(left.measure, right.measure)))


def _power(base: Quantity, power: Quantity) -> Quantity:
    if power.measure != PLAIN:
        raise CannotCalculate("a power must be a plain number")
    if not abs(power.value) <= LARGEST_POWER:  # also for the result of infinity - infinity
        raise CannotCalculate(f"a power must be at most {LARGEST_POWER}")
    if base.measure != PLAIN and power.value != int(power.value):
        raise CannotCalculate("something with a unit can only have a whole power. Use sqrt for a square root")
    value = base.value**power.value
    if isinstance(value, complex):
        raise CannotCalculate("a negative number has no such power")
    if base.measure == PLAIN:
        return Quantity(value, PLAIN)
    return Quantity(value, tuple(p * int(power.value) for p in base.measure))


# --- Functions ----------------------------------------------------------------------------------------


def _of_angle(function):
    def apply(angle: Quantity) -> Quantity:
        if angle.measure != ANGLE:
            raise CannotCalculate("sin, cos and tan need an angle with its unit, such as sin(30 deg)")
        return Quantity(function(math.radians(angle.value)), PLAIN)

    return apply


def _to_angle(function):
    def apply(number: Quantity) -> Quantity:
        if number.measure != PLAIN:
            raise CannotCalculate("asin, acos and atan need a plain number")
        return Quantity(math.degrees(function(number.value)), ANGLE)

    return apply


def _atan2(y: Quantity, x: Quantity) -> Quantity:
    if y.measure != x.measure:
        raise CannotCalculate("atan2 needs two things of the same kind")
    return Quantity(math.degrees(math.atan2(y.value, x.value)), ANGLE)


def _sqrt(number: Quantity) -> Quantity:
    return Quantity(math.sqrt(number.value), tuple(power / 2 for power in number.measure))


def _best(choose):
    def apply(*numbers: Quantity) -> Quantity:
        if len({number.measure for number in numbers}) != 1:
            raise CannotCalculate("min and max can only compare things of the same kind")
        return choose(numbers, key=lambda number: number.value)

    return apply


FUNCTIONS = {  # name: (fewest values, most values, what it does)
    "sqrt": (1, 1, _sqrt),
    "abs": (1, 1, lambda number: Quantity(abs(number.value), number.measure)),
    "min": (1, 20, _best(min)),
    "max": (1, 20, _best(max)),
    "sin": (1, 1, _of_angle(math.sin)),
    "cos": (1, 1, _of_angle(math.cos)),
    "tan": (1, 1, _of_angle(math.tan)),
    "asin": (1, 1, _to_angle(math.asin)),
    "acos": (1, 1, _to_angle(math.acos)),
    "atan": (1, 1, _to_angle(math.atan)),
    "atan2": (2, 2, _atan2),
}
