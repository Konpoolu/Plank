"""An InventorReader without Inventor, for tests and for work on other computers."""

from pathlib import Path

from plank.host.inventor.editing import by_file, expression
from plank.host.inventor.reader import InventorError, InventorHealth
from plank.shared.edits import Operation, ReadBack, SetParameter
from plank.shared.extraction import CadReading, Extraction
from plank.shared.paths import same_file_key


class FakeInventorReader:
    """Always returns the same reading, or raises `error` to imitate a failure."""

    def __init__(self, reading: CadReading, *, signed_in: bool = True, error: InventorError | None = None):
        self.reading = reading
        self.signed_in = signed_in
        self.error = error
        self.running = True
        self.broken: dict[str, int] = {}

    @classmethod
    def from_extraction(cls, path: Path) -> "FakeInventorReader":
        """Use the CAD part of an `extraction.json`, such as tests/fixtures/extraction/robot.json."""
        extraction = Extraction.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(CadReading(**{name: getattr(extraction, name) for name in CadReading.model_fields}))

    def health(self) -> InventorHealth:
        return InventorHealth(running=self.running, signed_in=self.signed_in, build="fake")

    def read(self, workspace: Path, top_assembly: str) -> CadReading:
        if not self.running:
            raise InventorError("Inventor is not running")
        if self.error:
            raise self.error
        if top_assembly != self.reading.top_assembly:
            only = self.reading.top_assembly
            raise InventorError(f"cannot open '{top_assembly}': the fake only has '{only}'")
        return self.reading.model_copy(deep=True)

    def edit(self, workspace: Path, folder: str, operations: list[Operation]) -> list[ReadBack]:
        """Appends a line to each named file, so its hash changes as Inventor's save would."""
        if self.error:
            raise self.error
        read = []
        for group in by_file(operations, same_file_key).values():
            path = workspace / folder / group[0][1].file
            if not path.is_file():
                raise InventorError(f"'{group[0][1].file}' is not in this version.")
            with path.open("ab") as file:
                file.write(b"\nedited by the fake Inventor")
            for place, operation in group:
                shown = expression(operation) if isinstance(operation, SetParameter) else operation.value
                read.append(ReadBack(operation=place, value=shown))
        return sorted(read, key=lambda item: item.operation)

    def close(self) -> None:
        self.running = False
