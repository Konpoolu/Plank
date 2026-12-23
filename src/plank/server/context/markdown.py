"""Reads Plank's own Markdown files back: their sections, and the rows of their tables.

This works because the renderer makes every text from the CAD safe. It never starts a line, so it cannot look
like a heading, and " | " inside a cell is written as " \\| ", so it cannot look like the end of a cell.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

from plank.server.cache.text import table

# The functions below give the same answer for the same text, so the answers for the last texts are kept.
# CacheFolder gives the same text object again while a file is unchanged, which makes the look-up quick
TEXTS_KEPT = 1000

_LINK = re.compile(r"\[((?:\\.|[^\]\\])*)\]\(<([^>]*)>\)")
_NOT_A_ROW = "| --- |"


@dataclass(frozen=True)
class Row:
    file: str  # such as "CAD.md"
    section: str  # its headings, such as "Motors > Named motors"
    headings: tuple[str, ...]
    cells: tuple[str, ...]  # links are replaced by their text

    @property
    def place(self) -> str:
        """How an answer cites this row, before the version."""
        return f"{self.file} > {self.section}"


@lru_cache(TEXTS_KEPT)
def rows_of(file: str, text: str) -> tuple[Row, ...]:
    """Every row of every table, in order."""
    rows, title, headings = [], ["", ""], None
    for line in text.splitlines():
        if line.startswith("## "):
            title = [line[3:], ""]
        elif line.startswith("### "):
            title[1] = line[4:]
        if not line.startswith("| "):
            headings = None
        elif headings is None:
            headings = _cells(line)
        elif not line.startswith(_NOT_A_ROW):
            rows.append(Row(file, " > ".join(t for t in title if t), headings, _cells(line)))
    return tuple(rows)


def notes_of(file: str, text: str) -> list[Row]:
    """Sections that say in words why they have no table, such as "Not given: no parameter ..."."""
    notes = []
    for title, part in sections_of(text)[1].items():
        lines = part.splitlines()[1:]
        said = " ".join(line for line in lines if line)
        if said.startswith(("Not given", "None")) and not any(line.startswith("| ") for line in lines):
            notes.append(Row(file, title, ("Note",), (without_links(said),)))
    return notes


def _cells(line: str) -> tuple[str, ...]:
    return tuple(without_links(cell) for cell in line.removeprefix("| ").removesuffix(" |").split(" | "))


def without_links(text: str) -> str:
    return _LINK.sub(r"\1", text) if "](<" in text else text


@lru_cache(TEXTS_KEPT)
def links_of(text: str) -> Mapping[str, str]:
    """The files that a Markdown text links to: path -> the text of the link."""
    return {path: label for label, path in _LINK.findall(text)}


def top_of(index: str) -> str:
    """The part file of the top assembly: the first one that the assembly tree in CAD.md links to."""
    return next(iter(links_of(sections_of(index)[1].get("Assembly tree", ""))), "")


@lru_cache(TEXTS_KEPT)
def sections_of(text: str) -> tuple[str, Mapping[str, str]]:
    """What stands before the first "## " heading, and then each section with its heading, by its title."""
    first, *rest = re.split(r"^(?=## )", text, flags=re.MULTILINE)
    return first, {part.split("\n", 1)[0].removeprefix("## "): part for part in rest}


def as_tables(rows: list[Row], version: str) -> list[str]:
    """Rows grouped by where they are from, so that each one can be cited."""
    groups: dict[tuple, list[Row]] = {}
    for row in rows:
        groups.setdefault((row.place, row.headings), []).append(row)
    lines = []
    for (place, headings), found in groups.items():
        lines += [f"From ({place}, {version}):", "", *table(list(headings), [list(r.cells) for r in found])]
    return lines
