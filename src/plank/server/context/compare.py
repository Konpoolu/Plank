"""`diff_versions`: what differs between the tables of two versions of a design."""

from collections import Counter, defaultdict
from collections.abc import Sequence

from plank.server.cache.parts_list import PARTS_LIST, TOTALS
from plank.server.cache.text import escape
from plank.server.context.markdown import Row
from plank.shared.extraction import CadReading, NotExtracted, Transform

Tables = dict[str, list[Row]]  # "CAD.md > Motors > Named motors" -> its rows
_HASH = "SHA-256"
_NOWHERE = "not in the table"
MOVED_SHOWN = 30
SAME_PLACE_MM, SAME_ROTATION = 0.01, 0.0001


def compare(old: Sequence[Row], new: Sequence[Row]) -> tuple[list[str], list[str]]:
    """The differences in words, and the files that were saved again although no value in them changed."""
    if _lists_parts(old) != _lists_parts(
        new
    ):  # one was read before Plank made parts lists: that is no change
        old, new = _without_lists(old), _without_lists(new)
    before, after = _by_place(old), _by_place(new)
    lines, changed_files, saved = [], set(), []
    for place in dict.fromkeys([*before, *after]):
        was, now = before.get(place, []), after.get(place, [])
        found = _differences(was, now)
        if found == [_HASH]:
            saved.append((was or now)[0].file)
        elif found:
            changed_files.add((was or now)[0].file)
            lines += [f"{place}:", *(f"- {line}" for line in found), ""]
    return lines, [file for file in saved if file not in changed_files]


def _lists_parts(rows: Sequence[Row]) -> bool:
    return any(row.section == TOTALS for row in rows)


def _without_lists(rows: Sequence[Row]) -> list[Row]:
    return [row for row in rows if row.section not in (PARTS_LIST, TOTALS)]


def _by_place(rows: Sequence[Row]) -> Tables:
    tables = defaultdict(list)
    for row in rows:
        tables[row.place].append(row)
    return tables


def _differences(was: list[Row], now: list[Row]) -> list[str]:
    """Rows are matched by their first cell. Where that is not unique, only whole rows can come or go."""
    names = Counter(row.cells[0] for row in was), Counter(row.cells[0] for row in now)
    if any(count > 1 for counter in names for count in counter.values()):
        return _whole_rows(was, now)
    old, new = {row.cells[0]: row for row in was}, {row.cells[0]: row for row in now}
    lines = []
    for name in dict.fromkeys([*old, *new]):
        if name not in new:
            lines.append(f"removed: {_text(old[name])}")
        elif name not in old:
            lines.append(f"added: {_text(new[name])}")
        else:
            lines += _cells(name, old[name], new[name])
    return lines


def _cells(name: str, old: Row, new: Row) -> list[str]:
    if name == _HASH and old.section == "Source":
        return [] if old.cells == new.cells else [_HASH]
    was, now = dict(zip(old.headings, old.cells)), dict(zip(new.headings, new.cells))
    return [
        f"{name}, {heading}: was {was.get(heading, _NOWHERE)}, now {now.get(heading, _NOWHERE)}"
        for heading in dict.fromkeys([*was, *now])
        if was.get(heading) != now.get(heading)
    ]


def _whole_rows(was: list[Row], now: list[Row]) -> list[str]:
    old, new = Counter(map(_text, was)), Counter(map(_text, now))
    return [
        *(f"removed: {t}" for t in (old - new).elements()),
        *(f"added: {t}" for t in (new - old).elements()),
    ]


def _text(row: Row) -> str:
    return "; ".join(f"{heading}: {cell}" for heading, cell in zip(row.headings, row.cells))


# --- Library parts ------------------------------------------------------------------------------------


def moved_library_parts(old: CadReading, new: CadReading) -> list[str]:
    """Parts from a library, such as a camera, that stand elsewhere in the assembly that holds them.

    `compare` does not look at their places: an arm that moved as a whole would give a line for each screw.
    """
    before, after = _library_places(old), _library_places(new)
    lines = []
    for (holder, document), places in sorted(after.items()):
        known = before.get((holder, document))
        if known is None:
            continue  # new here, which the tables do say
        elsewhere = sum(not any(_same_place(place, one) for one in known) for place in places)
        if elsewhere:
            inside = " > ".join(holder) or "the top assembly"
            name = document.rsplit("/", 1)[-1]
            lines.append(f"- {escape(name)} in {escape(inside)}: {elsewhere} of {len(places)}")
    if not lines:
        return []
    more = [f"- and {len(lines) - MOVED_SHOWN} more"] if len(lines) > MOVED_SHOWN else []
    title = "Library parts at a new place (get_part with the name gives the place):"
    return [title, *lines[:MOVED_SHOWN], *more, ""]


def _library_places(reading: CadReading) -> dict[tuple[tuple[str, ...], str], list[Transform]]:
    """(the assembly that holds it, its document) -> where the copies are, seen from that assembly."""
    own = {document.key for document in reading.documents if reading.in_project(document)}
    placed = {occurrence.path: occurrence for occurrence in reading.occurrences}
    found = defaultdict(list)
    for occurrence in reading.occurrences:
        holder = placed.get(occurrence.path[:-1])
        if isinstance(occurrence.document, NotExtracted) or occurrence.document in own:
            continue
        if holder is not None and holder.document not in own:
            continue  # inside a bought assembly
        place, base = occurrence.transform, holder.transform if holder else None
        if isinstance(place, NotExtracted) or isinstance(base, NotExtracted):
            continue
        found[occurrence.path[:-1], occurrence.document].append(_seen_from(base, place) if base else place)
    return found


def _seen_from(base: Transform, place: Transform) -> Transform:
    """So that the parts of an arm that was turned as a whole do not count as moved."""
    turn = list(zip(*base.rotation))  # the inverse of a rotation is its transpose
    away = [p - b for p, b in zip(place.translation_mm, base.translation_mm)]
    columns = list(zip(*place.rotation))
    return Transform(
        rotation=tuple(tuple(_dot(row, column) for column in columns) for row in turn),
        translation_mm=tuple(_dot(row, away) for row in turn),
    )


def _dot(one, other) -> float:
    return sum(a * b for a, b in zip(one, other))


def _same_place(one: Transform, other: Transform) -> bool:
    return all(abs(a - b) <= SAME_PLACE_MM for a, b in zip(one.translation_mm, other.translation_mm)) and all(
        abs(a - b) <= SAME_ROTATION
        for row, line in zip(one.rotation, other.rotation)
        for a, b in zip(row, line)
    )
