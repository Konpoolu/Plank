"""What every Plank schema has in common."""

import json
from typing import Annotated, TypeVar

from pydantic import BaseModel, ConfigDict, FailFast, Field


class Schema(BaseModel):
    """Base of every message and file format.

    Unknown fields are refused, so a misspelled name or a mismatched host and server fail loudly.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class NotExtracted(Schema):
    """Stands where a value should be when it could not be read. Never replaced by a guess."""

    not_extracted: Annotated[str, Field(min_length=1)]  # the reason


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ProjectId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]  # also a folder name
VersionId = Annotated[str, Field(pattern=r"^v([0-9]{4}|[1-9][0-9]{4,8})$")]  # v0001 ... v9999, v10000

# Every list in a message or file. Checking stops at the first wrong entry, because describing millions of
# mistakes would fill the server's memory.
Item = TypeVar("Item")
Many = Annotated[list[Item], FailFast()]
Names = Annotated[tuple[str, ...], FailFast()]


def canonical_json(model: Schema) -> str:
    """The one way to write a schema to a file: equal content always gives equal bytes."""
    data = model.model_dump(mode="json")
    return json.dumps(data, sort_keys=True, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
