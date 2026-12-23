"""Typed edit operations: the only way an edit reaches Inventor (docs/edits.md, decision 69).

A person or an AI tool proposes operations; the server checks them against the version's extraction; a
designer approves; the Windows host applies them to its own copy of the files. No operation carries code or an
Inventor expression. Text in an operation is data, never instructions, wherever it is shown.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from plank.shared.paths import RelativePath
from plank.shared.schema import Many, Schema, Sha256, VersionId

MOST_OPERATIONS = 10
# The properties Plank reads (KEPT_PROPERTIES in host/inventor/reading.py), all in the set PROPERTY_SET.
# Only these may be set, so the server can always say what the value was before.
EDITABLE_PROPERTIES = ("Part Number", "Description", "Stock Number", "Vendor")
PROPERTY_SET = "Design Tracking Properties"


def _plain_text(text: str) -> str:
    """One line of printable text. Quotes are refused because Inventor writes a text parameter in quotes."""
    if any(not character.isprintable() for character in text):
        raise ValueError("only printable characters on one line")
    if '"' in text:
        raise ValueError('no double quotes (")')
    return text


PlainText = Annotated[str, Field(max_length=255), AfterValidator(_plain_text)]
# Inventor's parameter names: a letter or underscore, then letters, digits and underscores
ParameterName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")]
# Inventor's name for a unit, such as "mm", "in", "deg" or "ul". "text" for a text parameter
UnitName = Annotated[str, Field(pattern=r"^[A-Za-z_]{1,20}$")]


class OperationKind(StrEnum):
    SET_PARAMETER = "set_parameter"
    SET_PROPERTY = "set_property"


class SetParameter(Schema):
    """Give a user parameter a new value: a plain number with its unit, or text with the unit "text"."""

    op: Literal[OperationKind.SET_PARAMETER]
    file: RelativePath  # inside the design's folder, as in the manifest
    name: ParameterName
    value: Annotated[PlainText, Field(min_length=1, max_length=100)]
    unit: UnitName


class SetProperty(Schema):
    op: Literal[OperationKind.SET_PROPERTY]
    file: RelativePath
    name: Literal[EDITABLE_PROPERTIES]
    value: PlainText  # may be empty, which clears the property


Operation = Annotated[SetParameter | SetProperty, Field(discriminator="op")]


class NewProposal(Schema):
    """POST /api/projects/{project}/proposals, and the MCP tool propose_edit"""

    base_version: VersionId
    reason: Annotated[PlainText, Field(min_length=1, max_length=500)]
    operations: Annotated[Many[Operation], Field(min_length=1, max_length=MOST_OPERATIONS)]


class EditOrder(Schema):
    """In an edit job: what to apply, in order, to the files of the job's version."""

    proposal: Annotated[int, Field(ge=1)]
    operations: Annotated[Many[Operation], Field(min_length=1, max_length=MOST_OPERATIONS)]


class EditedFile(Schema):
    path: RelativePath  # inside the design's folder
    before: Sha256
    after: Sha256
    size: Annotated[int, Field(ge=0)]


class ReadBack(Schema):
    """What Inventor holds after an operation, as Inventor writes it, for a person to compare."""

    operation: Annotated[int, Field(ge=0, lt=MOST_OPERATIONS)]  # its place in the order
    value: Annotated[str, Field(max_length=300)]


class EditResult(Schema):
    """PUT /api/host/jobs/{id}/edit-result, after every changed file was sent"""

    lease_id: Annotated[str, Field(min_length=1, max_length=100)]
    files: Annotated[Many[EditedFile], Field(min_length=1, max_length=MOST_OPERATIONS)]
    read_back: Annotated[Many[ReadBack], Field(max_length=MOST_OPERATIONS)]
