"""Loads `config/convention.yaml` and checks a CAD reading against it.

Both the client (before a push) and the host (during extraction) use this. Every name, folder and number
comes from the configuration: see docs/naming-convention.md.
"""

import re
from collections import Counter, defaultdict
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import model_validator

from plank.shared.extraction import CadReading, Document, NotExtracted, Parameter, Violation
from plank.shared.paths import same_file_key, stem_of
from plank.shared.schema import Schema
from plank.shared.units import UnitKind

# --- The configuration file ---------------------------------------------------------------------------


class FileRules(Schema):
    pattern: re.Pattern[str]  # may name these groups: project, assembly, part, description
    top_assembly: str
    part_number_required: list[str]  # file extensions
    unique_numbers: bool
    ignore_folders: list[str]
    ignore_files: list[str] = []  # patterns such as *.lck; these never reach the server
    no_check_out_folders: list[str] = []  # pushed, but a program changes them by itself, not a person

    def needs_check_out(self, path: str) -> bool:
        """May only someone who checked this file out change it? Used by the client and the server."""
        free = {same_file_key(name) for name in self.no_check_out_folders}
        return free.isdisjoint(same_file_key(path).split("/")[:-1])


class LibraryRules(Schema):
    folders: list[str]
    categories: dict[str, list[str]]  # "motor" counts towards the parameter group MOTOR
    category_exclude: re.Pattern[str] | None = None


class UnitRule(StrEnum):
    NONE = "none"
    LENGTH = "length"
    ANGLE = "angle"
    LENGTH_OR_ANGLE = "length_or_angle"
    MASS = "mass"
    TEXT = "text"

    def allows(self, kind: UnitKind) -> bool:
        if self is UnitRule.LENGTH_OR_ANGLE:
            return kind in (UnitKind.LENGTH, UnitKind.ANGLE)
        return self.value == kind.value


class ParameterRule(Schema):
    unit: UnitRule
    type: Literal["port", "part_list"] | None = None
    unique: bool = False  # no two names in the group may have the same value
    min_exclusive: float | None = None
    optional: bool = False
    needs: str | None = None  # another parameter that must be there too


class GearRules(Schema):
    center_distance_tolerance_in: float
    right_angle_axis_gap_in: float


class Convention(Schema):
    version: Literal[2]
    files: FileRules
    libraries: LibraryRules
    placeholder_materials: list[str]
    groups: dict[str, dict[str, ParameterRule]]
    top_assembly_parameters: dict[str, ParameterRule] = {}
    name_facts: dict[str, re.Pattern[str]] = {}
    gears: GearRules
    expected: dict[str, list[str]] = {}

    @model_validator(mode="after")
    def _check(self):
        for category in self.libraries.categories:
            if category.upper() not in self.groups:
                raise ValueError(f"category '{category}' has no parameter group '{category.upper()}'")
        for group in self.expected:
            if group not in self.groups:
                raise ValueError(f"'expected' names an unknown parameter group '{group}'")
        for name, rule in self.top_assembly_parameters.items():
            if rule.needs and rule.needs not in self.top_assembly_parameters:
                raise ValueError(f"'{name}' needs the unknown parameter '{rule.needs}'")
        for fact, pattern in self.name_facts.items():
            if "value" not in pattern.groupindex:
                raise ValueError(f"the pattern for '{fact}' has no group named 'value'")
        return self

    def facts_in_name(self, file_name: str) -> dict[str, list[float]]:
        """Every number a file name states. A double gear has two tooth counts, so these are lists."""
        found = {
            fact: [float(match["value"]) for match in pattern.finditer(file_name)]
            for fact, pattern in self.name_facts.items()
        }
        return {fact: values for fact, values in found.items() if values}


def load_convention(path: Path) -> Convention:
    """Read the configuration. Raises an error that names the bad setting if there is one."""
    import yaml  # only here, because the file manager never needs it and starts quicker without

    return Convention.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


# --- The checks ---------------------------------------------------------------------------------------


def check_convention(reading: CadReading, convention: Convention) -> list[Violation]:
    """Return every broken rule, in a fixed order. Only looks at files the top assembly uses."""
    top = next(d for d in reading.documents if d.key == reading.top_assembly)
    project = [d for d in reading.documents if reading.in_project(d)]
    violations = [
        *_check_file_names(top.path, [d.path for d in project], convention),
        *_check_repeated_names([d.path for d in reading.documents]),
        *_check_missing_files(reading),
        *_check_materials(reading.documents, convention),
        *_check_groups(reading, project, convention),
        *_check_top_parameters(top, reading.documents, convention),
    ]
    return _in_order(violations)


def check_names(top: str, project: list[str], others: list[str], convention: Convention) -> list[Violation]:
    """The rules about file names only, because the client reads nothing else. Paths start in the workspace.

    `project` are the design's own files and `others` those from libraries; all of them used by `top`.
    """
    return _in_order(
        [*_check_file_names(top, project, convention), *_check_repeated_names([*project, *others])]
    )


def _in_order(violations: list[Violation]) -> list[Violation]:
    # A file in two model states is checked twice; the set removes the repeats
    unique = {(v.rule, v.file or "", v.message): v for v in violations}
    return [unique[key] for key in sorted(unique)]


# The functions without an underscore are also used to render CAD.md and to match gears with parameters


def name_groups(path: str, convention: Convention) -> dict[str, str | None] | None:
    """What a file name says: project, assembly, part and description. None if it breaks the scheme."""
    match = convention.files.pattern.match(stem_of(path))
    return match.groupdict() if match else None


def _check_file_names(top: str, project: list[str], convention: Convention):
    rules = convention.files
    top_groups = name_groups(top, convention) or {}
    # Another company's scheme may have no assembly numbers; then there is nothing to check
    number = top_groups.get("assembly")
    if number and (number != rules.top_assembly or top_groups.get("part")):
        message = f"the top assembly should have the number {rules.top_assembly} and no part number"
        yield Violation(rule="file-name", file=top, message=message)

    numbers = defaultdict(set)
    for path in project:
        groups = name_groups(path, convention)
        if groups is None:
            message = f"'{PurePosixPath(path).name}' does not follow the naming scheme"
            yield Violation(rule="file-name", file=path, message=message)
            continue
        code, expected_code = groups.get("project"), top_groups.get("project")
        if expected_code and code != expected_code:
            message = f"project code is '{code}', but the top assembly has '{expected_code}'"
            yield Violation(rule="project-code", file=path, message=message)
        extension = PurePosixPath(path).suffix.lstrip(".").lower()
        if extension in rules.part_number_required and not groups.get("part"):
            yield Violation(rule="part-number", file=path, message="has no part number")
        if groups.get("assembly"):
            number = "-".join(groups[g] for g in ("project", "assembly", "part") if groups.get(g))
            numbers[number].add(path)

    if rules.unique_numbers:
        for number, paths in numbers.items():
            if len(paths) > 1:
                message = f"number {number} is used by {len(paths)} files: {'; '.join(sorted(paths))}"
                yield Violation(rule="repeated-number", file=None, message=message)


def _check_repeated_names(paths: list[str]):
    by_name = defaultdict(set)
    for path in paths:
        by_name[PurePosixPath(path).name.casefold()].add(path)
    for same in by_name.values():
        if len(same) > 1:
            files = "; ".join(sorted(same))
            message = f"these files have the same name, so Inventor may load the wrong one: {files}"
            yield Violation(rule="repeated-file-name", file=None, message=message)


def _check_missing_files(reading: CadReading):
    for missing in reading.missing_files:
        message = f"'{missing.name}' is used {missing.placements} time(s) but was not found"
        yield Violation(rule="missing-file", file=None, message=message)


def _check_materials(documents: list[Document], convention: Convention):
    placeholders = {name.casefold() for name in convention.placeholder_materials}
    for document in documents:
        material = document.material
        if document.mass.overridden is True:
            continue  # a mass typed in by hand does not depend on the material
        if isinstance(material, str) and material.casefold() in placeholders:
            message = f"material is still '{material}', so its mass is unreliable"
            yield Violation(rule="no-material", file=document.path, message=message)


def value_problem(parameter: Parameter, rule: ParameterRule) -> str | None:
    """Say what is wrong with one parameter, or None."""
    value = parameter.value
    if rule.type == "port":
        allowed = parameter.kind in (UnitKind.NONE, UnitKind.TEXT)
    else:
        allowed = rule.unit.allows(parameter.kind)
    if not allowed:
        wanted = "a plain number or text" if rule.type == "port" else rule.unit.replace("_", " ")
        return f"has the unit '{parameter.unit}', but should be {wanted}"
    if isinstance(value, NotExtracted):
        return f"could not be read: {value.not_extracted}"
    if isinstance(value, str) and not value.strip():
        return "is empty"
    if rule.type == "port" and isinstance(value, float) and (value < 0 or not value.is_integer()):
        return f"is {value:g}, but a port is a whole number or text"
    if rule.min_exclusive is not None and isinstance(value, float) and value <= rule.min_exclusive:
        return f"is {value:g}, but must be more than {rule.min_exclusive:g}"
    return None


def split_parameter(name: str, convention: Convention) -> tuple[str, str, str] | None:
    """MOTOR_ARM_PORT -> ("MOTOR", "ARM", "PORT"), or None if it belongs to no group."""
    if name.count("_") < 2:  # quick, because most parameters are not in a group
        return None
    upper = name.upper()
    for group, members in convention.groups.items():
        for member in members:
            start, end = f"{group}_", f"_{member}"
            if upper.startswith(start) and upper.endswith(end) and len(upper) > len(start) + len(end):
                return group, upper[len(start) : -len(end)], member
    return None


def _check_groups(reading: CadReading, project: list[Document], convention: Convention):
    # (group, NAME) -> member -> every place that defines it
    found = defaultdict(lambda: defaultdict(list))
    for document in project:
        for parameter in document.parameters:
            parts = split_parameter(parameter.name, convention)
            if parts is None:
                continue
            group, name, member = parts
            found[group, name][member].append((document, parameter))
            if parameter.name != parameter.name.upper():
                message = f"parameter '{parameter.name}' should be in capitals"
                yield Violation(rule="parameter-name", file=document.path, message=message)

    ports = defaultdict(lambda: defaultdict(set))  # (group, member) -> value -> NAMEs
    for (group, name), members in found.items():
        first_file = min(document.path for places in members.values() for document, _ in places)
        for member, rule in convention.groups[group].items():
            full_name = f"{group}_{name}_{member}"
            places = members.get(member, [])
            if not places and not rule.optional:
                message = f"missing required parameter '{full_name}'"
                yield Violation(rule="missing-parameter", file=first_file, message=message)
            good_values = set()
            for document, parameter in places:
                problem = value_problem(parameter, rule)
                if problem:
                    message = f"parameter '{full_name}' {problem}"
                    yield Violation(rule="parameter-value", file=document.path, message=message)
                else:
                    good_values.add(comparable(parameter.value))
            if len(good_values) > 1:
                files = "; ".join(sorted({document.path for document, _ in places}))
                message = f"parameter '{full_name}' has different values in: {files}"
                yield Violation(rule="conflicting-parameter", file=None, message=message)
            if rule.unique:
                for value in good_values:
                    ports[group, member][value].add(name)

        yield from _check_limits(group, name, members, convention)

    for (group, member), values in ports.items():
        for value, names in values.items():
            if len(names) > 1:
                message = f"check this: {group} {member} '{value}' is used by {', '.join(sorted(names))}"
                yield Violation(rule="shared-value", file=None, message=message)

    for group, names in convention.expected.items():
        for name in names:
            if (group, name) not in found:
                message = f"no '{group}_{name}_...' parameters, but the programmers expect them"
                yield Violation(rule="missing-expected", file=None, message=message)

    for category, placed in _count_library_parts(reading, convention).items():
        described = sum(1 for group, _ in found if group == category.upper())
        if placed > described:
            message = f"{placed} {category}(s) placed, but only {described} described by parameters"
            yield Violation(rule="undescribed-part", file=None, message=message)


def _check_limits(group: str, name: str, members: dict, convention: Convention):
    """In a group with the members MIN and MAX: the smaller one first, and both a length or both an angle."""
    rules = convention.groups[group]
    if not {"MIN", "MAX"} <= rules.keys() or not {"MIN", "MAX"} <= members.keys():
        return
    (document, low), (_, high) = members["MIN"][0], members["MAX"][0]
    if value_problem(low, rules["MIN"]) or value_problem(high, rules["MAX"]):
        return  # reported already
    if not isinstance(low.value, float) or not isinstance(high.value, float):
        return
    pair = f"'{group}_{name}_MIN' and '{group}_{name}_MAX'"
    if low.kind is not high.kind:
        message = f"{pair} are a {low.kind} and a {high.kind}, but limit one movement"
    elif low.value > high.value:
        message = f"{pair} are the wrong way round: the smallest is larger than the largest"
    else:
        return
    yield Violation(rule="limit-order", file=document.path, message=message)


def comparable(value: float | str) -> str:
    """Port 5 as a number and "5" as text are the same port."""
    return f"{value:.9g}" if isinstance(value, float) else value.strip()


def category_of(path: str, convention: Convention) -> str | None:
    """ "motor" or "sensor" for a library file that is one, by the folder it is in."""
    library, _, inside = path.partition("/")
    rules = convention.libraries
    if library.casefold() not in {folder.casefold() for folder in rules.folders}:  # as Windows compares
        return None
    if rules.category_exclude and rules.category_exclude.search(inside.rsplit("/", 1)[-1]):
        return None
    for category, folders in rules.categories.items():
        if any(inside.casefold().startswith(f"{folder.casefold()}/") for folder in folders):
            return category
    return None


def _count_library_parts(reading: CadReading, convention: Convention) -> Counter[str]:
    """Count placed motors, sensors and so on. A motor can be an assembly: then count it once."""
    categories = {d.key: category_of(d.path, convention) for d in reading.documents}
    counts, counted = Counter(), set()
    for occurrence in sorted(reading.occurrences, key=lambda o: len(o.path)):
        category = categories[occurrence.document] if isinstance(occurrence.document, str) else None
        if category is None:
            continue
        above = (occurrence.path[:n] for n in range(1, len(occurrence.path)))
        if not any(path in counted for path in above):
            counts[category] += 1
            counted.add(occurrence.path)
    return counts


def _check_top_parameters(top: Document, documents: list[Document], convention: Convention):
    present = {p.name: p for p in top.parameters}
    known = set().union(*(part_names(d.path, convention) for d in documents))
    for parameter in top.parameters:
        if parameter.name.upper() in convention.top_assembly_parameters and not parameter.name.isupper():
            message = f"parameter '{parameter.name}' is not used, because it is not in capitals"
            yield Violation(rule="parameter-name", file=top.path, message=message)
    for name, rule in convention.top_assembly_parameters.items():
        if name not in present:
            continue
        if rule.needs and rule.needs not in present:
            message = f"'{name}' is given without '{rule.needs}'"
            yield Violation(rule="missing-parameter", file=top.path, message=message)
        problem = value_problem(present[name], rule)
        if problem:
            yield Violation(rule="parameter-value", file=top.path, message=f"parameter '{name}' {problem}")
        elif rule.type == "part_list":
            for part in split_part_list(present[name].value):
                if part.casefold() not in known:
                    message = f"'{name}' lists '{part}', which is not in the CAD"
                    yield Violation(rule="unknown-part", file=top.path, message=message)


def split_part_list(text: str) -> list[str]:
    """ "27ABC-110 Bumpers; Battery" -> both names. "none" -> no names."""
    parts = [part.strip() for part in text.split(";") if part.strip()]
    return [] if [part.casefold() for part in parts] == ["none"] else parts


def part_names(path: str, convention: Convention) -> set[str]:
    """What a person may call a file: its whole name, or only the description in it. In small letters."""
    description = (name_groups(path, convention) or {}).get("description")
    return {name.casefold() for name in (stem_of(path), description) if name}
