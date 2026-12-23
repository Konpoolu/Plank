"""What the rest of the host may ask of Inventor, whichever implementation is behind it."""

from pathlib import Path
from typing import Protocol

from plank.shared.edits import Operation, ReadBack
from plank.shared.extraction import CadReading
from plank.shared.schema import Schema


class InventorError(Exception):
    """Inventor could not do what was asked. The message is shown to people."""


class InventorHealth(Schema):
    running: bool
    signed_in: bool | None  # None when it cannot be told
    build: str | None


class InventorReader(Protocol):
    # After `read`: parts of the design, and how many features Inventor cannot compute in each
    broken: dict[str, int]

    def health(self) -> InventorHealth: ...

    def read(self, workspace: Path, top_assembly: str) -> CadReading:
        """Open the assembly read-only, read it and close it without saving.

        `top_assembly` is relative to `workspace`, with "/". Values come back in Plank's units, and what
        could not be read as NotExtracted. Raises InventorError if the assembly cannot be opened.
        """
        ...

    def edit(self, workspace: Path, folder: str, operations: list[Operation]) -> list[ReadBack]:
        """Apply the operations to the files in `workspace/folder`, save each changed file alone, close it.

        Only for the worker's own copy of a version (docs/edits.md). Raises InventorError if it cannot,
        or if Inventor can then no longer compute something that it could before.
        """
        ...

    def close(self) -> None:
        """Quit Inventor. Safe to call twice."""
        ...
