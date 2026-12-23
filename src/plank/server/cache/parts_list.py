"""What one copy of an assembly is made of: every file once with how many there are, and the totals.

Counted here once, so that no AI has to count. An assembly from a library is something the team bought, so it
is one line, as in any bill of materials. The totals do look inside it.
"""

from collections import Counter

from plank.server.cache.robot import Place, Robot
from plank.server.cache.text import escape, not_extracted, table
from plank.shared.extraction import Document, DocumentKind, Occurrence
from plank.shared.schema import NotExtracted

PARTS_LIST = "Parts list"
TOTALS = "Totals"
ALL_PARTS = "all parts"
LIBRARY_ASSEMBLY = "library assembly"


def parts_list(robot: Robot, document: Document) -> list[str]:
    """Two sections for an assembly, nothing for a part. Copies of a file are equal inside, so any will do."""
    if document.kind is DocumentKind.PART:
        return []
    copies = robot.copies[document.key]
    if document is not robot.top and not copies:
        return []
    place = () if document is robot.top else copies[0].path
    direct = Counter(_line(o) for o in robot.inside[place])
    everywhere = Counter(_line(o) for o in _bought_whole(robot, place))
    rows = [
        [*_named(robot, line), str(direct[line]), str(everywhere[line])]
        for line in sorted(everywhere, key=lambda line: _named(robot, line))
    ]
    lines = [f"## {PARTS_LIST}", ""]
    if not rows:
        return [*lines, "None: nothing is placed in this assembly.", ""]
    return [
        *lines,
        "What one copy of this assembly is made of. In all levels also counts what is inside the project's"
        " own assemblies in it. An assembly from a library is one row, and what is inside it is not listed.",
        "",
        *table(["File", "Kind", "Category", "Directly inside", "In all levels"], rows),
        f"## {TOTALS}",
        "",
        "For one copy of this assembly. Here the parts inside library assemblies count too, but a motor that"
        " is an assembly counts once.",
        "",
        *table(["What", "Directly inside", "In all levels"], _totals(robot, place)),
    ]


def _bought_whole(robot: Robot, place: Place) -> list[Occurrence]:
    """Everything below a place, without what is inside library assemblies."""
    found = []
    for occurrence in robot.inside[place]:
        found.append(occurrence)
        if occurrence.document in robot.project_keys:
            found += _bought_whole(robot, occurrence.path)
    return found


def _line(occurrence: Occurrence) -> str:
    """What makes two copies the same row: the file, or the reason why there is none."""
    key = occurrence.document
    return f"?{key.not_extracted}" if isinstance(key, NotExtracted) else key


def _named(robot: Robot, line: str) -> list[str]:
    document = robot.documents.get(line)
    if document is None:
        return [not_extracted(NotExtracted(not_extracted=line[1:])), "not known", "-"]
    ours = robot.extraction.in_project(document)
    kind = str(document.kind) if ours or document.kind is DocumentKind.PART else LIBRARY_ASSEMBLY
    return [robot.label(document), kind, escape(robot.category(document) or "-")]


def _totals(robot: Robot, place: Place) -> list[list[str]]:
    direct, everywhere = Counter(), Counter()

    def count(place: Place, level: int, inside_one: bool) -> None:
        for occurrence in robot.inside[place]:
            document = robot.document_at(occurrence)
            if document is None:
                found = ["files that could not be read"]
            else:
                category = None if inside_one else robot.category(document)
                found = [ALL_PARTS] if document.kind is DocumentKind.PART else []
                found += [category] if category else []
            for what in found:
                everywhere[what] += 1
                direct[what] += level == 0
            count(occurrence.path, level + 1, inside_one or (document is not None and bool(category)))

    count(place, 0, False)
    names = [ALL_PARTS, *sorted(set(everywhere) - {ALL_PARTS})]
    return [[escape(name), str(direct[name]), str(everywhere[name])] for name in names]
