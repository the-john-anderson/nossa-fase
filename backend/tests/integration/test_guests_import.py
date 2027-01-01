"""A importação nunca troca uma pessoa por outra nem muda o que a planilha não informou."""

import asyncio
import threading
from typing import TYPE_CHECKING, override

import pytest

from app.application.guests import GuestService
from app.domain.errors import InvalidInputError
from app.domain.guests import (
    AgeBracket,
    CreateGuestFamily,
    CreateGuestMember,
    ExportFormat,
    GuestListStatus,
    ImportCommitResult,
)
from app.infra.db.guests import PostgresGuestRepository
from app.infra.spreadsheets import GuestSpreadsheetCodec

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.domain.guests import GuestFamily, GuestMember, ImportRowError, SpreadsheetGuestRow
    from tests.conftest import World

pytestmark = pytest.mark.anyio

ANA_PHONE = "21999990001"
BETO_PHONE = "21999990002"


def _sheet(header: str, *lines: str) -> bytes:
    return "\n".join((header, *lines)).encode()


def _person(name: str, phone: str | None = None, *, head: bool = False) -> CreateGuestMember:
    age = AgeBracket.CHILD if phone is None else AgeBracket.ADULT
    return CreateGuestMember(full_name=name, phone=phone, age_bracket=age, is_head=head)


async def _family(
    world: World,
    label: str,
    *members: CreateGuestMember,
    status: GuestListStatus = GuestListStatus.INVITED,
    priority: int = 1,
) -> GuestFamily:
    return await world.guests.create_family(
        CreateGuestFamily(
            label=label,
            list_status=status,
            priority=priority,
            group_name="Trabalho",
            max_slots=max(1, len(members)),
            members=members,
        )
    )


async def _import(world: World, payload: bytes) -> ImportCommitResult:
    """Importa e confere que a prévia prometeu exatamente o que foi gravado."""
    preview = await world.guests.preview_import(payload)
    assert preview.errors == ()
    result = await world.guests.commit_import(payload)
    assert preview.model_dump(exclude={"errors"}) == result.model_dump()
    return result


async def _families(world: World) -> tuple[GuestFamily, ...]:
    families, _, _ = await world.guests.list_families()
    return families


async def _by_name(world: World) -> dict[str, GuestMember]:
    return {member.full_name: member for family in await _families(world) for member in family.members}


async def test_mother_and_child_sharing_a_phone_stay_two_people(world: World) -> None:
    payload = _sheet(
        "Familia;Nome;Chefe;Faixa_Etaria;Telefone",
        f"Silva;Ana;S;adulto;{ANA_PHONE}",
        f"Silva;Pedro;N;crianca;{ANA_PHONE}",
    )
    first = await _import(world, payload)
    assert (first.new_members, first.updated_members) == (2, 0)
    before = await _by_name(world)
    assert before["Ana"].is_head
    assert before["Pedro"].age_bracket is AgeBracket.CHILD

    again = await _import(world, payload)
    assert (again.new_members, again.updated_members) == (0, 2)
    after = await _by_name(world)
    assert {name: member.id for name, member in after.items()} == {name: member.id for name, member in before.items()}


async def test_a_child_with_the_phone_of_someone_already_saved_is_a_new_person(world: World) -> None:
    family = await _family(world, "Silva", _person("Ana", ANA_PHONE, head=True))
    _ = await _import(world, _sheet("Familia;Nome;Faixa_Etaria;Telefone", f"Silva;Pedro;crianca;{ANA_PHONE}"))
    people = await _by_name(world)
    assert people.keys() == {"Ana", "Pedro"}
    assert people["Ana"].id == family.members[0].id


@pytest.mark.parametrize("age", ["", "adulto"])
async def test_a_partner_sharing_the_phone_never_takes_the_place_of_someone(world: World, age: str) -> None:
    family = await _family(world, "Silva", _person("Ana", ANA_PHONE, head=True))
    _ = await _import(world, _sheet("Familia;Nome;Faixa_Etaria;Telefone", f"Silva;Beto;{age};{ANA_PHONE}"))
    people = await _by_name(world)
    assert people.keys() == {"Ana", "Beto"}
    assert people["Ana"].id == family.members[0].id
    assert people["Ana"].is_head


async def test_the_phone_still_finds_a_guest_whose_name_was_corrected(world: World) -> None:
    family = await _family(world, "Silva", _person("Ana", ANA_PHONE, head=True))
    result = await _import(world, _sheet("Familia;Nome;Telefone", f"Silva;Ana Maria;{ANA_PHONE}"))
    assert result.updated_members == 1
    people = await _by_name(world)
    assert people.keys() == {"Ana Maria"}
    assert people["Ana Maria"].id == family.members[0].id


@pytest.mark.parametrize("status", [GuestListStatus.WAITLIST, GuestListStatus.ARCHIVED])
async def test_columns_left_out_change_nothing(world: World, status: GuestListStatus) -> None:
    before = await _family(
        world, "Silva", _person("Ana", ANA_PHONE, head=True), _person("Pedro"), status=status, priority=4
    )
    _ = await _import(world, _sheet("Familia;Nome;Telefone", f"Silva;Ana;{BETO_PHONE}", f"Silva;Pedro;{BETO_PHONE}"))
    (after,) = await _families(world)
    assert (after.list_status, after.priority, after.group_name) == (status, 4, "Trabalho")
    assert after.promoted_at is None
    people = await _by_name(world)
    assert people["Ana"].is_head
    assert people["Ana"].phone == BETO_PHONE
    assert people["Pedro"].age_bracket is AgeBracket.CHILD
    assert after.id == before.id


async def test_a_new_family_gets_the_defaults(world: World) -> None:
    _ = await _import(world, _sheet("Familia;Nome;Telefone", f"Silva;Ana;{ANA_PHONE}"))
    (family,) = await _families(world)
    assert (family.list_status, family.priority, family.group_name) == (GuestListStatus.INVITED, 2, "Geral")
    assert family.members[0].age_bracket is AgeBracket.ADULT


async def test_leaving_the_waitlist_through_the_spreadsheet_records_when(world: World) -> None:
    _ = await _family(world, "Silva", _person("Ana", ANA_PHONE), status=GuestListStatus.WAITLIST)
    _ = await _import(world, _sheet("Familia;Nome;Telefone;Lista", f"Silva;Ana;{ANA_PHONE};convidado"))
    (family,) = await _families(world)
    assert family.list_status is GuestListStatus.INVITED
    assert family.promoted_at is not None


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_the_spreadsheet_can_replace_the_head(world: World, order: tuple[int, int]) -> None:
    _ = await _family(world, "Silva", _person("Ana", ANA_PHONE, head=True), _person("Beto", BETO_PHONE))
    lines = (f"Silva;Ana;N;{ANA_PHONE}", f"Silva;Beto;S;{BETO_PHONE}")
    _ = await _import(world, _sheet("Familia;Nome;Chefe;Telefone", *(lines[index] for index in order)))
    people = await _by_name(world)
    assert (people["Ana"].is_head, people["Beto"].is_head) == (False, True)


async def test_a_family_never_loses_its_head_or_gets_two(world: World) -> None:
    _ = await _family(world, "Silva", _person("Ana", ANA_PHONE, head=True), _person("Beto", BETO_PHONE))
    header = "Familia;Nome;Chefe;Telefone"
    for ana, beto in (("N", "N"), ("S", "S")):
        _ = await _import(world, _sheet(header, f"Silva;Beto;{beto};{BETO_PHONE}", f"Silva;Ana;{ana};{ANA_PHONE}"))
        people = await _by_name(world)
        assert (people["Ana"].is_head, people["Beto"].is_head) == (True, False)


async def test_reimporting_the_export_keeps_families_with_the_same_name_apart(world: World) -> None:
    _ = await _family(world, "Família Silva", _person("Ana", ANA_PHONE, head=True), _person("Pedro"))
    _ = await _family(world, "Família Silva", _person("Carlos", BETO_PHONE, head=True))
    before = await _families(world)
    for fmt in ExportFormat:
        result = await _import(world, await world.guests.export_guests(fmt=fmt))
        assert (result.new_families, result.updated_families) == (0, 2)
        assert (result.new_members, result.updated_members) == (0, 3)
    after = await _families(world)
    assert {(family.id, family.max_slots, member.id) for family in after for member in family.members} == {
        (family.id, family.max_slots, member.id) for family in before for member in family.members
    }


async def test_an_ambiguous_name_or_unknown_code_is_refused_and_saves_nothing(world: World) -> None:
    for name, phone in (("Ana", ANA_PHONE), ("Carlos", BETO_PHONE)):
        _ = await _family(world, "Família Silva", _person(name, phone))
    payload = _sheet(
        "Familia;Nome;Telefone;Codigo_Convite",
        f"Família Nova;Nina;{ANA_PHONE};",
        f"familia silva;Ana;{ANA_PHONE};",
        f"Família Silva;Ana;{ANA_PHONE};ZZZZZZZZ",
    )
    preview = await world.guests.preview_import(payload)
    assert [(error.row, error.field) for error in preview.errors] == [(3, "Familia"), (4, "Codigo_Convite")]
    assert (preview.rows_checked, preview.new_families, preview.updated_families) == (3, 1, 0)
    with pytest.raises(InvalidInputError) as caught:
        _ = await world.guests.commit_import(payload)
    assert [error.field for error in caught.value.errors] == ["linha 3.Familia", "linha 4.Codigo_Convite"]
    assert len(await _families(world)) == 2


class _WatchedCodec(GuestSpreadsheetCodec):
    """Anota em que thread a planilha é tratada e quantas correm ao mesmo tempo."""

    def __init__(self) -> None:
        self.threads: set[int] = set()
        self.most_at_once: int = 0
        self._running: int = 0
        self._pause: threading.Event = threading.Event()

    @override
    def parse(
        self, payload: bytes, *, filename: str | None = None
    ) -> tuple[tuple[SpreadsheetGuestRow, ...], tuple[ImportRowError, ...]]:
        self._enter()
        try:
            return super().parse(payload, filename=filename)
        finally:
            self._running -= 1

    @override
    def export(self, families: Sequence[GuestFamily], *, fmt: ExportFormat) -> bytes:
        self._enter()
        try:
            return super().export(families, fmt=fmt)
        finally:
            self._running -= 1

    def _enter(self) -> None:
        self.threads.add(threading.get_ident())
        self._running += 1
        self.most_at_once = max(self.most_at_once, self._running)
        _ = self._pause.wait(0.05)


async def test_spreadsheets_run_one_at_a_time_outside_the_event_loop(world: World) -> None:
    codec = _WatchedCodec()
    service = GuestService(PostgresGuestRepository(world.database), codec)
    payload = _sheet("Familia;Nome;Telefone", f"Silva;Ana;{ANA_PHONE}")
    _ = await asyncio.gather(
        *(service.preview_import(payload) for _ in range(3)),
        *(service.export_guests(fmt=fmt) for fmt in ExportFormat),
    )
    assert threading.get_ident() not in codec.threads
    assert codec.most_at_once == 1
