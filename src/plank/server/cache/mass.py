"""The Mass section, with the one calculation in the cache: Inventor's total without the parts that were not
on the scale. Where that cannot be known, it says why instead of giving a number that may be wrong."""

from plank.server.cache.robot import Place, Robot
from plank.server.cache.text import escape, kilograms, not_extracted, shortened, shown, table
from plank.shared.convention import UnitRule, part_names, split_part_list
from plank.shared.extraction import Document, DocumentKind, Occurrence, Parameter
from plank.shared.schema import NotExtracted
from plank.shared.units import UnitKind


def mass_section(robot: Robot) -> list[str]:
    measured, excluded = _measured_parameters(robot)
    total = shown(robot.top.mass.mass_kg, kilograms)
    weighed = shown(_measured_value(measured), kilograms) if measured else "not given"
    return [
        "## Mass",
        "",
        *table(
            ["Source", "Mass", "Notes"],
            [
                ["Calculated by Inventor", total, _calculated_notes(robot)],
                ["Measured by the team", weighed, _measured_notes(measured, excluded)],
                _comparison_row(robot),
            ],
        ),
        *_typed_in(robot),
    ]


# --- Calculated by Inventor ---------------------------------------------------------------------------


def _calculated_notes(robot: Robot) -> str:
    typed = robot.top.mass.overridden
    notes = ["**Calculated by Inventor, not a measured weight.**"]
    if isinstance(typed, NotExtracted):
        notes.append(f"Whether this total was typed in by hand: {not_extracted(typed)}.")
    elif typed:
        notes = ["**Typed in by hand in the top assembly: neither calculated nor a measured weight.**"]

    stale = sum(document.needs_update for document in robot.extraction.documents)
    if robot.top.needs_update:
        notes.append("**The top assembly was saved without its last update, so this may be out of date.**")
    elif stale:
        notes.append(f"Files saved without their last update, so this may be out of date: {stale}.")

    parts = [d for d in robot.extraction.documents if d.kind is DocumentKind.PART]
    without = [d for d in parts if robot.has_unreliable_mass(d)]
    notes.append(
        f"{_copies(robot, without)} of {_copies(robot, parts)} placed parts have no real material, which"
        f" makes their mass unreliable ({len(without)} of {len(parts)} different files)."
    )
    unknown = [d for d in parts if not isinstance(d.material, str)]
    if unknown:
        notes.append(f"Part files whose material could not be read: {len(unknown)}.")
    missing = robot.extraction.missing_files
    notes.append(f"Missing files: {len(missing)}, placed {sum(m.placements for m in missing)} times.")
    notes.append(f"Placed copies that could not be read, missing files included: {len(robot.unreadable)}.")
    no_mass = sum(isinstance(d.mass.mass_kg, NotExtracted) for d in robot.extraction.documents)
    if no_mass:
        notes.append(f"Files whose mass could not be read: {no_mass}.")
    return " ".join(notes)


def _copies(robot: Robot, documents: list[Document]) -> int:
    return sum(robot.quantity(document) for document in documents)


def _typed_in(robot: Robot) -> list[str]:
    """Every mass that a person typed over the calculated one."""
    typed = [d for d in robot.extraction.documents if d.mass.overridden is True]
    unknown = [d for d in robot.extraction.documents if isinstance(d.mass.overridden, NotExtracted)]
    lines = ["### Masses typed in by hand", ""]
    if typed:
        rows = [[robot.link(d), str(robot.quantity(d)), _typed_mass(d)] for d in typed]
        lines += [
            "Such a mass replaces the calculated one, and in an assembly also that of everything inside it."
            " So the parts do not add up to the total.",
            "",
            *table(["File", "Copies placed", "Mass of one"], rows),
        ]
    else:
        lines += ["None found, but some could not be checked." if unknown else "None.", ""]
    if unknown:
        rows = [[robot.link(d), not_extracted(d.mass.overridden)] for d in unknown]
        lines += table(["File", "Typed in by hand?"], rows)
    return lines


def _typed_mass(document: Document) -> str:
    return "0 kg: counted as 0" if document.mass.mass_kg == 0 else shown(document.mass.mass_kg, kilograms)


# --- Measured by the team -----------------------------------------------------------------------------


def _measured_parameters(robot: Robot) -> tuple[Parameter | None, Parameter | None]:
    """The measured mass and what was not on the scale. The convention says what the two are called."""
    given = {parameter.name: parameter for parameter in robot.top.parameters}
    for name, rule in robot.convention.top_assembly_parameters.items():
        if rule.unit is UnitRule.MASS:
            return given.get(name), given.get(rule.needs or "")
    return None, None


def _measured_value(measured: Parameter) -> float | NotExtracted:
    if isinstance(measured.value, NotExtracted):
        return measured.value
    if measured.kind is not UnitKind.MASS or measured.value <= 0:
        typed = shortened(measured.expression)
        return NotExtracted(not_extracted=f"{measured.name} is not a mass above 0: {typed}")
    return measured.value


def _left_off(excluded: Parameter | None) -> list[str] | NotExtracted:
    """The names of the parts that were not on the scale."""
    if excluded is None:
        return NotExtracted(not_extracted="the CAD does not say what was left off the scale")
    if isinstance(excluded.value, NotExtracted):
        return excluded.value
    if not isinstance(excluded.value, str) or not excluded.value.strip(" ;"):
        return NotExtracted(not_extracted=f"{excluded.name} is not a list of parts")
    return split_part_list(excluded.value)


def _measured_notes(measured: Parameter | None, excluded: Parameter | None) -> str:
    if measured is None:
        return "Nobody has entered what the real machine weighs"
    names = _left_off(excluded)
    if isinstance(names, NotExtracted):
        return f"What was left off the scale: {not_extracted(names)}"
    if not names:
        return "On a scale, with everything on it"
    return f"On a scale, without: {'; '.join(escape(name) for name in names)}"


# --- The two compared ---------------------------------------------------------------------------------


def compared_mass(robot: Robot) -> float | NotExtracted | None:
    """The calculated mass without what was left off the scale. None without a measured mass. Redaction uses
    it too, because this number is in no part of the extraction."""
    measured, excluded = _measured_parameters(robot)
    if measured is None:
        return None
    names = _left_off(excluded)
    return names if isinstance(names, NotExtracted) else mass_without(robot, names)


def _comparison_row(robot: Robot) -> list[str]:
    name = "Calculated, without the same parts"
    result = compared_mass(robot)
    if result is None:
        return [name, "not worked out", "Only useful beside a measured mass"]
    return [name, shown(result, kilograms), "Compare this with the measured mass"]


class _Uncertain(Exception):
    """Why a mass cannot be known."""


def mass_without(robot: Robot, names: list[str]) -> float | NotExtracted:
    """Inventor's total minus the named parts. NotExtracted unless it is certain what each of them added."""
    try:
        total = _mass_of(robot.top)
        if names and robot.top.mass.overridden is not False:
            raise _Uncertain("the total was typed in by hand, or Plank could not read whether it was")
        result = total - sum(_mass_in_total(robot, copy) for copy in _copies_of(robot, names))
        if result < -0.0005:
            raise _Uncertain("the parts left off the scale weigh more than the whole CAD")
    except _Uncertain as uncertain:
        return NotExtracted(not_extracted=str(uncertain))
    return max(result, 0.0)


def _copies_of(robot: Robot, names: list[str]) -> list[Occurrence]:
    """Every placed copy of the named parts, except those inside another named one, which includes them."""
    found: dict[Place, Occurrence] = {}
    for name in names:
        found |= _outermost(_copies_named(robot, name))
    return list(_outermost(found).values())


def _copies_named(robot: Robot, name: str) -> dict[Place, Occurrence]:
    wanted = name.casefold()
    for occurrence, _ in robot.unreadable:
        files = robot.missing_names(occurrence)
        if any(wanted in part_names(file, robot.convention) for file in files):
            raise _Uncertain(f"the file of a copy of '{name}' is missing")
        if not files:  # its name in the assembly proves nothing, because anyone can rename a copy
            raise _Uncertain(f"'{occurrence.path[-1]}' could not be read, so it may be a copy of '{name}'")
    copies = {
        occurrence.path: occurrence
        for document in robot.extraction.documents
        if wanted in part_names(document.path, robot.convention)
        for occurrence in robot.copies[document.key]
    }
    if not copies:
        raise _Uncertain(f"'{name}' is not a part that is placed in the CAD")
    files = {robot.document_at(occurrence).path for occurrence in _outermost(copies).values()}
    if len(files) > 1:
        raise _Uncertain(f"'{name}' fits {len(files)} different files, so it is unclear which one is meant")
    return copies


def _outermost(copies: dict[Place, Occurrence]) -> dict[Place, Occurrence]:
    return {
        path: copy
        for path, copy in copies.items()
        if not any(path[:length] in copies for length in range(1, len(path)))
    }


def _mass_in_total(robot: Robot, occurrence: Occurrence) -> float:
    """What one placed copy adds to the total. Follows the assemblies it is in, from the top down."""
    mass = _mass_of(robot.document_at(occurrence))
    part, parents = occurrence.path[-1], {(): robot.top}
    for depth in range(1, len(occurrence.path)):
        place = occurrence.path[:depth]
        parent = _assembly_at(robot, place)
        if parent is None or isinstance(parent.mass.overridden, NotExtracted):
            raise _Uncertain(f"'{place[-1]}', which '{part}' is in, could not be read")
        if parent.mass.overridden:
            if parent.mass.mass_kg == 0:
                return 0.0  # the whole assembly counts as 0, so this part is not in the total
            raise _Uncertain(f"'{part}' is inside '{parent.file_name}', whose mass was typed in by hand")
        parents[place] = parent
    if mass > 0:
        for place, parent in parents.items():
            _check_adds_up(robot, parent, place, mass)
    return mass


def _assembly_at(robot: Robot, place: Place) -> Document | None:
    here = [occurrence for occurrence in robot.inside[place[:-1]] if occurrence.path == place]
    return robot.document_at(here[0]) if here else None


def _mass_of(document: Document) -> float:
    if isinstance(document.mass.mass_kg, NotExtracted):
        raise _Uncertain(f"the mass of '{document.file_name}': {document.mass.mass_kg.not_extracted}")
    return document.mass.mass_kg


def _check_adds_up(robot: Robot, assembly: Document, place: Place, mass: float) -> None:
    """Inventor leaves some parts out of an assembly's mass, such as those marked "Reference".

    Nothing in the reading says so, but then the parts inside weigh more than their assembly, by at least
    the mass of such a part. Only a missing file is known to add nothing. Any other unknown mass could hide
    the difference: a virtual component of 4 kg hides most of a "Reference" part of 6 kg.
    """
    masses = []
    for occurrence in robot.inside[place]:
        document = robot.document_at(occurrence)
        if document:
            masses.append(_mass_of(document))
        elif not robot.missing_names(occurrence):
            raise _Uncertain(f"the mass of '{occurrence.path[-1]}' in '{assembly.file_name}' is unknown")
    if abs(sum(masses) - _mass_of(assembly)) > mass / 2:
        raise _Uncertain(f"the parts directly inside '{assembly.file_name}' do not add up to its mass")
