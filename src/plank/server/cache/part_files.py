"""The other Markdown files: one for each project part or assembly, and the full list of violations."""

from collections import defaultdict
from functools import lru_cache

from plank.server.cache.index import ONLY_DATA, finish, joint_cells, violation_table, violations_by_rule
from plank.server.cache.parts_list import parts_list
from plank.server.cache.robot import Robot, place_text, placed_library_parts
from plank.server.cache.text import (
    TEXT_LIMIT,
    amount,
    escape,
    kilograms,
    material,
    not_extracted,
    number,
    parameter_value,
    quoted,
    shown,
    table,
    vector,
)
from plank.shared.extraction import Document, DocumentKind, Inertia, Occurrence, Transform, Vector
from plank.shared.schema import NotExtracted

PLACEMENTS_SHOWN = 200
_HOW_PLACED = (
    "Position is where this file's origin is, as x, y, z in the top assembly. Rotation gives the rows of a"
    " matrix: point in top assembly = rotation x point in this file + position."
)
_UPRIGHT = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def render_part(robot: Robot, document: Document) -> str:
    extraction = robot.extraction
    return finish(
        [
            f"# {robot.label(document)}",
            "",
            f"One {document.kind} of {extraction.project}, CAD version {extraction.version}."
            f" Overview: [CAD.md](<../CAD.md>). {ONLY_DATA}",
            "",
            *_out_of_date(document),
            *_parameters(document),
            *_physical(robot, document),
            *parts_list(robot, document),
            *_placements(robot, document),
            *_joints(document),
            *_properties(document),
            *_source(document),
        ]
    )


def _out_of_date(document: Document) -> list[str]:
    if not document.needs_update:
        return []
    return ["**Saved without its last update: the values may be older than the design.**", ""]


def render_violations(robot: Robot) -> str:
    extraction = robot.extraction
    lines = [
        f"# Violations in {extraction.project}, CAD version {extraction.version}",
        "",
        f"Every broken naming and parameter rule. Overview: [CAD.md](<CAD.md>). {ONLY_DATA}",
        "",
    ]
    for rule, broken in violations_by_rule(extraction.violations):
        lines += [f"## {escape(rule)}: {len(broken)}", "", *violation_table(broken)]
    return finish(lines if extraction.violations else [*lines, "None."])


def render_library_places(robot: Robot) -> str:
    """Where the designers put bought parts, such as a camera, a wheel or a swerve module."""
    extraction = robot.extraction
    copies = defaultdict(list)
    for copy in placed_library_parts(extraction):
        copies[copy.document].append(copy)
    lines = [
        f"# Places of library parts in {extraction.project}, CAD version {extraction.version}",
        "",
        f"Overview: [CAD.md](<CAD.md>). {ONLY_DATA}",
        "",
        "Every copy of a library part that the designers of this project placed, but not what is inside a"
        f" bought assembly. {_HOW_PLACED}",
        "",
        "## Placements",
        "",
    ]
    rows, left = [], 0
    for document in robot.library_documents:  # sorted already
        placed = copies[document.key]
        rows += [[robot.label(document), *_placement(copy)] for copy in placed[:PLACEMENTS_SHOWN]]
        left += max(0, len(placed) - PLACEMENTS_SHOWN)
    lines += table(["File", "Copy", "Position", "Rotation"], rows) if rows else ["None.", ""]
    if left:
        lines.append(f"{left} more are not shown here. All are in extraction.json.")
    return finish(lines)


def _section(title: str, headings: list[str], rows: list[list[str]]) -> list[str]:
    return [f"## {title}", "", *(table(headings, rows) if rows else ["None.", ""])]


def _parameters(document: Document) -> list[str]:
    rows = [
        [escape(p.name), parameter_value(p, TEXT_LIMIT), escape(p.expression, TEXT_LIMIT), escape(p.unit)]
        for p in document.parameters
    ]
    return _section("Parameters", ["Name", "Value", "As the designer typed it", "Unit in Inventor"], rows)


def _physical(robot: Robot, document: Document) -> list[str]:
    mass = document.mass
    rows = [["Mass", shown(mass.mass_kg, kilograms), _mass_note(robot, document)]]
    if document.kind is DocumentKind.PART:
        note = "nobody chose a real one" if robot.has_placeholder_material(document) else "-"
        rows.append(["Material", material(document), note])
    rows.append(["Centre of mass", shown(mass.center_of_mass_mm, _position), "x, y, z in this file's axes"])
    about = "about the centre of mass, along this file's axes"
    matrix = "entries of the inertia matrix as they stand: xy is minus the integral of x·y dm"
    rows.append(["Inertia xx, yy, zz", shown(mass.inertia_kg_mm2, _inertia_main), about])
    rows.append(["Inertia xy, yz, xz", shown(mass.inertia_kg_mm2, _inertia_mixed), f"{about}; {matrix}"])
    return _section("Physical properties", ["What", "Value", "Notes"], rows)


def _mass_note(robot: Robot, document: Document) -> str:
    typed = document.mass.overridden
    if isinstance(typed, NotExtracted):
        return f"whether it was typed in by hand: {not_extracted(typed)}"
    if typed:
        note = "typed in by hand: neither calculated nor a measured weight"
        return f"{note}; counted as 0 in the total" if document.mass.mass_kg == 0 else note
    note = "calculated by Inventor, not a measured weight"
    return f"{note}; unreliable: no real material" if robot.has_unreliable_mass(document) else note


def _position(values: tuple[float, float, float]) -> str:
    return f"{vector(values)} mm"


def _inertia_main(inertia: Inertia) -> str:
    return f"{', '.join(amount(value) for value in (inertia.xx, inertia.yy, inertia.zz))} kg·mm²"


def _inertia_mixed(inertia: Inertia) -> str:
    return f"{', '.join(number(value) for value in (inertia.xy, inertia.yz, inertia.xz))} kg·mm²"


def _placements(robot: Robot, document: Document) -> list[str]:
    lines = ["## Placements", ""]
    if document is robot.top:
        return [*lines, "This is the top assembly. All positions are measured from its origin.", ""]
    copies = robot.copies[document.key]
    if not copies:
        return [*lines, "None: this file is loaded, but no copy of it is placed.", ""]
    lines += [
        f"Copies placed: {len(copies)}. {_HOW_PLACED}",
        "",
        *table(["Copy", "Position", "Rotation"], [_placement(copy) for copy in copies[:PLACEMENTS_SHOWN]]),
    ]
    left = len(copies) - PLACEMENTS_SHOWN
    return [*lines, f"{left} more are not shown here. All are in extraction.json.", ""] if left > 0 else lines


def _placement(copy: Occurrence) -> list[str]:
    place = place_text(copy.path)
    if isinstance(copy.transform, NotExtracted):
        return [place, not_extracted(copy.transform), not_extracted(copy.transform)]
    return [place, _position(copy.transform.translation_mm), _rotation(copy.transform)]


def _rotation(transform: Transform) -> str:
    return _rotation_text(transform.rotation)


@lru_cache(5_000)  # a few hundred different ones in a robot, each shown for every part that stands like it
def _rotation_text(rows: tuple[Vector, Vector, Vector]) -> str:
    if rows == _UPRIGHT:
        return "none: same axes as the top assembly"
    return " ".join(vector(row, 6) for row in rows)


def _joints(document: Document) -> list[str]:
    return _section("Joints", ["Joint", "Type", "Between", "And"], [joint_cells(j) for j in document.joints])


def _properties(document: Document) -> list[str]:
    if isinstance(document.properties, NotExtracted):
        return ["## Properties", "", f"{not_extracted(document.properties)}.", ""]
    rows = [[escape(name), quoted(value, TEXT_LIMIT)] for name, value in sorted(document.properties.items())]
    return _section("Properties", ["Name", "Value"], rows)


def _source(document: Document) -> list[str]:
    rows = [
        ["File", escape(document.path, TEXT_LIMIT)],
        ["Model state", escape(document.model_state) if document.model_state else "the only one"],
        ["SHA-256", document.sha256],
    ]
    return _section("Source", ["What", "Value"], rows)
