"""Leitura de planilhas: números de linha, valores estranhos e arquivos feitos para esgotar o servidor."""

import tracemalloc
import zipfile
from io import BytesIO

import pytest
from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.domain.errors import InvalidSpreadsheetError
from app.domain.guests import GuestListStatus
from app.infra.spreadsheets import TEMPLATE_COLUMNS, GuestSpreadsheetCodec

_MEGABYTE = 1024 * 1024


def _xlsx(rows: list[list[object]], *, far_cell: str | None = None) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert isinstance(sheet, Worksheet)
    for row in rows:
        sheet.append(row)
    if far_cell is not None:
        sheet[far_cell] = "x"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _with_part(payload: bytes, name: str, content: bytes) -> bytes:
    buffer = BytesIO(payload)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return buffer.getvalue()


def _guests(count: int) -> list[list[object]]:
    return [["Familia", "Nome", "Telefone"], *([f"Família {i}", f"Pessoa {i}", "21999990001"] for i in range(count))]


@pytest.mark.parametrize("name", ["xl/extra.xml", "xl/extra.rels", "xl/extra.dat"])
def test_a_small_zip_with_too_many_elements_is_refused_without_building_the_tree(name: str) -> None:
    bomb = _with_part(_xlsx(_guests(1)), name, b"<r>" + b"<c/>" * 600_000 + b"</r>")
    assert len(bomb) < 64 * 1024
    tracemalloc.start()
    try:
        with pytest.raises(InvalidSpreadsheetError):
            _ = GuestSpreadsheetCodec().parse(bomb)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 10 * _MEGABYTE


def test_a_cell_in_the_last_column_does_not_widen_every_row() -> None:
    payload = _xlsx(_guests(400), far_cell="XFD1")
    tracemalloc.start()
    try:
        rows, errors = GuestSpreadsheetCodec().parse(payload)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(rows) == 400
    assert errors == ()
    assert peak < 10 * _MEGABYTE


def _shared_text_bomb(text: str, rows: int) -> bytes:
    """O texto aparece uma vez no arquivo e todas as células apontam para ele."""
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    cells = "".join(f'<c r="{column}{{0}}" t="s"><v>2</v></c>' for column in "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    body = "".join(f'<row r="{number}">{cells.format(number)}</row>' for number in range(2, rows + 2))
    header = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
    parts = {
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{main}"><sheetData>{header}{body}</sheetData></worksheet>',
        "xl/sharedStrings.xml": f'<sst xmlns="{main}"><si><t>Familia</t></si><si><t>Nome</t></si>'
        f'<si><t xml:space="preserve"> {text}</t></si></sst>',
    }
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
    buffer = BytesIO()
    with (
        zipfile.ZipFile(BytesIO(_xlsx([["x"]]))) as source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for name in source.namelist():
            content = parts.get(name) or source.read(name).decode()
            override = f'<Override PartName="/xl/sharedStrings.xml" ContentType="{kind}"/></Types>'
            archive.writestr(name, content.replace("</Types>", override))
        archive.writestr("xl/sharedStrings.xml", parts["xl/sharedStrings.xml"])
    return buffer.getvalue()


def test_shared_texts_are_read() -> None:
    _, errors = GuestSpreadsheetCodec().parse(_shared_text_bomb("Ana", rows=1))
    assert [(error.row, error.field) for error in errors] == [(2, "Telefone")]


@pytest.mark.parametrize(("length", "rows"), [(40_000, 1), (30_000, 200)])
def test_one_long_text_shared_by_many_cells_is_refused(length: int, rows: int) -> None:
    bomb = _shared_text_bomb("x" * length, rows)
    assert len(bomb) < 64 * 1024
    with pytest.raises(InvalidSpreadsheetError):
        _ = GuestSpreadsheetCodec().parse(bomb)


def test_a_full_spreadsheet_with_images_still_fits() -> None:
    full: list[list[object]] = [
        [f"Família {i}", f"Grupo {i}", 1, "espera", 3, f"Pessoa {i}", "S", "adulto", "21999990001", f"Nota {i}"]
        for i in range(2000)
    ]
    payload = _with_part(
        _xlsx([list(TEMPLATE_COLUMNS), *full]), "xl/media/image1.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 99
    )
    rows, errors = GuestSpreadsheetCodec().parse(payload)
    assert len(rows) == 2000
    assert errors == ()
    assert rows[0].list_status is GuestListStatus.WAITLIST


def test_one_row_over_the_limit_is_refused_instead_of_cut() -> None:
    with pytest.raises(InvalidSpreadsheetError):
        _ = GuestSpreadsheetCodec().parse(_xlsx(_guests(2001)))


@pytest.mark.parametrize("value", ["²", "٣", "9" * 5000, "0", "-1", "1.5"])
def test_odd_numbers_are_row_errors(value: str) -> None:
    content = f"Familia;Nome;Telefone;Vagas_Totais;Prioridade\nSilva;Ana;21999990001;{value};{value}\n".encode()
    rows, errors = GuestSpreadsheetCodec().parse(content)
    assert rows == ()
    assert [(error.row, error.field) for error in errors] == [(2, "Prioridade (1-4)"), (2, "Vagas_Totais")]


def test_errors_point_to_the_row_seen_in_the_file_even_after_blank_rows() -> None:
    lines: list[list[object]] = [
        ["Familia", "Nome", "Telefone"],
        [],
        ["Silva", "Ana", "21999990001"],
        ["Silva", "Bia", "1"],
    ]
    content = "\n".join(";".join(str(cell) for cell in line) or ";;" for line in lines).encode()
    for payload in (content, _xlsx([line or [None] for line in lines])):
        rows, errors = GuestSpreadsheetCodec().parse(payload)
        assert [row.row_number for row in rows] == [3]
        assert [error.row for error in errors] == [4]


def test_missing_columns_and_empty_cells_are_not_filled_with_defaults() -> None:
    (row,), errors = GuestSpreadsheetCodec().parse(b"Familia;Nome;Telefone;Grupo\nSilva;Ana;21999990001;\n")
    assert errors == ()
    assert (row.list_status, row.priority, row.group_name, row.age_bracket) == (None, None, None, None)


def test_a_new_guest_without_age_or_phone_is_a_row_error() -> None:
    rows, errors = GuestSpreadsheetCodec().parse(b"Familia;Nome\nSilva;Ana\n")
    assert rows == ()
    assert [(error.row, error.field) for error in errors] == [(2, "Telefone")]


def test_a_malformed_invite_code_is_a_row_error() -> None:
    _, errors = GuestSpreadsheetCodec().parse(b"Familia;Nome;Telefone;Codigo_Convite\nSilva;Ana;21999990001;1O\n")
    assert [(error.row, error.field) for error in errors] == [(2, "Codigo_Convite")]
