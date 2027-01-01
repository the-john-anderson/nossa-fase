"""Planilhas de convidados (.xlsx e .csv): modelo, leitura validada e exportação segura."""

import csv
import re
import unicodedata
import zipfile
import zlib
from io import BytesIO, StringIO
from typing import IO, TYPE_CHECKING, Final, cast
from xml.etree.ElementTree import ParseError

import defusedxml.ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import TypeAdapter, ValidationError

from app.domain.errors import InvalidSpreadsheetError
from app.domain.guests import (
    MAX_FAMILY_SLOTS,
    AgeBracket,
    ExportFormat,
    GuestFamily,
    GuestListStatus,
    ImportRowError,
    InviteCode,
    SpreadsheetGuestRow,
)
from app.domain.models import Phone

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from xml.etree.ElementTree import Element

TEMPLATE_COLUMNS: Final = (
    "Familia",
    "Grupo",
    "Prioridade (1-4)",
    "Lista (convidado/espera)",
    "Vagas_Totais",
    "Nome_Convidado",
    "Chefe (S/N)",
    "Faixa_Etaria (adulto/crianca/bebe)",
    "Telefone",
    "Notas_Internas",
)
EXPORT_COLUMNS: Final = (
    *TEMPLATE_COLUMNS,
    "Codigo_Convite",
    "Status_RSVP",
    "Restricao_Alimentar",
)

_MAX_ZIP_ENTRIES: Final = 200
_MAX_UNCOMPRESSED_BYTES: Final = 10 * 1024 * 1024
# Conta todas as partes do arquivo. Uma planilha cheia, com 2 mil linhas, usa cerca de 100 mil.
_MAX_XML_ELEMENTS: Final = 300_000
_MAX_ROWS: Final = 2000
_MAX_COLUMNS: Final = 50
# O teto do próprio Excel. Um texto compartilhado ocupa espaço uma vez no arquivo e se repete em muitas células.
_MAX_CELL_LENGTH: Final = 32_767
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")
_DIGITS: Final = re.compile(r"\D+")
_SMALL_INT: Final = re.compile(r"\d{1,9}", re.ASCII)
_PHONE_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(Phone)
_INVITE_CODE_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(InviteCode)

_HEADER_ALIASES: Final[dict[str, str]] = {
    "familia": "family_label",
    "grupo": "group_name",
    "prioridade": "priority",
    "prioridade14": "priority",
    "lista": "list_status",
    "listaconvidadoespera": "list_status",
    "vagastotais": "max_slots",
    "vagas": "max_slots",
    "nomeconvidado": "full_name",
    "nome": "full_name",
    "chefe": "is_head",
    "chefesn": "is_head",
    "faixaetaria": "age_bracket",
    "faixaetariaadultocriancabebe": "age_bracket",
    "telefone": "phone",
    "whatsapp": "phone",
    "notasinternas": "internal_notes",
    "notas": "internal_notes",
    "codigoconvite": "invite_code",
}
_REQUIRED_COLUMNS: Final = frozenset({"family_label", "full_name"})
_LIST_STATUS_MAP: Final[dict[str, GuestListStatus]] = {
    "convidado": GuestListStatus.INVITED,
    "convidados": GuestListStatus.INVITED,
    "invited": GuestListStatus.INVITED,
    "espera": GuestListStatus.WAITLIST,
    "listadeespera": GuestListStatus.WAITLIST,
    "waitlist": GuestListStatus.WAITLIST,
    "arquivado": GuestListStatus.ARCHIVED,
    "archived": GuestListStatus.ARCHIVED,
}
_AGE_MAP: Final[dict[str, AgeBracket]] = {
    "adulto": AgeBracket.ADULT,
    "adult": AgeBracket.ADULT,
    "crianca": AgeBracket.CHILD,
    "child": AgeBracket.CHILD,
    "bebe": AgeBracket.BABY,
    "baby": AgeBracket.BABY,
}
_TRUTHY: Final = frozenset({"s", "sim", "y", "yes", "1", "true"})
_FALSY: Final = frozenset({"", "n", "nao", "no", "0", "false"})
_STATUS_EXPORT_PT: Final[dict[str, str]] = {
    "invited": "convidado",
    "waitlist": "espera",
    "archived": "arquivado",
}
_AGE_EXPORT_PT: Final[dict[AgeBracket, str]] = {
    AgeBracket.ADULT: "adulto",
    AgeBracket.CHILD: "crianca",
    AgeBracket.BABY: "bebe",
}
_RSVP_EXPORT_PT: Final[dict[str, str]] = {
    "pending": "pendente",
    "confirmed": "confirmado",
    "declined": "recusado",
}


# O número que a pessoa vê no Excel, contando as linhas em branco, e as células da linha.
type _NumberedRow = tuple[int, list[str]]


class GuestSpreadsheetCodec:
    def build_template(self) -> bytes:
        rows: list[list[object]] = [
            list(TEMPLATE_COLUMNS),
            [
                "Família Silva",
                "Família Noivo",
                1,
                "convidado",
                3,
                "Carlos Silva",
                "S",
                "adulto",
                "21999990001",
                "Exemplo de chefe",
            ],
            [
                "Família Silva",
                "Família Noivo",
                1,
                "convidado",
                3,
                "Lucas Silva",
                "N",
                "crianca",
                "",
                "",
            ],
        ]
        return _write_xlsx(rows)

    def parse(
        self, payload: bytes, *, filename: str | None = None
    ) -> tuple[tuple[SpreadsheetGuestRow, ...], tuple[ImportRowError, ...]]:
        if not payload:
            raise InvalidSpreadsheetError
        raw_rows = _read_xlsx(payload) if _is_xlsx(payload, filename) else _read_csv(payload)
        if not raw_rows:
            raise InvalidSpreadsheetError
        header_map = _map_headers(raw_rows[0][1])
        if not (set(header_map.values()) >= _REQUIRED_COLUMNS):
            raise InvalidSpreadsheetError
        return _parse_data_rows(raw_rows[1:], header_map)

    def export(self, families: Sequence[GuestFamily], *, fmt: ExportFormat) -> bytes:
        rows = _build_export_rows(families)
        if fmt is ExportFormat.CSV:
            return _write_csv(rows)
        return _write_xlsx(rows)


def _is_xlsx(payload: bytes, filename: str | None) -> bool:
    if payload.startswith(b"PK\x03\x04"):
        return True
    return bool(filename and filename.lower().endswith(".xlsx"))


def _validate_xlsx_zip(payload: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            infos = archive.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise InvalidSpreadsheetError
            total = 0
            elements = 0
            for info in infos:
                total += info.file_size
                if total > _MAX_UNCOMPRESSED_BYTES:
                    raise InvalidSpreadsheetError
                try:
                    with archive.open(info) as part:
                        elements += _count_elements(part, limit=_MAX_XML_ELEMENTS - elements)
                except ParseError:
                    # Imagens caem aqui. Ler todas as partes impede que XML com outra extensão escape da contagem.
                    if info.filename.lower().endswith((".xml", ".rels")):
                        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        DefusedXmlException,
        ParseError,
        KeyError,
        ValueError,
        OSError,
        # Parte com senha.
        RuntimeError,
    ) as exc:
        raise InvalidSpreadsheetError from exc


def _count_elements(part: IO[bytes], *, limit: int) -> int:
    """Lê em fluxo e descarta: a árvore inteira ocuparia muitas vezes o tamanho do arquivo."""
    count = 0
    open_elements: list[Element] = []
    events = cast("Iterator[tuple[str, Element]]", DefusedET.iterparse(part, events=("start", "end")))
    for event, element in events:
        if event == "start":
            count += 1
            if count > limit:
                raise InvalidSpreadsheetError
            open_elements.append(element)
            continue
        _ = open_elements.pop()
        if open_elements:
            open_elements[-1].remove(element)
    return count


def _read_xlsx(payload: bytes) -> list[_NumberedRow]:
    _validate_xlsx_zip(payload)
    try:
        workbook = load_workbook(BytesIO(payload), read_only=True, data_only=True)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error, DefusedXmlException, ParseError) as exc:
        raise InvalidSpreadsheetError from exc
    try:
        sheet = workbook.active
        if sheet is None:
            raise InvalidSpreadsheetError
        # Uma linha além do teto, para recusar a planilha em vez de cortar o fim em silêncio.
        result = _collect_rows(sheet.iter_rows(max_row=_MAX_ROWS + 2, max_col=_MAX_COLUMNS, values_only=True))
    except (OSError, ValueError, KeyError, DefusedXmlException, ParseError) as exc:
        raise InvalidSpreadsheetError from exc
    else:
        return result
    finally:
        workbook.close()


def _collect_rows(rows: Iterator[Sequence[object]]) -> list[_NumberedRow]:
    result: list[_NumberedRow] = []
    length = 0
    for idx, row in enumerate(rows):
        cells = [_cell_to_text(cell) for cell in row]
        length += sum(map(len, cells))
        if idx > _MAX_ROWS or length > _MAX_UNCOMPRESSED_BYTES:
            raise InvalidSpreadsheetError
        if any(cells):
            result.append((idx + 1, cells))
    return result


def _read_csv(payload: bytes) -> list[_NumberedRow]:
    if b"\x00" in payload:
        raise InvalidSpreadsheetError
    text = _decode_csv(payload)
    sample = text[:4096]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter)
    result: list[_NumberedRow] = []
    try:
        for idx, row in enumerate(reader):
            if idx > _MAX_ROWS:
                raise InvalidSpreadsheetError
            cells = [cell.strip() for cell in row]
            if any(cells):
                result.append((idx + 1, cells))
    except csv.Error as exc:
        raise InvalidSpreadsheetError from exc
    return result


def _decode_csv(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InvalidSpreadsheetError


def _cell_to_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "S" if value else "N"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value)
    if len(text) > _MAX_CELL_LENGTH:
        raise InvalidSpreadsheetError
    return text.strip()


def _slug_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", ascii_only.lower())


def _map_headers(header_row: Sequence[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for index, title in enumerate(header_row):
        canonical = _HEADER_ALIASES.get(_slug_key(title))
        if canonical is not None:
            mapping[index] = canonical
    return mapping


def _parse_data_rows(
    data_rows: Sequence[_NumberedRow], header_map: dict[int, str]
) -> tuple[tuple[SpreadsheetGuestRow, ...], tuple[ImportRowError, ...]]:
    parsed: list[SpreadsheetGuestRow] = []
    errors: list[ImportRowError] = []
    for number, raw in data_rows:
        fields = {name: (raw[idx].strip() if idx < len(raw) else "") for idx, name in header_map.items()}
        row, row_errors = _parse_single_row(number, fields)
        if row is not None:
            parsed.append(row)
        errors.extend(row_errors)
    return tuple(parsed), tuple(errors)


def _parse_single_row(
    row_number: int, fields: dict[str, str]
) -> tuple[SpreadsheetGuestRow | None, list[ImportRowError]]:
    errors: list[ImportRowError] = []
    family_label = " ".join(fields.get("family_label", "").split())
    full_name = " ".join(fields.get("full_name", "").split())
    if not family_label:
        errors.append(ImportRowError(row=row_number, field="Familia", message="Informe o nome da família."))
    if not full_name:
        errors.append(ImportRowError(row=row_number, field="Nome_Convidado", message="Informe o nome do convidado."))

    priority, max_slots, list_status, age_bracket, is_head, phone = _extract_typed_fields(row_number, fields, errors)
    invite_code = _parse_invite_code(row_number, fields.get("invite_code", ""), errors)
    if errors or max_slots is None or is_head is None:
        return None, errors

    group_name = " ".join(fields.get("group_name", "").split()) or None
    notes = " ".join(fields.get("internal_notes", "").split()) or None
    try:
        model = SpreadsheetGuestRow(
            row_number=row_number,
            invite_code=invite_code,
            family_label=family_label,
            group_name=group_name,
            priority=priority,
            list_status=list_status,
            max_slots=max_slots,
            full_name=full_name,
            is_head=is_head,
            age_bracket=age_bracket,
            phone=phone,
            internal_notes=notes,
        )
    except ValidationError:
        return None, [
            ImportRowError(row=row_number, field="linha", message="Um dos campos ultrapassa o tamanho máximo.")
        ]
    return model, []


def _extract_typed_fields(
    row_number: int, fields: dict[str, str], errors: list[ImportRowError]
) -> tuple[int | None, int | None, GuestListStatus | None, AgeBracket | None, bool | None, str | None]:
    priority = _parse_int(fields.get("priority", ""), low=1, high=4)
    if priority is None and fields.get("priority"):
        errors.append(ImportRowError(row=row_number, field="Prioridade (1-4)", message="Use um número de 1 a 4."))
    max_slots = _parse_int(fields.get("max_slots", "") or "1", low=1, high=MAX_FAMILY_SLOTS)
    if max_slots is None:
        errors.append(
            ImportRowError(row=row_number, field="Vagas_Totais", message=f"Use um número de 1 a {MAX_FAMILY_SLOTS}.")
        )
    list_status = _LIST_STATUS_MAP.get(_slug_key(fields.get("list_status", "")))
    if list_status is None and fields.get("list_status"):
        errors.append(
            ImportRowError(
                row=row_number, field="Lista (convidado/espera)", message="Use 'convidado', 'espera' ou 'arquivado'."
            )
        )
    age_bracket = _AGE_MAP.get(_slug_key(fields.get("age_bracket", "")))
    if age_bracket is None and fields.get("age_bracket"):
        errors.append(
            ImportRowError(
                row=row_number,
                field="Faixa_Etaria (adulto/crianca/bebe)",
                message="Use 'adulto', 'crianca' ou 'bebe'.",
            )
        )
    is_head = _parse_bool(fields.get("is_head", ""))
    if is_head is None:
        errors.append(ImportRowError(row=row_number, field="Chefe (S/N)", message="Use S ou N."))
    # Sem faixa informada, quem é novo entra como adulto.
    may_be_adult = age_bracket is AgeBracket.ADULT or not fields.get("age_bracket")
    phone, phone_error = _parse_phone(fields.get("phone", ""), required=may_be_adult)
    if phone_error is not None:
        errors.append(ImportRowError(row=row_number, field="Telefone", message=phone_error))
    return priority, max_slots, list_status, age_bracket, is_head, phone


def _parse_int(raw: str, *, low: int, high: int) -> int | None:
    if not _SMALL_INT.fullmatch(raw):
        return None
    value = int(raw)
    return value if low <= value <= high else None


def _parse_invite_code(row_number: int, raw: str, errors: list[ImportRowError]) -> str | None:
    if not raw:
        return None
    try:
        return _INVITE_CODE_ADAPTER.validate_python(raw)
    except ValidationError:
        message = "Código inválido. Copie os 8 caracteres da exportação ou deixe a célula vazia."
        errors.append(ImportRowError(row=row_number, field="Codigo_Convite", message=message))
        return None


def _parse_bool(raw: str) -> bool | None:
    key = _slug_key(raw)
    if key in _TRUTHY:
        return True
    if key in _FALSY:
        return False
    return None


def _parse_phone(raw: str, *, required: bool) -> tuple[str | None, str | None]:
    digits = _DIGITS.sub("", raw)
    if digits.startswith("55") and len(digits) in {12, 13}:
        digits = digits[2:]
    if not digits:
        if required:
            return None, "Telefone obrigatório para convidados adultos (DDD + número)."
        return None, None
    try:
        return _PHONE_ADAPTER.validate_python(digits), None
    except ValidationError:
        return None, "Telefone inválido. Informe DDD e número com 10 ou 11 dígitos."


def _safe_cell(value: str) -> str:
    if value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _build_export_rows(families: Sequence[GuestFamily]) -> list[list[str]]:
    rows: list[list[str]] = [list(EXPORT_COLUMNS)]
    for family in families:
        status_pt = _STATUS_EXPORT_PT[family.list_status.value]
        if not family.members:
            rows.append(
                [
                    _safe_cell(family.label),
                    _safe_cell(family.group_name),
                    str(family.priority),
                    status_pt,
                    str(family.max_slots),
                    "",
                    "N",
                    "",
                    "",
                    _safe_cell(family.internal_notes or ""),
                    family.invite_code,
                    "",
                    "",
                ]
            )
            continue
        rows.extend(
            [
                _safe_cell(family.label),
                _safe_cell(family.group_name),
                str(family.priority),
                status_pt,
                str(family.max_slots),
                _safe_cell(member.full_name),
                "S" if member.is_head else "N",
                _AGE_EXPORT_PT[member.age_bracket],
                member.phone or "",
                _safe_cell(family.internal_notes or ""),
                family.invite_code,
                _RSVP_EXPORT_PT[member.rsvp_status.value],
                _safe_cell(member.dietary_restrictions or ""),
            ]
            for member in family.members
        )
    return rows


def _write_csv(rows: Sequence[Sequence[str]]) -> bytes:
    buffer = StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def _write_xlsx(rows: Sequence[Sequence[object]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    if not isinstance(sheet, Worksheet):  # pragma: no cover
        raise InvalidSpreadsheetError
    sheet.title = "Convidados"
    for row in rows:
        _ = sheet.append(list(row))
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
