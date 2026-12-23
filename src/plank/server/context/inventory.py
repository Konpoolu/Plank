"""Answers "what is in the drivetrain?" and "how many motors are in the arm?" without the model.

A small model sees only a few rows and may not count. The renderer has already counted, so ordinary code only
has to find the right parts list. It answers only when it understands every word of the question. Otherwise
the model gets the question as before.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from plank.server.cache.parts_list import ALL_PARTS, LIBRARY_ASSEMBLY, PARTS_LIST, TOTALS
from plank.server.context.evidence import Fact, as_fact
from plank.server.context.markdown import Row
from plank.server.context.search import has_word, tokens_of, words_of

NAMED = 5  # files in a sentence. The table below it has all

_LIST = re.compile(
    r"\b(?:bom|bill of materials?|parts? list|list of (?:all )?(?:the )?parts)\b"
    r"|\b(?:what|which) (?:parts?|components?) (?:are|is|does|do|make up)\b"
    r"|\blist (?:all )?(?:the |its )?(?:parts|components)\b"
    r"|\bwhat(?:'s| is| are) (?:in|inside)\b",
    re.I,
)
_INSIDE = re.compile(
    r"\b(?:how many|number of|count of) (?P<what>.+?) (?:(?:are|is|there|placed|used) )*"
    r"(?:in|inside|on|of) (?P<where>.+)",
    re.I,
)
_HAS = re.compile(
    r"\bhow many (?P<what>.+?) (?:does|do) (?P<where>.+?) (?:have|has|use|contain|need)\b(?P<rest>.*)", re.I
)
_ALL = re.compile(r"\b(?:how many|number of) (?P<what>.+?)(?: (?:are|is) (?:there|placed|used))?$", re.I)
# Words that change nothing about what is asked. Anything else must be in a name, or the model answers
_POLITE = set(
    "please show me give tell list all every there i can you need want see full complete whole entire total"
    " altogether together inside placed used contain have use make up s assembly subassembly".split()
)
_WHOLE = set("robot machine cad design model project".split())
_PARTS = ("part", "component")


@dataclass(frozen=True)
class Found:
    """What code can say without a model."""

    found: bool
    text: str
    facts: list[Fact]
    headings: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()


def answer(rows: Sequence[Row], top: str, question: str) -> Found | None:
    """None when the question is about something else, or holds a word that code does not understand."""
    pages: dict[str, list[Row]] = {}
    for row in rows:
        if row.section in (PARTS_LIST, TOTALS):
            pages.setdefault(row.file, []).append(row)
    question = question.strip().rstrip("?!. ")
    if _LIST.search(question):
        if not pages:
            return Found(False, "This version was read before Plank made parts lists. Ask an admin to have it"
                         " read again.", [])  # fmt: skip
        page = _page(pages, top, _LIST.sub(" ", question))
        return page if isinstance(page, Found) or page is None else _list(page, pages[page])
    if not (asked := _INSIDE.search(question) or _HAS.search(question) or _ALL.search(question)) or not pages:
        return None
    parts = asked.groupdict()
    page = _page(pages, top, f"{parts.get('where') or ''} {parts.get('rest') or ''}")
    words = [word for word in words_of(parts["what"]) if word not in _POLITE]
    known = {row.cells[0] for page_rows in pages.values() for row in page_rows if row.section == TOTALS}
    if isinstance(page, Found):  # several fit. Ask which one only when the question is one about parts
        return page if any(_count(p, pages[p], words, known, p == top) for p in pages) else None
    if page is None:
        return None
    return _count(page, pages[page], words, known, page == top)


def _page(pages: dict[str, list[Row]], top: str, about: str) -> str | Found | None:
    """The assembly that these words name. Nothing named means the whole machine."""
    words = [word for word in words_of(about) if word not in _POLITE]
    fits = [page for page in pages if all(has_word(tokens_of(_name(page)), word) for word in words)]
    if not set(words) - _WHOLE:
        return top if top in pages else None
    if len(fits) > 1:  # "arm" means "300 Arm" and not "310 Arm Gearbox"
        exact = [p for p in fits if {w for w in words_of(_name(p)) if not _is_number(w)} == set(words)]
        fits = exact if len(exact) == 1 else fits
    if len(fits) > 1:
        names = ", ".join(_name(page) for page in fits[:NAMED])
        more = f" and {len(fits) - NAMED} more" if len(fits) > NAMED else ""
        return Found(False, f"Several assemblies fit: {names}{more}. Ask again with one whole name.", [])
    return fits[0] if fits else None


def _is_number(word: str) -> bool:
    return word[0].isdigit()  # 300, and 27abc of 27ABC-300


def _name(page: str) -> str:
    return page.removeprefix("parts/").removesuffix(".md")


def _list(page: str, rows: list[Row]) -> Found:
    totals = [row for row in rows if row.section == TOTALS]
    lines = [row for row in rows if row.section == PARTS_LIST]
    every = next((row for row in totals if row.cells[0] == ALL_PARTS), None)
    text = f"{_name(page)} is made of {_files(len(lines))}, listed below."
    if every:
        text += f" It has {every.cells[2]} parts in all levels, {every.cells[1]} of them directly inside it."
    if any(row.cells[1] == LIBRARY_ASSEMBLY for row in lines):
        text += " A library assembly is one row: what is inside it is not listed."
    return Found(True, text, [as_fact(row) for row in totals], lines[0].headings, _cells(lines))


def _count(page: str, rows: list[Row], words: list[str], known: set[str], whole: bool) -> Found | None:
    if len(words) == 1 and (words[0] in known or words[0] in _PARTS):
        return _total(page, rows, ALL_PARTS if words[0] in _PARTS else words[0])
    if whole or not words:
        return None  # CAD.md has the quantity of every file, also of those inside library assemblies
    lines = [row for row in rows if row.section == PARTS_LIST]
    fits = [r for r in lines if all(has_word(tokens_of(f"{r.cells[0]} {r.cells[2]}"), w) for w in words)]
    if not fits:
        return None
    each = ", ".join(f"{row.cells[4]} x {row.cells[0]}" for row in fits[:NAMED])
    if len(fits) > NAMED:
        each += f" and {_files(len(fits) - NAMED)} more"
    text = (
        f"In {_name(page)}, these names fit: {each}. Plank only compares names, so check that they are what"
    )
    text += " you mean."
    if any(row.cells[1] == LIBRARY_ASSEMBLY for row in lines):
        text += " What is inside library assemblies is not counted."
    return Found(True, text, [as_fact(row) for row in fits[:NAMED]], fits[0].headings, _cells(fits))


def _total(page: str, rows: list[Row], what: str) -> Found:
    """How many parts, motors or sensors. The totals leave out what an assembly has none of."""
    totals = [row for row in rows if row.section == TOTALS]
    row = next((row for row in totals if row.cells[0] == what), None)
    direct, everywhere = (row.cells[1], row.cells[2]) if row else ("0", "0")
    thing = "part" if what == ALL_PARTS else what
    text = f"{_name(page)} has {everywhere} {thing}{'' if everywhere == '1' else 's'}"
    if direct != everywhere:
        text += " in all levels" + (f", {direct} of them directly inside it" if direct != "0" else "")
    text += "."
    return Found(True, text, [as_fact(r) for r in ([row] if row else totals)])


def _files(count: int) -> str:
    return "1 file" if count == 1 else f"{count} different files"


def _cells(rows: list[Row]) -> tuple[tuple[str, ...], ...]:
    return tuple(row.cells for row in rows)
