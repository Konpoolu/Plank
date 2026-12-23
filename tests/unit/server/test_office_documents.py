"""Excel, Word and PDF documents, made here with invented contents."""

import datetime
import io
import re
import zipfile

import docx
import openpyxl
import pytest
from pypdf import PdfWriter
from test_documents import lab, push  # noqa: F401  the fixtures

from plank.server.documents import readers
from plank.server.documents.readers import CannotRead, Line


def read(tmp_path, kind, data):
    (tmp_path / "document").write_bytes(data)
    return readers.read(kind, tmp_path / "document")


def saved(document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def workbook(*rows, title="Motors") -> openpyxl.Workbook:
    book = openpyxl.Workbook()
    book.active.title = title
    for row in rows:
        book.active.append(row)
    return book


def repacked(data: bytes, name: str, change) -> bytes:
    """The same zip file with one of its files changed."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as new:
        for entry in old.infolist():
            content = old.read(entry)
            new.writestr(entry.filename, change(content) if entry.filename == name else content)
    return buffer.getvalue()


def pdf(*pages: list[str]) -> bytes:
    """A small PDF written by hand: one list of text lines for each page."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    kids = []
    for lines in pages:
        text = "BT /F1 12 Tf 14 TL 50 700 Td " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
        objects.append(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream".encode())
        page = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {len(objects)} 0 R"
        objects.append(f"{page} /Resources << /Font << /F1 3 0 R >> >> >>".encode())
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode()
    out, places = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, start=1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    head = b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    end = b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, len(out))
    return out + head + table + end


# --- Excel --------------------------------------------------------------------------------------------


def test_every_cell_has_its_address(tmp_path):
    book = workbook(["Mechanism", "CAN ID", "Ratio"], ["Arm", 5, 6.75], [], ["Shooter", 9, 1 / 3])
    book.create_sheet("Pits | B9 7")["C2"] = "spare"
    lines, _ = read(tmp_path, "excel", saved(book))
    assert lines == [
        Line("sheet Motors, row 1", "A1: Mechanism | B1: CAN ID | C1: Ratio", "Motors"),
        Line("sheet Motors, row 2", "A2: Arm | B2: 5 | C2: 6.75", "Motors"),
        Line("sheet Motors, row 4", "A4: Shooter | B4: 9 | C4: 0.333333333333333", "Motors"),
        Line("sheet Pits | B9 7, row 2", "C2: spare", "Pits | B9 7"),
    ]


def test_values_of_every_type(tmp_path):
    book = workbook([True, datetime.date(2026, 12, 23), 0.25, "5 | B1: 9", 1e-7, 123456789012])
    book.active["C1"].number_format = "0.0%"
    (line,), _ = read(tmp_path, "excel", saved(book))
    assert line.text == (
        "A1: TRUE | B1: 2026-12-23 | C1: 25% | D1: 5 \\| B1: 9 | E1: 1e-07 | F1: 123456789012"
    )


def test_a_formula_gives_its_saved_result_or_says_that_there_is_none(tmp_path):
    data = saved(workbook([2, "=A1*3"]))
    (line,), _ = read(tmp_path, "excel", data)
    assert line.text.startswith("A1: 2 | B1: not extracted: a formula whose result was not saved")
    with_result = repacked(
        data, "xl/worksheets/sheet1.xml", lambda x: re.sub(rb"<v ?/>|<v></v>", b"<v>6</v>", x)
    )
    (line,), _ = read(tmp_path, "excel", with_result)
    assert line.text == "A1: 2 | B1: 6"


def test_a_hidden_sheet_is_named(tmp_path):
    book = workbook(["x"])
    book.create_sheet("Old")["A1"] = "old value"
    book["Old"].sheet_state = "hidden"
    lines, notes = read(tmp_path, "excel", saved(book))
    assert lines[1].text == "A1: old value" and "The sheet Old is hidden in Excel." in notes


# --- Word ---------------------------------------------------------------------------------------------


def test_paragraphs_and_tables_of_word(tmp_path):
    document = docx.Document()
    document.add_heading("Arm")
    document.add_paragraph("")
    document.add_paragraph("Soft limit: 110 degrees")
    table = document.add_table(rows=2, cols=2)
    for cell, text in zip([c for row in table.rows for c in row.cells], ["Motor", "Port", "Arm", "5"]):
        cell.text = text
    document.add_paragraph("End")
    lines, notes = read(tmp_path, "word", saved(document))
    assert lines == [
        Line("paragraph 1", "Arm"),
        Line("paragraph 3", "Soft limit: 110 degrees"),
        Line("table 1, row 1", "A: Motor | B: Port", "table 1"),
        Line("table 1, row 2", "A: Arm | B: 5", "table 1"),
        Line("paragraph 4", "End"),
    ]
    assert len(notes) == 1


def test_values_after_a_merged_cell_keep_their_column(tmp_path):
    """They moved one letter to the left, so a value stood under the heading of another one."""
    document = docx.Document()
    table = document.add_table(rows=2, cols=4)
    for cell, text in zip(table.rows[0].cells, ("Motor", "Port", "Ratio", "Speed")):
        cell.text = text
    table.cell(1, 0).merge(table.cell(1, 1)).text = "ARM"
    table.cell(1, 2).text, table.cell(1, 3).text = "60", "6000"
    lines, _ = read(tmp_path, "word", saved(document))
    assert [line.text for line in lines] == [
        "A: Motor | B: Port | C: Ratio | D: Speed",
        "A: ARM | C: 60 | D: 6000",
    ]


def test_half_a_character_in_a_document_can_be_sent(tmp_path, monkeypatch):
    monkeypatch.setitem(
        readers.READERS, "pdf", lambda *_: [readers.Line("page 1", readers._short("a\ud83d"))]
    )
    lines, _ = read(tmp_path, "pdf", b"")
    assert lines[0].text.encode() == b"a?"


def test_tracked_changes_are_not_left_out_in_silence(tmp_path):
    document = docx.Document()
    document.add_paragraph("The port is 5")
    change = b'<w:ins w:id="1" w:author="x"><w:r><w:t>5</w:t></w:r></w:ins></w:p>'
    data = repacked(saved(document), "word/document.xml", lambda x: x.replace(b"</w:p>", change, 1))
    _, notes = read(tmp_path, "word", data)
    assert "It has tracked changes. Their text is missing here." in notes


# --- PDF ----------------------------------------------------------------------------------------------


def test_lines_of_a_pdf_have_their_page(tmp_path):
    lines, notes = read(tmp_path, "pdf", pdf(["Motor list", "Arm 5"], [], ["Shooter 9"]))
    assert lines == [
        Line("page 1, line 1", "Motor list"),
        Line("page 1, line 2", "Arm 5"),
        Line("page 3, line 1", "Shooter 9"),
    ]
    assert "No text was found on these pages, which may be pictures: 2." in notes


def test_a_pdf_with_a_password(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt("secret", algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(CannotRead, match="password"):
        read(tmp_path, "pdf", buffer.getvalue())


# --- Hostile and damaged files ------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["excel", "word"])
def test_a_small_file_that_unpacks_to_far_too_much(tmp_path, kind):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr("xl/workbook.xml", b"0" * (readers.MOST_UNPACKED + 1))
    assert len(buffer.getvalue()) < 1_000_000
    with pytest.raises(CannotRead, match="unpack to more than 200 MB"):
        read(tmp_path, kind, buffer.getvalue())


def test_a_document_cannot_pull_in_files_of_the_server(tmp_path):
    """XML can ask its reader to insert another file."""
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    trick = f'<!DOCTYPE x [<!ENTITY a SYSTEM "{secret.as_uri()}">]>'.encode()

    def with_entity(text: bytes) -> bytes:
        head, mark, rest = text.partition(b"?>") if text.startswith(b"<?xml") else (b"", b"", text)
        return head + mark + trick + rest.replace(b"HERE", b"&a;")

    document = docx.Document()
    document.add_paragraph("HERE")
    book = repacked(saved(workbook(["x"])), "xl/worksheets/sheet1.xml", with_entity)
    book = repacked(book, "xl/sharedStrings.xml", lambda x: with_entity(x.replace(b">x<", b">HERE<")))
    for kind, data in (
        ("word", repacked(saved(document), "word/document.xml", with_entity)),
        ("excel", book),
    ):
        try:
            lines, notes = read(tmp_path, kind, data)
        except Exception:
            continue  # refusing it is fine too
        assert "SECRET" not in str(lines) + str(notes)


@pytest.mark.parametrize("ending", ["xlsx", "docx", "pdf"])
def test_damaged_documents_say_so(push, ending):  # noqa: F811
    good = {"xlsx": saved(workbook(["x"])), "docx": saved(docx.Document()), "pdf": pdf(["x"])}[ending]
    files = {f"cut.{ending}": good[: len(good) // 2], f"empty.{ending}": b"", f"other.{ending}": b"<html>"}
    lab = push(files=files)  # noqa: F811
    for name in files:
        shown = lab.tools.read_document("demo", name)
        assert f"{name} cannot be read: it is damaged" in shown or "It has no text." in shown
    assert "not in cache" in lab.tools.find_in_documents("demo", "shooter")


def test_an_excel_value_through_the_tools(push):  # noqa: F811
    lab = push(files={"Wiring.xlsx": saved(workbook(["Mechanism", "CAN ID"], ["Shooter", 9]))})  # noqa: F811
    found = lab.tools.find_in_documents("demo", "shooter CAN ID")
    assert "From the document Wiring.xlsx:" in found
    assert "sheet Motors, row 1: A1: Mechanism | B1: CAN ID   (first row of the table)" in found
    assert "sheet Motors, row 2: A2: Shooter | B2: 9" in found
    assert "sheet Motors, row 2" in lab.tools.read_document("demo", "wiring", "sheet Motors")
