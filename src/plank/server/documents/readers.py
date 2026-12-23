"""Turns one document into lines of text, each with its place. Runs only in the process of child.py."""

import csv
import datetime
import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

LONGEST_VALUE = 2_000  # characters of one line or one cell
MOST_LINES = 50_000
MOST_TEXT = 2_000_000  # characters of the whole document
MOST_UNPACKED = 200_000_000  # bytes. Word and Excel files are zip files, and a small one can hold a lot


class Line(NamedTuple):
    place: str  # how an answer cites it, such as "line 12"
    text: str
    table: str = ""  # lines of one table have the same name here, and the first one is its heading


class CannotRead(Exception):
    """The reason is shown to people. It never repeats anything from the document."""


def read(kind: str, file: Path) -> tuple[list[Line], list[str]]:
    """The lines of a document, and notes about what is not in them."""
    lines, notes, size = [], [], 0
    for line in READERS[kind](file, notes):
        size += len(line.text)
        if len(lines) == MOST_LINES or size > MOST_TEXT:
            notes.append(f"It is too long: everything after {lines[-1].place} is left out.")
            break
        lines.append(line)
    return lines, notes


def _short(text: str) -> str:
    text = text.encode("utf-8", "replace").decode()  # a PDF can hold half a character, which no reply can
    return text if len(text) <= LONGEST_VALUE else f"{text[:LONGEST_VALUE]}... (cut here)"


def _row(cells: list[tuple[str, str]]) -> str:
    """Cells with their addresses: "B3: 5 | C3: 6". A cell cannot pretend to be two."""
    return " | ".join(f"{name}: {_short(text.strip()).replace('|', '\\|')}" for name, text in cells)


def column(number: int) -> str:
    """1 -> A, 27 -> AA, as a spreadsheet names its columns."""
    name = ""
    while number:
        number, letter = divmod(number - 1, 26)
        name = chr(ord("A") + letter) + name
    return name


# --- Text and CSV -------------------------------------------------------------------------------------


def _decoded(file: Path, notes: list[str]) -> str:
    data = file.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
            notes.append("It is not in UTF-8, so letters outside English may be wrong.")
    if "\0" in text:
        raise CannotRead("it is not a text file")
    return text


def _text(file: Path, notes: list[str]) -> Iterator[Line]:
    for number, text in enumerate(_decoded(file, notes).splitlines(), start=1):
        if text.strip():
            yield Line(f"line {number}", _short(text.rstrip()))


def _csv(file: Path, notes: list[str]) -> Iterator[Line]:
    text = _decoded(file, notes)
    first = next((line for line in text.splitlines() if line.strip()), "")
    separator = max(
        ",;\t", key=first.count
    )  # programs in many countries write ; because , is their decimal sign
    try:
        for number, cells in enumerate(
            csv.reader(io.StringIO(text, newline=""), delimiter=separator), start=1
        ):
            named = [(f"{column(c)}{number}", cell) for c, cell in enumerate(cells, start=1) if cell.strip()]
            if named:
                yield Line(f"row {number}", _row(named), table="table")
    except csv.Error:
        raise CannotRead("its rows and columns cannot be told apart") from None


# --- Excel --------------------------------------------------------------------------------------------


def _check_zip(file: Path) -> None:
    """The unpacked size is what the file says, but Python never unpacks more than that."""
    try:
        with zipfile.ZipFile(file) as packed:
            size = sum(entry.file_size for entry in packed.infolist())
    except zipfile.BadZipFile:
        raise CannotRead(
            "it is damaged, protected by a password, or not the type that its name says"
        ) from None
    if size > MOST_UNPACKED:
        raise CannotRead(f"it would unpack to more than {MOST_UNPACKED // 1_000_000} MB")


def _excel(file: Path, notes: list[str]) -> Iterator[Line]:
    from openpyxl import load_workbook

    _check_zip(file)
    notes.append("Charts, pictures and comments are not read.")
    # Once with the results that Excel saved and once with the formulas, to notice a formula without a result.
    # Opened here, because openpyxl refuses a path without .xlsx, and the file store has no such names
    with file.open("rb") as one, file.open("rb") as two:
        results = load_workbook(one, read_only=True, data_only=True)
        formulas = load_workbook(two, read_only=True)
        for sheet, same_sheet in zip(results.worksheets, formulas.worksheets, strict=True):
            if sheet.sheet_state != "visible":
                notes.append(f"The sheet {_short(sheet.title)} is hidden in Excel.")
            sheet.reset_dimensions()  # the size that the file states can be wrong
            same_sheet.reset_dimensions()
            rows = zip(sheet.iter_rows(), same_sheet.iter_rows())
            for number, (row, same_row) in enumerate(rows, start=1):
                named = [
                    (f"{column(c)}{number}", _cell_text(result))
                    for c, (result, formula) in enumerate(zip(row, same_row), start=1)
                    if formula.value is not None
                ]
                if named:
                    yield Line(f"sheet {_short(sheet.title)}, row {number}", _row(named), table=sheet.title)


def _cell_text(cell) -> str:
    value = cell.value
    if value is None:
        return "not extracted: a formula whose result was not saved. Open it in Excel and save it"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        if "%" in (cell.number_format or ""):
            return f"{value * 100:.12g}%"
        return f"{value:.15g}"
    if isinstance(value, datetime.date | datetime.time):  # a datetime is a date too
        return value.isoformat().removesuffix("T00:00:00")  # Excel gives every date a time
    return str(value)


# --- Word ---------------------------------------------------------------------------------------------


def _word(file: Path, notes: list[str]) -> Iterator[Line]:
    import docx
    from docx.table import Table

    _check_zip(file)
    document = docx.Document(str(file))
    notes.append("Headers, footers, footnotes, comments and pictures are not read.")
    for tag, what in (("ins", "tracked changes"), ("txbxContent", "text boxes")):
        if next(document.element.body.iter(f"{{{_WORD}}}{tag}"), None) is not None:
            notes.append(f"It has {what}. Their text is missing here.")
    paragraphs = tables = 0
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            tables += 1
            for number, row in enumerate(block.rows, start=1):
                cells = {}  # a merged cell comes several times. It counts where it begins, and the next one
                for c, cell in enumerate(row.cells, start=row.grid_cols_before + 1):  # keeps its own column
                    cells.setdefault(id(cell._tc), (column(c), cell.text))
                named = [(name, text) for name, text in cells.values() if text.strip()]
                if named:
                    yield Line(f"table {tables}, row {number}", _row(named), table=f"table {tables}")
        else:
            paragraphs += 1
            if block.text.strip():
                yield Line(f"paragraph {paragraphs}", _short(block.text.strip()))


_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# --- PDF ----------------------------------------------------------------------------------------------


def _pdf(file: Path, notes: list[str]) -> Iterator[Line]:
    from pypdf import PdfReader

    reader = PdfReader(file)
    if reader.is_encrypted:
        raise CannotRead("it is protected by a password")
    notes.append("A PDF does not say what belongs together, so columns of a table can be mixed up.")
    empty = []
    for page_number, page in enumerate(reader.pages, start=1):
        lines = [line for line in page.extract_text().splitlines() if line.strip()]
        if not lines:
            empty.append(str(page_number))
        for number, text in enumerate(lines, start=1):
            yield Line(f"page {page_number}, line {number}", _short(text.strip()))
    if empty:
        shown = ", ".join(empty[:20]) + (" and more" if len(empty) > 20 else "")
        notes.append(f"No text was found on these pages, which may be pictures: {shown}.")


READERS = {"text": _text, "csv": _csv, "excel": _excel, "word": _word, "pdf": _pdf}
