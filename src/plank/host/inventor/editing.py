"""Applies typed edit operations to one open document (docs/edits.md). Only com.py calls it.

The calls were tried on invented parts on 2026-12-19 (docs/inventor-test-results.md, eighth test). Never log a
value: they come from the person or AI tool that proposed the edit, and become CAD values.
"""

import re
from collections import Counter

from plank.host.inventor.reader import InventorError
from plank.shared.edits import PROPERTY_SET, Operation, ReadBack, SetParameter

LONGEST_READ_BACK = 300


def expression(operation: SetParameter) -> str:
    """What Inventor is given: a plain number with its unit, or text in quotes. Never an expression."""
    if operation.unit.casefold() == "text":
        return f'"{operation.value}"'  # the schema refuses quotes inside, so the text cannot end early
    return f"{operation.value} {operation.unit}"


def apply_to_document(document, operations: list[tuple[int, Operation]]) -> list[ReadBack]:
    """Each operation with its place in the proposal. Returns what Inventor holds afterwards, as written."""
    read = []
    for place, operation in operations:
        if isinstance(operation, SetParameter):
            parameter = document.ComponentDefinition.Parameters.UserParameters.Item(operation.name)
            parameter.Expression = expression(operation)
            document.Update()
            value = parameter.Expression
        else:
            item = document.PropertySets.Item(PROPERTY_SET).Item(operation.name)
            item.Value = operation.value
            value = item.Value
        read.append(ReadBack(operation=place, value=str(value)[:LONGEST_READ_BACK]))
    return read


# What a definition holds that Inventor may be unable to compute with a new value. A part has no constraints
CAN_BREAK = ("Parameters", "Sketches", "Features", "Constraints", "Joints")


def broken_in(document) -> Counter[str]:
    """The names of everything that Inventor marks as broken. It reports no error by itself: the part only
    loses the feature, and its mass is wrong (tried 2026-12-21, docs/inventor-test-results.md)."""
    from plank.host.inventor.reading import BROKEN  # here, because the fake reader needs no Inventor

    found = Counter()
    for kind in CAN_BREAK:
        for item in getattr(document.ComponentDefinition, kind, None) or ():
            if item.HealthStatus in BROKEN:
                found[item.Name] += 1
    return found


def apply_and_check(document, operations: list[tuple[int, Operation]]) -> list[ReadBack]:
    """`apply_to_document`, but refuses values with which Inventor can no longer build the file."""
    before = broken_in(document)
    read = apply_to_document(document, operations)
    if lost := broken_in(document) - before:
        names = ", ".join(f"'{name}'" for name in sorted(lost)[:5])
        more = f" and {len(lost) - 5} more" if len(lost) > 5 else ""
        raise InventorError(
            f"with these values it can no longer compute {names}{more} in '{operations[0][1].file}'. The part"
            " would lose them without an error. Try the values in Inventor to see which ones work"
        )
    return read


def refuse_ruled(rules, operations: list[tuple[int, Operation]]) -> None:
    """Refuse a parameter that an iLogic rule of the file uses. Rules are off, as pushed files are untrusted,
    so what the rule sets would keep its old value without an error. `rules` is None when there are none."""
    for rule in rules or ():
        for _, operation in operations:
            if isinstance(operation, SetParameter) and re.search(
                rf"(?<!\w){re.escape(operation.name)}(?!\w)", rule.Text, re.IGNORECASE
            ):
                raise InventorError(
                    f"the iLogic rule '{rule.Name}' in '{operation.file}' uses '{operation.name}'. Plank"
                    " does not run rules, so other values would stay old. Make this change in Inventor"
                )


def by_file(operations: list[Operation], key) -> dict[str, list[tuple[int, Operation]]]:
    """Group operations by file, keeping their order, so each file is opened and saved once."""
    grouped: dict[str, list[tuple[int, Operation]]] = {}
    for place, operation in enumerate(operations):
        grouped.setdefault(key(operation.file), []).append((place, operation))
    return grouped
