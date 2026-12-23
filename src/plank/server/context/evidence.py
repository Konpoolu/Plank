"""Chooses the few facts that a question is about, so that a small model has little to read. No AI."""

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

from plank.server.cache.index import LIBRARY_PLACES
from plank.server.context.markdown import Row
from plank.server.context.search import NOT_SEARCHED, has_word, surroundings, tokens_of, words_of

ROWS = 8
OF_ONE_TABLE = 4  # or fifteen motors of one kind would hide the row that says how many there are
LONGEST = 6_000  # characters of all rows together. The model reads about 100 tokens a second on a laptop
# What people say -> what the cache calls it
_MEANS = {
    "can id": "port",
    "canid": "port",
    "plugged": "port",
    "channel": "port",
    "weigh": "mass",
    "weight": "mass",
    "heavy": "mass",
    "heavier": "mass",
    "how long": "length",
    "how wide": "width",
    "how thick": "thickness",
    "how tall": "height",
    "reduction": "ratio",
    "gearing": "ratio",
    "geared": "ratio",
    "travel": "limit",
    "range": "limit",
    "allowed": "limit",
    "highest": "limit",
    "lowest": "limit",
    "made of": "material",
    "located": "mount",
    "where": "mount",
    "mounted": "mount",
    "problem": "violation",
    "wrong": "violation",
    "joint": "joints",
    "bom": "part",
    "bill of material": "part",
}
WHERE = "mount"
# Words of a question that are never the name of something in a machine
_ASKING = set(
    "go reach get take turned moved per output input about all also changed change different push pushed"
    " newest latest last version before after maximum minimum total two am any be been between both can"
    " could did do each find give got had if into its just know list long me mean more most my need now"
    " number our please put say set shall should show so some tell than that their them then there these"
    " they this turn type unit us use used value want was we were when who why will with would you your"
    " robot machine cad big large small same id name named one other design part run rpm kg lb mm deg"
    " degrees inches move moves angle speed fast far high low size right left many kind call called"
    " write code constant java".split()
)
_CHANGED = re.compile(
    r"\b(change\w*|differ\w*|new(er|est)? (push|version)|last push|latest push|was it before)\b", re.I
)


_HEADING_UNIT = re.compile(r" \((kg|mm|deg)\)$")
_FIRST_NUMBER = re.compile(r"^((?:under )?\d+(?:\.\d+)?)")
_ING = re.compile(r"(?<=\w{4})ing$")


@dataclass(frozen=True)
class Fact:
    """One row of the cache, or one line of a comparison."""

    place: str  # how an answer cites it, before the version
    text: str  # "Name: ARM; Port: 5"
    around: str = ""  # its file and other names for it, only for searching

    @cached_property
    def words(self) -> frozenset[str]:
        return tokens_of(f"{self.place} {self.text} {self.around}")


def asks_for_changes(question: str) -> bool:
    return bool(_CHANGED.search(question))


def as_fact(row: Row) -> Fact:
    cells = [_cell(heading, cell) for heading, cell in zip(row.headings, row.cells) if cell != "-"]
    if row.headings == (
        "File",
        "Problem",
    ):  # "File: X; Problem: missing parameter" reads as if X were missing
        cells = [f"Problem: {row.cells[1]}", f"This problem is in: {row.cells[0]}"]
    return Fact(row.place, "; ".join(cells), surroundings(row))


def _cell(heading: str, cell: str) -> str:
    """The unit goes from the heading to its number, where the checks look for it: "Mass (kg)", "0.2" """
    if unit := _HEADING_UNIT.search(heading):
        heading = heading[: unit.start()]
        cell = _FIRST_NUMBER.sub(rf"\1 {unit[1]}", cell, count=1)
    return f"{heading}: {cell}"


def question_words(question: str) -> list[str]:
    """What the question is about, in the words of the cache."""
    text = question.casefold()
    for said, meant in _MEANS.items():
        text = re.sub(rf"\b{said}s?\b", f" {meant} ", text)
    # Words of the cache are found by how they begin, so "steer" finds STEER and "miss" finds "missing"
    return list(dict.fromkeys(_ING.sub("", word) for word in words_of(text)))


def subjects(question: str) -> list[str]:
    """The words that an answer has to be about."""
    words = question_words(question)
    return [word for word in words if word not in _ASKING and not word.isdigit() and len(word) > 1]


def choose(rows: Sequence[Row], question: str) -> tuple[list[Fact], list[str]]:
    """The rows that fit best, and the words of the question that are nowhere in the cache.

    A rare word counts more than a common one: in "ratio of the arm", `arm` says more than `ratio`.
    """
    words = question_words(question)
    facts = [(row, as_fact(row)) for row in rows if row.section not in NOT_SEARCHED]
    matches = [{word for word in words if has_word(fact.words, word)} for _, fact in facts]
    often = Counter(word for matched in matches for word in matched)
    worth = {word: math.log(1 + len(facts) / often[word]) for word in often}
    scored = []
    for (row, fact), matched in zip(facts, matches):
        if matched:
            in_cells = tokens_of(" ".join(row.cells))
            score = sum(worth[w] * (1.5 if has_word(in_cells, w) else 1) for w in matched)
            scored.append((-score, not row.file.startswith("CAD"), fact))
    scored.sort(key=lambda item: item[:2])
    unknown = [word for word in subjects(question) if word not in often]
    found = fitting([fact for *_, fact in scored])
    if WHERE in words and (places := _places(rows, question)):
        return found[: ROWS - len(places)] + places, [word for word in unknown if word != WHERE]
    return found, unknown


def _places(rows: Sequence[Row], question: str) -> list[Fact]:
    """Where the copies of a part are, when the question gives its whole name. The search leaves these rows
    out, as a robot has thousands. "Arm motor" must not find the place of an Arm Motor Cover."""
    asked = [word for word in question_words(question) if word != WHERE]
    placed = [row for row in rows if row.section == "Placements"]
    names = {file: _words_of_a_name(file) for file in {_file_of(row) for row in placed}}
    named = {
        file: len(name)
        for file, name in names.items()
        if name and all(any(has_word({word}, one) for one in asked) for word in name)
    }
    longest = max(named.values(), default=0)  # "the shooter plate" is not the shooter
    chosen = [row for row in placed if named.get(_file_of(row)) == longest][:OF_ONE_TABLE]
    # Without the rotation: nine numbers that say little to a person
    texts = [f"Copy: {row.cells[-3]}; Position in the top assembly: {row.cells[-2]}" for row in chosen]
    return [Fact(row.place, text, f"{_file_of(row)} {WHERE}") for row, text in zip(chosen, texts)]


def _file_of(row: Row) -> str:
    """The table of library parts names the file in each row. A part file has only its own copies."""
    return row.cells[0] if row.file == LIBRARY_PLACES else row.file


def _words_of_a_name(file: str) -> list[str]:
    """27ABC-300-001 Arm Plate (Short) is an arm plate: words with a digit are the file's number, and a model
    state stands in brackets."""
    name = re.sub(r" \(.*\)$", "", re.sub(r"\.(md|ipt|iam)$", "", file.removeprefix("parts/")))
    return [word for word in words_of(name) if not re.search(r"\d", word)]


def fitting(facts: list[Fact]) -> list[Fact]:
    chosen, length, of_table = [], 0, Counter()
    for fact in dict.fromkeys(facts):
        size = len(fact.place) + len(fact.text)
        if len(chosen) < ROWS and length + size <= LONGEST and of_table[fact.place] < OF_ONE_TABLE:
            chosen.append(fact)
            length += size
            of_table[fact.place] += 1
    return chosen
