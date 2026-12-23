"""Checks an answer of the local model against the facts it names. Ordinary code: a model can be wrong.

Every number in an answer must stand in one of those facts, with the same unit, or come from the calculator.
"""

import re

from plank.server.context.evidence import Fact, question_words, subjects
from plank.server.context.search import has_word, tokens_of

# A question about one of these gets its numbers only from cells that are about it
_KINDS = ("port", "ratio", "mass", "limit", "diameter", "material")
_COUNTED = re.compile(r"\b(how many|number of|count of)\b", re.I)
_COUNT = re.compile(r"(?:Quantity|Copies[^:;]*): (\d+)|\b(\d+)(?:T\b| (?:placed|of|parts?|files?)\b)")

_UNIT = r"(?:mm|cm|m|in|inch|inches|ft|deg|degrees?|°|rad|kg|g|lbs?|pounds?|rpm|Nm|N|s|ms|%|kg·mm²|teeth|T)"
# 12, 0.5, 6:1, -3 and 1,000, but not the 27 of 27ABC or the 2 of Arm2
_NUMBER = re.compile(rf"(?<![\w.])(-?\d[\d,]*(?:\.\d+)?)(?:\s*({_UNIT})(?![\w·]))?(?![\w]|\.\d)")
_NAME = re.compile(r"\b(?=\w*\d)(?=\w*[^\W\d_])[\w-]+(?:\.(?:ipt|iam))?|\bv\d{4}\b|\w+(?:-\d+)+")
# 27ABC-300-001: its parts are no values. `names_in` checks it as a whole
_FILE_NUMBER = re.compile(r"\b(?=\w*\d)(?=\w*[^\W\d_])\w+(?:-\w+)+")
_SPELLED = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|hundred"
    r"|thousand|half|twice|double|triple)\b",
    re.I,
)
_SAME_UNIT = {"inch": "in", "inches": "in", "degree": "deg", "degrees": "deg", "°": "deg", "lbs": "lb"}
_SAME_UNIT |= {"pound": "lb", "pounds": "lb", "teeth": "T"}


def numbers_in(text: str) -> set[tuple[float, str]]:
    """Each number with its unit. (1, 2, 3) mm gives all three the unit."""
    text = _FILE_NUMBER.sub(" ", text)
    text = re.sub(
        rf"\(([^()]*)\)\s*({_UNIT})(?![\w·])",
        lambda found: re.sub(r"(\d)(?=,|$)", rf"\1 {found[2]}", found[1]),
        text,
    )
    found = set()
    for number, unit in _NUMBER.findall(text):
        try:
            found.add((float(number.replace(",", "")), _SAME_UNIT.get(unit, unit)))
        except ValueError:
            continue
    return found


def names_in(text: str) -> set[str]:
    """Things whose name holds a number, such as 27ABC-300, 60T and v0003."""
    return {name.casefold() for name in _NAME.findall(text)}


def problem_with(
    answer: str,
    cited: list[Fact],
    results: list[str],
    question: str,
    all_facts: list[Fact],
    unknown: list[str] = (),
) -> str | None:
    """Why this answer may not be shown, in words that help the model to do better. None if it is fine."""
    if not cited:
        return "You named no fact. Put the numbers of the facts you used in `facts`."
    sources = " \n".join([*(f"{fact.place} {fact.text}" for fact in cited), *results])
    if spelled := _SPELLED.search(answer):
        if not re.search(rf"\b{spelled[0]}\b", f"{sources} {question}", re.I):
            return f"Write numbers in digits, not as {spelled[0]!r}."
    known = numbers_in(sources) | (numbers_in(question) if results else set())
    for value, unit in sorted(numbers_in(answer)):
        if (value, unit) not in known:
            shown = f"{value:g} {unit}".strip()
            if value in {number for number, _ in numbers_in(question)}:
                return (
                    f"{shown!r} is only in the question. Do not repeat it."
                    " Give the value that the facts have."
                )
            holders = [n for n, f in enumerate(all_facts, 1) if (value, unit) in numbers_in(f.text)]
            if holders:
                return (
                    f"{shown!r} is in fact {holders[0]}, which you did not name. If it is right, name it too."
                )
            return (
                f"{shown!r} is not in the facts you named."
                " Never add up. Copy one value and its unit exactly, or reply not_in_cache."
            )
    if _COUNTED.search(question):
        counts = {float(number) for found in _COUNT.findall(sources) for number in found if number}
        if any(value not in counts for value, _ in numbers_in(answer)):
            return (
                "Do not count. Only a fact that states the quantity can answer this."
                " Otherwise reply not_in_cache."
            )
    elif kinds := [kind for kind in _KINDS if kind in question_words(question)]:
        right = numbers_in(" \n".join([*_cells_about(kinds, cited), *results])) | numbers_in(question)
        for value, unit in sorted(numbers_in(answer)):
            if (value, unit) not in right:
                shown = f"{value:g} {unit}".strip()
                return f"{shown!r} is not a {' or '.join(kinds)} in the facts you named."
    for name in names_in(answer) - names_in(sources) - names_in(question):
        return f"{name!r} is not in the facts you named."
    # Somebody who asks about the steering must not get the ratio of the drive. Words for a formula, such as
    # "circumference", are in no fact. The page warns about those beside a calculated answer
    in_cited = set().union(*(fact.words for fact in cited))
    for word in subjects(question):
        if not has_word(in_cited, word) and not (results and word in unknown):
            return (
                f"The question is about {word!r}, but the facts you named are not."
                " If no fact is, reply not_in_cache."
            )
    return None


def _cells_about(kinds: list[str], cited: list[Fact]) -> list[str]:
    """The cells whose heading says that they are about this, or the whole row when its name or table does."""
    cells = []
    for fact in cited:
        whole = tokens_of(f"{fact.place} {_first(fact)}")
        for cell in fact.text.split("; "):
            if any(has_word(whole | tokens_of(cell.split(": ", 1)[0]), kind) for kind in kinds):
                cells.append(cell)
    return cells


def _first(fact: Fact) -> str:
    """The name that a row is about."""
    return fact.text.split("; ", 1)[0].split(": ", 1)[-1]


def made_up_input(expression: str, facts: list[Fact], results: list[str], question: str) -> str | None:
    """A number in a calculation that nobody gave. 1 and 2 are free: half of something is a formula."""
    given = " \n".join([question, *(fact.text for fact in facts), *results])
    values = {value for value, _ in numbers_in(given)} | {1.0, 2.0}
    for value, unit in numbers_in(expression):
        if abs(value) not in {abs(known) for known in values}:
            return f"{value:g} {unit}".strip()
    return None


_ADDED_MASSES = re.compile(r"\b(?:kg|g|lbs?|oz)\b\s*\)*\s*\+")
_ASKS_FOR_A_SUM = re.compile(r"\b(?:and|plus|both|together|combined|sum|with)\b", re.I)


def adds_masses(expression: str, question: str) -> str | None:
    """The model sees only some rows, so what it adds up is not the mass of the whole. On a real robot it gave
    an assembly without most of its parts (2026-12-21). Two things that the question names are fine."""
    if not _ADDED_MASSES.search(expression) or _ASKS_FOR_A_SUM.search(question):
        return None
    return (
        "Never add up masses: there are more parts than you see. Give the mass that a fact states for the"
        " whole assembly, also when it was typed in by hand, or reply not_in_cache."
    )


_TWICE = re.compile(r"(?<![\w.])2(?:\.0*)?(?![\w.])")  # the 2 of 2 * pi and of ^2
_ASKED_TWICE = re.compile(r"(?<![\w.])2(?![\w.])|\b(?:two|twice|both|half|quarter)\b", re.I)
_HALVED = re.compile(r"/\s*\(?\s*[24](?:\.0*)?(?![\w.])|(?<![\d.])0?\.(?:5|25)\b")


def wrong_circle(expression: str, facts: list[Fact], question: str = "") -> str | None:
    """A diameter in a formula for a radius, or the other way round. Every number is then right and the
    result is twice or half of what it should be, so no other check sees it (found 2026-12-21)."""
    if not re.search(r"\bpi\b|π", expression) or _HALVED.search(expression):
        return None
    if _ASKED_TWICE.search(question):  # how far in 2 turns: 2 * pi * diameter is right
        return None
    for value, unit in sorted(numbers_in(expression)):
        called = {
            kind
            for kind in ("diameter", "radius")
            if any((value, unit) in numbers_in(cell) for cell in _cells_about([kind], facts))
        }
        if called == {"diameter"} and _TWICE.search(expression):
            formulas = "pi * diameter for the way around, or pi * diameter^2 / 4 for the area"
        elif called == {"radius"} and not _TWICE.search(expression):
            formulas = "2 * pi * radius for the way around, or pi * radius^2 for the area"
        else:
            continue
        return f"{value:g} {unit} is a {called.pop()}. Use {formulas}."
    return None
