"""Casos de uso da gestão de convidados, lista de espera, rodadas e planilhas."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid7

from app.domain.errors import FieldError, InvalidInputError, NotFoundError
from app.domain.guest_import import ImportGroup, group_import_rows, import_rejection, plan_import_members
from app.domain.guests import (
    CreateGuestFamily,
    CreateGuestMember,
    CreateRsvpRound,
    EventSettings,
    ExportFormat,
    GuestFamily,
    GuestFamilyId,
    GuestListStatus,
    GuestMember,
    GuestMemberId,
    GuestSummary,
    ImportCommitResult,
    ImportPreview,
    ImportRowError,
    NewFamilyCredentials,
    PromoteBuyer,
    RsvpRound,
    RsvpRoundId,
    RsvpStatus,
    SpreadsheetGuestRow,
    UpdateEventSettings,
    UpdateGuestFamily,
    UpdateGuestMember,
    compute_guest_summary,
    generate_invite_code,
    generate_qr_token,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.domain.models import Buyer, BuyerId
    from app.domain.ports import GuestRepository, SpreadsheetCodec

logger = logging.getLogger(__name__)


class GuestService:
    def __init__(self, guests: GuestRepository, spreadsheets: SpreadsheetCodec) -> None:
        self._guests: GuestRepository = guests
        self._spreadsheets: SpreadsheetCodec = spreadsheets
        # Planilha ocupa CPU e memória: uma por vez, e fora do event loop, que também atende os pagamentos.
        self._spreadsheet_turn: asyncio.Lock = asyncio.Lock()

    async def get_settings(self) -> EventSettings:
        return await self._guests.get_settings()

    async def update_settings(self, changes: UpdateEventSettings) -> EventSettings:
        updated = await self._guests.update_settings(changes, at=datetime.now(UTC))
        logger.info("event_settings_updated", extra={"target_capacity": updated.target_capacity})
        return updated

    async def list_rounds(self) -> tuple[RsvpRound, ...]:
        return await self._guests.list_rounds()

    async def create_round(self, command: CreateRsvpRound) -> RsvpRound:
        created = await self._guests.create_round(RsvpRoundId(uuid7()), command, at=datetime.now(UTC))
        logger.info("rsvp_round_created", extra={"round_id": str(created.id), "is_active": created.is_active})
        return created

    async def activate_round(self, round_id: RsvpRoundId) -> RsvpRound:
        activated = await self._guests.activate_round(round_id)
        if activated is None:
            raise NotFoundError
        logger.info("rsvp_round_activated", extra={"round_id": str(activated.id)})
        return activated

    async def summary(self) -> GuestSummary:
        settings = await self._guests.get_settings()
        active_round = await self._guests.get_active_round()
        families = await self._guests.list_families()
        return compute_guest_summary(families, settings=settings, active_round=active_round)

    async def list_families(
        self,
        *,
        list_status: GuestListStatus | None = None,
        group_name: str | None = None,
        priority: int | None = None,
        query: str | None = None,
        rsvp_status: RsvpStatus | None = None,
        needs_reconfirmation: bool = False,
    ) -> tuple[tuple[GuestFamily, ...], RsvpRound, EventSettings]:
        settings = await self._guests.get_settings()
        active_round = await self._guests.get_active_round()
        families = await self._guests.list_families(
            list_status=list_status, group_name=group_name, priority=priority, query=query
        )
        if rsvp_status is not None or needs_reconfirmation:
            families = tuple(
                family
                for family in families
                if _family_matches_rsvp(
                    family,
                    rsvp_status=rsvp_status,
                    needs_reconfirmation=needs_reconfirmation,
                    active_round_id=active_round.id,
                )
            )
        return families, active_round, settings

    async def create_family(self, command: CreateGuestFamily) -> GuestFamily:
        family = await self._guests.create_family(
            GuestFamilyId(uuid7()),
            command,
            invite_code=generate_invite_code(),
            qr_token=generate_qr_token(),
            at=datetime.now(UTC),
        )
        logger.info(
            "guest_family_created",
            extra={"family_id": str(family.id), "list_status": family.list_status.value},
        )
        return family

    async def update_family(self, family_id: GuestFamilyId, changes: UpdateGuestFamily) -> GuestFamily:
        updated = await self._guests.update_family(family_id, changes, at=datetime.now(UTC))
        if updated is None:
            raise NotFoundError
        logger.info(
            "guest_family_updated",
            extra={"family_id": str(updated.id), "list_status": updated.list_status.value},
        )
        return updated

    async def promote_family(self, family_id: GuestFamilyId) -> GuestFamily:
        promoted = await self._guests.promote_family(family_id, at=datetime.now(UTC))
        if promoted is None:
            raise NotFoundError
        logger.info("guest_family_promoted", extra={"family_id": str(promoted.id)})
        return promoted

    async def delete_family(self, family_id: GuestFamilyId) -> None:
        if not await self._guests.delete_family(family_id):
            raise NotFoundError
        logger.info("guest_family_deleted", extra={"family_id": str(family_id)})

    async def add_member(self, family_id: GuestFamilyId, command: CreateGuestMember) -> GuestMember:
        created = await self._guests.add_member(family_id, GuestMemberId(uuid7()), command, at=datetime.now(UTC))
        if created is None:
            raise NotFoundError
        logger.info("guest_member_added", extra={"family_id": str(family_id), "member_id": str(created.id)})
        return created

    async def update_member(self, member_id: GuestMemberId, changes: UpdateGuestMember) -> GuestMember:
        updated = await self._guests.update_member(member_id, changes, at=datetime.now(UTC))
        if updated is None:
            raise NotFoundError
        logger.info(
            "guest_member_updated",
            extra={"member_id": str(updated.id), "rsvp_status": updated.rsvp_status.value},
        )
        return updated

    async def delete_member(self, member_id: GuestMemberId) -> None:
        if not await self._guests.delete_member(member_id):
            raise NotFoundError
        logger.info("guest_member_deleted", extra={"member_id": str(member_id)})

    async def promote_buyer(self, buyer_id: BuyerId, command: PromoteBuyer) -> tuple[Buyer, GuestFamily]:
        credentials = NewFamilyCredentials(
            family_id=GuestFamilyId(uuid7()),
            member_id=GuestMemberId(uuid7()),
            invite_code=generate_invite_code(),
            qr_token=generate_qr_token(),
        )
        promoted = await self._guests.promote_buyer(buyer_id, credentials, command, at=datetime.now(UTC))
        if promoted is None:
            raise NotFoundError
        buyer, family = promoted
        logger.info(
            "buyer_promoted_to_family",
            extra={"buyer_id": str(buyer.id), "family_id": str(family.id), "list_status": family.list_status.value},
        )
        return buyer, family

    def build_template(self) -> bytes:
        return self._spreadsheets.build_template()

    async def preview_import(self, payload: bytes, *, filename: str | None = None) -> ImportPreview:
        rows, errors = await self._parse(payload, filename)
        groups, family_errors = group_import_rows(await self._guests.list_families(), rows)
        new_families, updated_families, new_members, updated_members = _simulate_import(groups)
        return ImportPreview(
            rows_checked=len(rows) + len({err.row for err in errors}),
            new_families=new_families,
            updated_families=updated_families,
            new_members=new_members,
            updated_members=updated_members,
            errors=(*errors, *family_errors),
        )

    async def commit_import(self, payload: bytes, *, filename: str | None = None) -> ImportCommitResult:
        rows, errors = await self._parse(payload, filename)
        if errors:
            raise import_rejection(errors)
        if not rows:
            raise InvalidInputError(errors=(FieldError("arquivo", "A planilha não possui convidados para importar."),))
        new_f, upd_f, new_m, upd_m = await self._guests.upsert_imported_rows(rows, at=datetime.now(UTC))
        logger.info(
            "guests_imported",
            extra={
                "new_families": new_f,
                "updated_families": upd_f,
                "new_members": new_m,
                "updated_members": upd_m,
            },
        )
        return ImportCommitResult(
            rows_checked=len(rows),
            new_families=new_f,
            updated_families=upd_f,
            new_members=new_m,
            updated_members=upd_m,
        )

    async def export_guests(
        self,
        *,
        fmt: ExportFormat,
        list_status: GuestListStatus | None = None,
        group_name: str | None = None,
    ) -> bytes:
        families = await self._guests.list_families(list_status=list_status, group_name=group_name)
        async with self._spreadsheet_turn:
            return await asyncio.to_thread(self._spreadsheets.export, families, fmt=fmt)

    async def _parse(
        self, payload: bytes, filename: str | None
    ) -> tuple[tuple[SpreadsheetGuestRow, ...], tuple[ImportRowError, ...]]:
        async with self._spreadsheet_turn:
            return await asyncio.to_thread(self._spreadsheets.parse, payload, filename=filename)


def _family_matches_rsvp(
    family: GuestFamily,
    *,
    rsvp_status: RsvpStatus | None,
    needs_reconfirmation: bool,
    active_round_id: RsvpRoundId,
) -> bool:
    for member in family.members:
        status_ok = rsvp_status is None or member.rsvp_status is rsvp_status
        reconfirm_ok = not needs_reconfirmation or (
            member.rsvp_status is RsvpStatus.CONFIRMED and member.last_confirmed_round_id != active_round_id
        )
        if status_ok and reconfirm_ok:
            return True
    return False


def _simulate_import(groups: Sequence[ImportGroup]) -> tuple[int, int, int, int]:
    new_families = sum(1 for group in groups if group.family is None)
    planned = [member for group in groups for member in plan_import_members(group.family, group.rows)]
    new_members = sum(1 for member in planned if member.is_new)
    return new_families, len(groups) - new_families, new_members, len(planned) - new_members
