"""`calculate`: right answers, units that cannot be mixed up, and nothing that runs as code or takes long."""

import time

import pytest

from plank.server.context.calculator import DEEPEST, LONGEST, CannotCalculate, calculate


@pytest.mark.parametrize(
    "expression, units, result",
    [
        ("1 + 2 * 3", "", "7"),
        ("(1 + 2) * 3", "", "9"),
        ("10 - 4 - 3", "", "3"),
        ("24 / 4 / 2", "", "3"),
        ("2 ^ 3 ^ 2", "", "512"),
        ("-2 ^ 2", "", "-4"),
        ("2 ** -1", "", "0.5"),
        ("--3", "", "3"),
        ("1.5e3 + .5", "", "1500.5"),
        ("50/16 * 50/50 * 17/27 * 45/15", "", "5.902777778"),
        ("5 in", "", "127 mm"),
        ("1 in + 1 mm", "mm", "26.4 mm"),
        ("5 mm^2", "", "5 mm^2"),
        ("(5 mm)^2", "", "25 mm^2"),
        ("(2 + 3) in", "in", "5 in"),
        ("10 m / 2 s", "m/s", "5 m/s"),
        ("6000 rpm / 6", "rev/s", "16.66666667 rev/s"),
        ("6000 rpm / 6 * pi * 4 in / 1 rev", "ft/s", "17.45329252 ft/s"),
        ("1 lb", "kg", "0.45359237 kg"),
        ("1 lbf * 1 ft", "Nm", "1.355817948 Nm"),
        ("2 kg * 9.80665 m/s^2 * 0.5 m", "Nm", "9.80665 Nm"),
        ("sin(30 deg) + cos(pi / 3 * 1 rad)", "", "1"),
        ("atan2(1 in, 25.4 mm)", "deg", "45 deg"),
        ("sqrt(3 mm * 12 mm)", "mm", "6 mm"),
        ("min(3 in, 70 mm) + max(1 mm, 2 mm)", "", "72 mm"),
        ("5 min", "s", "300 s"),
        ("0 * -1", "", "0"),
    ],
)
def test_results(expression, units, result):
    assert calculate(expression, units) == result


@pytest.mark.parametrize(
    "expression, units, problem",
    [
        ("1 mm + 1 kg", "", "cannot add or subtract length and mass"),
        ("1 + 1 mm", "", "a plain number and length"),
        ("6000 rpm * 4 in", "m/s", "the result is length x angle x time^-1"),  # a forgotten "per turn"
        ("10 / 2 m/s", "m/s", "the result is length^-1 x time^-1"),
        ("sin(30)", "", "need an angle with its unit"),
        ("2 ^ (1 mm)", "", "a power must be a plain number"),
        ("(4 mm) ^ 0.5", "", "Use sqrt"),
        ("min(1 mm, 1 kg)", "", "same kind"),
        ("1 / 0", "", "divides by 0"),
        ("1 mm / 0 s", "", "divides by 0"),
        ("9e99 ^ 9", "", "far too large"),
        ("1e999", "", "far too large"),
        ("1e999 - 1e999", "", "far too large"),
        ("9 ^ 9 ^ 9", "", "at most 100"),
        ("(0 - 8) ^ 0.5", "", "no such power"),
        ("sqrt(0 - 1)", "", "no result"),
        ("sqrt(1, 2)", "", "wrong number"),
        ("2 3", "", "did not expect '3'"),
        ("(1 + 2", "", "expected ')'"),
        ("1 +", "", "found 'the end'"),
        ("", "", "nothing to calculate"),
        ("arm_ratio * 2", "", "cannot read"),
        ("ratio * 2", "", "does not know 'ratio'"),
        ("60:1", "", "cannot read"),
        ("5 mm", "furlong", "does not know 'furlong'"),
    ],
)
def test_refused(expression, units, problem):
    with pytest.raises(CannotCalculate, match=".*") as error:
        calculate(expression, units)
    assert problem in str(error.value)


@pytest.mark.parametrize(
    "attack",
    [
        "__import__('os').system('x')",
        "open('x')",
        "(1).__class__",
        "[1]",
        "1 if 1 else 2",
        "lambda: 1",
        "exit()",
        "1; 2",
        "'a' * 9",
        "1\x00",
        "٣ + 1",
        "(" * 5000,
        "1" * 5000,
    ],
)
def test_nothing_is_run(attack):
    with pytest.raises(CannotCalculate):
        calculate(attack)
    with pytest.raises(CannotCalculate):
        calculate("1", attack)


def test_the_hardest_expressions_are_quick():
    hard = ["(" * 200, "-" * 299 + "1", "1^" * 149 + "1", "9^99*" * 60 + "9", "sqrt(" * 60 + "9" + ")" * 0]
    started = time.perf_counter()
    for expression in hard:
        with pytest.raises(CannotCalculate):
            calculate(expression[:LONGEST])
    assert calculate("(" * (DEEPEST - 1) + "1" + ")" * (DEEPEST - 1)) == "1"
    assert calculate("1+" * 149 + "1") == "150"
    assert time.perf_counter() - started < 1
