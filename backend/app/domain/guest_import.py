"""Regras da importação de planilhas: a qual família e a qual pessoa cada linha se refere.

A prévia e a gravação usam estas mesmas funções, para a prévia nunca prometer outra coisa.
"""

from typing import TYPE_CHECKING, Final, NamedTuple
from uuid import uuid7

from app.domain.errors import FieldError, InvalidInputError
from app.domain.guests import (
    MAX_FAMILY_SLOTS,
    AgeBracket,
    GuestFamily,
    GuestMemberId,
    ImportRowError,
    SpreadsheetGuestRow,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

_MAX_REPORTED_ERRORS: Final = 20
_FOLDED: Final = str.maketrans("áàâãäåéèêëíìîïóòôõöúùûüçñý", "aaaaaaeeeeiiiiooooouuuucny")


class ImportGroup(NamedTuple):
    """Linhas de uma família. `family` é `None` quando ela ainda não existe."""

    family: GuestFamily | None
    rows: list[SpreadsheetGuestRow]


class PlannedMember(NamedTuple):
    row: SpreadsheetGuestRow
    member_id: GuestMemberId
    is_new: bool
    becomes_head: bool


class _Known(NamedTuple):
    id: GuestMemberId
    name_key: str
    phone: str | None
    age_bracket: AgeBracket | None


def group_import_rows(
    families: Sequence[GuestFamily], rows: Sequence[SpreadsheetGuestRow]
) -> tuple[tuple[ImportGroup, ...], tuple[ImportRowError, ...]]:
    """O código do convite decide a família. Sem ele vale o nome, desde que só uma família o use."""
    by_code = {family.invite_code: family for family in families}
    by_label: dict[str, list[GuestFamily]] = {}
    for family in families:
        by_label.setdefault(_fold_key(family.label), []).append(family)

    groups: dict[str, ImportGroup] = {}
    errors: list[ImportRowError] = []
    for row in rows:
        label_key = _fold_key(row.family_label)
        if row.invite_code is not None:
            family = by_code.get(row.invite_code)
            if family is None:
                message = "Nenhuma família tem este código. Corrija-o ou deixe a célula vazia para usar o nome."
                errors.append(ImportRowError(row=row.row_number, field="Codigo_Convite", message=message))
                continue
        else:
            namesakes = by_label.get(label_key, [])
            if len(namesakes) > 1:
                message = "Há mais de uma família com este nome. Informe o Codigo_Convite, que vem na exportação."
                errors.append(ImportRowError(row=row.row_number, field="Familia", message=message))
                continue
            family = namesakes[0] if namesakes else None
        key = f"nova:{label_key}" if family is None else str(family.id)
        groups.setdefault(key, ImportGroup(family, [])).rows.append(row)
    return tuple(groups.values()), tuple(errors)


def plan_import_members(family: GuestFamily | None, rows: Sequence[SpreadsheetGuestRow]) -> tuple[PlannedMember, ...]:
    members = family.members if family else ()
    known = [_Known(m.id, _fold_key(m.full_name), m.phone, m.age_bracket) for m in members]
    sheet_names = {_fold_key(row.full_name) for row in rows}
    matched: set[GuestMemberId] = set()
    found: list[tuple[SpreadsheetGuestRow, GuestMemberId, bool]] = []
    for row in rows:
        member = _find_member(row, known, matched, sheet_names)
        is_new = member is None
        if member is None:
            if len(known) >= MAX_FAMILY_SLOTS:
                continue
            member = _Known(GuestMemberId(uuid7()), _fold_key(row.full_name), row.phone, row.age_bracket)
            known.append(member)
        matched.add(member.id)
        found.append((row, member.id, is_new))

    # Só um "S" troca o chefe. Se o atual também está marcado, ele fica; sem nenhum "S", nada muda.
    marked = [member_id for row, member_id, _ in found if row.is_head]
    current_head = next((member.id for member in members if member.is_head), None)
    new_head = marked[0] if marked and current_head not in marked else None
    return tuple(PlannedMember(row, member_id, is_new, member_id == new_head) for row, member_id, is_new in found)


def import_rejection(errors: Sequence[ImportRowError]) -> InvalidInputError:
    return InvalidInputError(
        errors=tuple(FieldError(f"linha {err.row}.{err.field}", err.message) for err in errors[:_MAX_REPORTED_ERRORS])
    )


def _find_member(
    row: SpreadsheetGuestRow, known: Sequence[_Known], matched: set[GuestMemberId], sheet_names: set[str]
) -> _Known | None:
    name_key = _fold_key(row.full_name)
    namesakes = [member for member in known if member.name_key == name_key]
    if namesakes:
        return min(namesakes, key=lambda member: (member.phone != row.phone, member.id in matched))
    if row.phone is None:
        return None
    # O telefone só serve para corrigir um nome. Mãe e filho, ou um casal, podem dividir o mesmo número: outro primeiro
    # nome é outra pessoa.
    renamed = [
        member
        for member in known
        if member.phone == row.phone
        and member.name_key not in sheet_names
        and member.id not in matched
        and row.age_bracket in {None, member.age_bracket}
        and member.name_key.split()[:1] == name_key.split()[:1]
    ]
    return renamed[0] if len(renamed) == 1 else None


def _fold_key(value: str) -> str:
    return " ".join(value.lower().translate(_FOLDED).split())
