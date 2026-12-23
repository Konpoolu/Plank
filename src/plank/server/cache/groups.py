"""Sections for the values that designers type as parameters: sensors, mounts and whatever else the convention
lists. Every name comes from config/convention.yaml, because another company has other ones."""

from collections import defaultdict

from plank.server.cache.robot import Robot
from plank.server.cache.text import escape, parameter_value, table
from plank.shared.convention import ParameterRule
from plank.shared.extraction import Document, Parameter
from plank.shared.schema import NotExtracted
from plank.shared.units import UnitKind

Definition = tuple[Document, Parameter]


def group_section(robot: Robot, group: str) -> list[str]:
    lines = [f"## {group_title(group)}", ""]
    rows = group_table(robot, group)
    if rows:
        return [*lines, "As typed by the designers in parameters. Not measured in the CAD.", "", *rows]
    thing = group.replace("_", " ").lower()
    lines.append(f"Not given: no parameter in this CAD describes a {thing}.")
    if any(robot.category(d) == group.lower() for d in robot.library_documents):
        lines.append(f"The robot does have {group_title(group).lower()}: see Library parts.")
    return [*lines, ""]


def group_title(group: str) -> str:
    """SENSOR -> Sensors"""
    words = group.replace("_", " ").capitalize()
    return f"{words}es" if words.endswith(("s", "x", "ch", "sh")) else f"{words}s"


def group_table(robot: Robot, group: str) -> list[str]:
    """A table with a row for every NAME, or nothing."""
    rules = robot.convention.groups[group]
    rows = []
    for name, members in sorted(parameters_by_name(robot, group).items()):
        values = [_member(robot, rule, members.get(member, [])) for member, rule in rules.items()]
        files = {d.key: robot.link(d) for definitions in members.values() for d, _ in definitions}
        rows.append([escape(name), *values, ", ".join(files[key] for key in sorted(files))])
    headings = ["Name", *(member.replace("_", " ").capitalize() for member in rules), "Parameters are in"]
    return table(headings, rows) if rows else []


def parameters_by_name(robot: Robot, group: str) -> dict[str, dict[str, list[Definition]]]:
    """NAME -> member -> every place that defines it. Only project files count, as in the convention check."""
    return robot.parameter_groups[group]


def _member(robot: Robot, rule: ParameterRule, definitions: list[Definition]) -> str:
    """One value. If two files disagree, all of them: choosing one could be wrong."""
    if not definitions:
        return "not given"
    files_by_value = defaultdict(list)
    for document, parameter in definitions:
        files_by_value[_value(rule, parameter)].append(robot.label(document))
    if len(files_by_value) == 1:
        return next(iter(files_by_value))
    each = "; ".join(f"{value} in {', '.join(files)}" for value, files in files_by_value.items())
    return f"**conflicting values**: {each}"


def _value(rule: ParameterRule, parameter: Parameter) -> str:
    """A length typed without a unit is not in mm, so a value of the wrong type always says so."""
    text = parameter_value(parameter)
    kind = parameter.kind
    if rule.type == "port":
        wanted, allowed = "a plain number or text", kind in (UnitKind.NONE, UnitKind.TEXT)
    else:
        wanted, allowed = rule.unit.replace("_", " "), rule.unit.allows(kind)
    if allowed or isinstance(parameter.value, NotExtracted):
        return text
    given = "a number without a unit" if kind is UnitKind.NONE else str(kind)
    return f"{text} (**wrong type**: this is {given}, but should be {wanted})"
