"""Persistência de configurações do evento, rodadas, famílias e convidados no PostgreSQL."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Final
from uuid import UUID, uuid7

from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.errors import (
    BuyerAlreadyLinkedError,
    FieldError,
    HeadAlreadyExistsError,
    InvalidInputError,
    RsvpLockedError,
    SlotsExceededError,
)
from app.domain.guests import (
    MAX_FAMILY_SLOTS,
    AddedBy,
    AgeBracket,
    CreateGuestFamily,
    CreateGuestMember,
    CreateRsvpRound,
    EventSettings,
    GuestFamily,
    GuestFamilyId,
    GuestListStatus,
    GuestMember,
    GuestMemberId,
    NewFamilyCredentials,
    PromoteBuyer,
    RsvpDeclineNotice,
    RsvpOutcome,
    RsvpRound,
    RsvpRoundId,
    RsvpStatus,
    SpreadsheetGuestRow,
    SubmitRsvp,
    UpdateEventSettings,
    UpdateGuestFamily,
    UpdateGuestMember,
    generate_invite_code,
    generate_qr_token,
)
from app.domain.models import Buyer, BuyerId, OrderStatus
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.infra.db.database import Database
    from app.infra.db.rows import Connection, Param

_SETTINGS_COLUMNS: Final = SQL(
    "target_capacity, weight_adult, weight_child, weight_baby, "
    "age_label_baby, age_label_child, age_label_adult, updated_at"
)
_ROUND_COLUMNS: Final = SQL("id, name, sort_order, is_active, created_at")
_FAMILY_COLUMNS: Final = SQL(
    "id, invite_code, qr_token, label, list_status, priority, group_name, "
    "max_slots, internal_notes, promoted_at, created_at, updated_at"
)
_MEMBER_COLUMNS: Final = SQL(
    "id, family_id, full_name, phone, age_bracket, is_head, added_by, rsvp_status, "
    "last_confirmed_round_id, last_responded_at, dietary_restrictions, whatsapp_opt_out, "
    "created_at, updated_at"
)
_BUYER_COLUMNS: Final = SQL(
    "id, email_normalized, full_name, phone, has_paid_order, orders_count, last_order_status, "
    "last_order_at, linked_family_id, created_at"
)


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class _SettingsRow(_Row):
    target_capacity: int
    weight_adult: Decimal
    weight_child: Decimal
    weight_baby: Decimal
    age_label_baby: str
    age_label_child: str
    age_label_adult: str
    updated_at: datetime

    def to_settings(self) -> EventSettings:
        return EventSettings(
            target_capacity=self.target_capacity,
            weight_adult=self.weight_adult,
            weight_child=self.weight_child,
            weight_baby=self.weight_baby,
            age_label_baby=self.age_label_baby,
            age_label_child=self.age_label_child,
            age_label_adult=self.age_label_adult,
            updated_at=self.updated_at,
        )


class _RoundRow(_Row):
    id: UUID
    name: str
    sort_order: int
    is_active: bool
    created_at: datetime

    def to_round(self) -> RsvpRound:
        return RsvpRound(
            id=RsvpRoundId(self.id),
            name=self.name,
            sort_order=self.sort_order,
            is_active=self.is_active,
            created_at=self.created_at,
        )


class _FamilyRow(_Row):
    id: UUID
    invite_code: str
    qr_token: str
    label: str
    list_status: GuestListStatus
    priority: int
    group_name: str
    max_slots: int
    internal_notes: str | None
    promoted_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def to_family(self, members: Sequence[GuestMember]) -> GuestFamily:
        return GuestFamily(
            id=GuestFamilyId(self.id),
            invite_code=self.invite_code,
            qr_token=self.qr_token,
            label=self.label,
            list_status=self.list_status,
            priority=self.priority,
            group_name=self.group_name,
            max_slots=self.max_slots,
            internal_notes=self.internal_notes,
            promoted_at=self.promoted_at,
            created_at=self.created_at,
            updated_at=self.updated_at,
            members=tuple(members),
        )


class _MemberRow(_Row):
    id: UUID
    family_id: UUID
    full_name: str
    phone: str | None
    age_bracket: AgeBracket
    is_head: bool
    added_by: AddedBy
    rsvp_status: RsvpStatus
    last_confirmed_round_id: UUID | None
    last_responded_at: datetime | None
    dietary_restrictions: str | None
    whatsapp_opt_out: bool
    created_at: datetime
    updated_at: datetime

    def to_member(self) -> GuestMember:
        return GuestMember(
            id=GuestMemberId(self.id),
            family_id=GuestFamilyId(self.family_id),
            full_name=self.full_name,
            phone=self.phone,
            age_bracket=self.age_bracket,
            is_head=self.is_head,
            added_by=self.added_by,
            rsvp_status=self.rsvp_status,
            last_confirmed_round_id=(
                RsvpRoundId(self.last_confirmed_round_id) if self.last_confirmed_round_id else None
            ),
            last_responded_at=self.last_responded_at,
            dietary_restrictions=self.dietary_restrictions,
            whatsapp_opt_out=self.whatsapp_opt_out,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class _BuyerRow(_Row):
    id: UUID
    email_normalized: str
    full_name: str
    phone: str
    has_paid_order: bool
    orders_count: int
    last_order_status: OrderStatus
    last_order_at: datetime
    linked_family_id: UUID | None
    created_at: datetime

    def to_buyer(self) -> Buyer:
        return Buyer(
            id=BuyerId(self.id),
            email=self.email_normalized,
            full_name=self.full_name,
            phone=self.phone,
            has_paid_order=self.has_paid_order,
            orders_count=self.orders_count,
            last_order_status=self.last_order_status,
            last_order_at=self.last_order_at,
            linked_family_id=self.linked_family_id,
            created_at=self.created_at,
        )


@dataclass(frozen=True, slots=True)
class _NewFamilyRow:
    family_id: GuestFamilyId
    invite_code: str
    qr_token: str
    label: str
    list_status: GuestListStatus
    priority: int
    group_name: str
    max_slots: int
    internal_notes: str | None
    at: datetime


@dataclass(frozen=True, slots=True)
class _NewMemberRow:
    member_id: GuestMemberId
    family_id: GuestFamilyId
    command: CreateGuestMember
    added_by: AddedBy
    rsvp_status: RsvpStatus
    round_id: RsvpRoundId | None
    responded_at: datetime | None
    at: datetime


_settings_rows: TypeAdapter[list[_SettingsRow]] = TypeAdapter(list[_SettingsRow])
_round_rows: TypeAdapter[list[_RoundRow]] = TypeAdapter(list[_RoundRow])
_family_rows: TypeAdapter[list[_FamilyRow]] = TypeAdapter(list[_FamilyRow])
_member_rows: TypeAdapter[list[_MemberRow]] = TypeAdapter(list[_MemberRow])
_buyer_rows: TypeAdapter[list[_BuyerRow]] = TypeAdapter(list[_BuyerRow])


class PostgresGuestRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def get_settings(self) -> EventSettings:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection, SQL("SELECT ") + _SETTINGS_COLUMNS + SQL(" FROM event_settings WHERE id = 1"), {}
            )
        return _settings_rows.validate_python(rows)[0].to_settings()

    async def update_settings(self, changes: UpdateEventSettings, *, at: datetime) -> EventSettings:
        statement = (
            SQL(
                "UPDATE event_settings SET target_capacity = %(target_capacity)s, "
                "weight_adult = %(weight_adult)s, weight_child = %(weight_child)s, weight_baby = %(weight_baby)s, "
                "age_label_baby = %(age_label_baby)s, age_label_child = %(age_label_child)s, "
                "age_label_adult = %(age_label_adult)s, updated_at = %(at)s WHERE id = 1 RETURNING "
            )
            + _SETTINGS_COLUMNS
        )
        async with self._database.transaction() as connection:
            rows = await fetch_all(
                connection,
                statement,
                {
                    "target_capacity": changes.target_capacity,
                    "weight_adult": str(changes.weight_adult),
                    "weight_child": str(changes.weight_child),
                    "weight_baby": str(changes.weight_baby),
                    "age_label_baby": changes.age_label_baby,
                    "age_label_child": changes.age_label_child,
                    "age_label_adult": changes.age_label_adult,
                    "at": at,
                },
            )
        return _settings_rows.validate_python(rows)[0].to_settings()

    async def list_rounds(self) -> tuple[RsvpRound, ...]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                SQL("SELECT ") + _ROUND_COLUMNS + SQL(" FROM rsvp_rounds ORDER BY sort_order ASC, created_at ASC"),
                {},
            )
        return tuple(row.to_round() for row in _round_rows.validate_python(rows))

    async def get_active_round(self) -> RsvpRound:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                SQL("SELECT ")
                + _ROUND_COLUMNS
                + SQL(" FROM rsvp_rounds ORDER BY is_active DESC, sort_order DESC LIMIT 1"),
                {},
            )
        return _round_rows.validate_python(rows)[0].to_round()

    async def create_round(self, round_id: RsvpRoundId, command: CreateRsvpRound, *, at: datetime) -> RsvpRound:
        async with self._database.transaction() as connection:
            if command.activate:
                _ = await connection.execute("UPDATE rsvp_rounds SET is_active = FALSE WHERE is_active = TRUE")
            order_rows = await fetch_all(
                connection, "SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM rsvp_rounds", {}
            )
            next_order = int(str(order_rows[0]["next_order"]))
            rows = await fetch_all(
                connection,
                SQL(
                    "INSERT INTO rsvp_rounds (id, name, sort_order, is_active, created_at) "
                    "VALUES (%(id)s, %(name)s, %(sort_order)s, %(is_active)s, %(at)s) RETURNING "
                )
                + _ROUND_COLUMNS,
                {
                    "id": round_id,
                    "name": command.name,
                    "sort_order": next_order,
                    "is_active": command.activate,
                    "at": at,
                },
            )
        return _round_rows.validate_python(rows)[0].to_round()

    async def activate_round(self, round_id: RsvpRoundId) -> RsvpRound | None:
        async with self._database.transaction() as connection:
            existing = await fetch_all(connection, "SELECT 1 FROM rsvp_rounds WHERE id = %(id)s", {"id": round_id})
            if not existing:
                return None
            _ = await connection.execute("UPDATE rsvp_rounds SET is_active = FALSE WHERE is_active = TRUE")
            rows = await fetch_all(
                connection,
                SQL("UPDATE rsvp_rounds SET is_active = TRUE WHERE id = %(id)s RETURNING ") + _ROUND_COLUMNS,
                {"id": round_id},
            )
        return _round_rows.validate_python(rows)[0].to_round()

    async def list_families(
        self,
        *,
        list_status: GuestListStatus | None = None,
        group_name: str | None = None,
        priority: int | None = None,
        query: str | None = None,
    ) -> tuple[GuestFamily, ...]:
        clauses: list[SQL] = []
        params: dict[str, Param] = {}
        if list_status is not None:
            clauses.append(SQL("list_status = %(list_status)s"))
            params["list_status"] = list_status.value
        if group_name:
            clauses.append(SQL("fold_text(group_name) = fold_text(%(group_name)s)"))
            params["group_name"] = group_name
        if priority is not None:
            clauses.append(SQL("priority = %(priority)s"))
            params["priority"] = priority
        if query:
            _append_search_clause(clauses, params, query)
        where = SQL(" WHERE ") + SQL(" AND ").join(clauses) if clauses else SQL("")
        order = (
            SQL(" ORDER BY list_status, priority ASC, label ASC, id ASC")
            if list_status is not None
            else SQL(" ORDER BY priority ASC, label ASC, id ASC")
        )
        statement = SQL("SELECT ") + _FAMILY_COLUMNS + SQL(" FROM guest_families") + where + order
        async with self._database.connection() as connection:
            families = _family_rows.validate_python(await fetch_all(connection, statement, params))
            return await _attach_members(connection, families)

    async def get_family(self, family_id: GuestFamilyId) -> GuestFamily | None:
        async with self._database.connection() as connection:
            return await _load_family(connection, family_id)

    async def get_family_by_invite_code(self, invite_code: str) -> GuestFamily | None:
        async with self._database.connection() as connection:
            families = _family_rows.validate_python(
                await fetch_all(
                    connection,
                    SQL("SELECT ") + _FAMILY_COLUMNS + SQL(" FROM guest_families WHERE invite_code = %(code)s"),
                    {"code": invite_code},
                )
            )
            if not families:
                return None
            return (await _attach_members(connection, families))[0]

    async def create_family(
        self,
        family_id: GuestFamilyId,
        command: CreateGuestFamily,
        *,
        invite_code: str,
        qr_token: str,
        at: datetime,
    ) -> GuestFamily:
        async with self._database.transaction() as connection:
            family_row = await _insert_family_row(
                connection,
                _NewFamilyRow(
                    family_id=family_id,
                    invite_code=invite_code,
                    qr_token=qr_token,
                    label=command.label,
                    list_status=command.list_status,
                    priority=command.priority,
                    group_name=command.group_name,
                    max_slots=command.max_slots,
                    internal_notes=command.internal_notes,
                    at=at,
                ),
            )
            members = [
                await _insert_member_row(
                    connection,
                    _NewMemberRow(
                        member_id=GuestMemberId(uuid7()),
                        family_id=family_id,
                        command=member_cmd,
                        added_by=AddedBy.ADMIN,
                        rsvp_status=RsvpStatus.PENDING,
                        round_id=None,
                        responded_at=None,
                        at=at,
                    ),
                )
                for member_cmd in command.members
            ]
        return family_row.to_family(members)

    async def update_family(
        self, family_id: GuestFamilyId, changes: UpdateGuestFamily, *, at: datetime
    ) -> GuestFamily | None:
        async with self._database.transaction() as connection:
            locked = await fetch_all(
                connection,
                "SELECT id, list_status, promoted_at FROM guest_families WHERE id = %(id)s FOR UPDATE",
                {"id": family_id},
            )
            if not locked:
                return None
            count_rows = await fetch_all(
                connection, "SELECT count(*) AS n FROM guest_members WHERE family_id = %(id)s", {"id": family_id}
            )
            if changes.max_slots < int(str(count_rows[0]["n"])):
                raise SlotsExceededError
            was_waitlist = locked[0]["list_status"] == GuestListStatus.WAITLIST.value
            promoted_at = locked[0]["promoted_at"]
            if was_waitlist and changes.list_status is GuestListStatus.INVITED and promoted_at is None:
                promoted_at = at
            rows = await fetch_all(
                connection,
                SQL(
                    "UPDATE guest_families SET label = %(label)s, list_status = %(list_status)s, "
                    "priority = %(priority)s, group_name = %(group_name)s, max_slots = %(max_slots)s, "
                    "internal_notes = %(internal_notes)s, promoted_at = %(promoted_at)s, updated_at = %(at)s "
                    "WHERE id = %(id)s RETURNING "
                )
                + _FAMILY_COLUMNS,
                {
                    "id": family_id,
                    "label": changes.label,
                    "list_status": changes.list_status.value,
                    "priority": changes.priority,
                    "group_name": changes.group_name,
                    "max_slots": changes.max_slots,
                    "internal_notes": changes.internal_notes,
                    "promoted_at": promoted_at if isinstance(promoted_at, datetime) else None,
                    "at": at,
                },
            )
            families = _family_rows.validate_python(rows)
            return (await _attach_members(connection, families))[0]

    async def promote_family(self, family_id: GuestFamilyId, *, at: datetime) -> GuestFamily | None:
        async with self._database.transaction() as connection:
            rows = await fetch_all(
                connection,
                SQL(
                    "UPDATE guest_families SET list_status = 'invited', "
                    "promoted_at = COALESCE(promoted_at, %(at)s), updated_at = %(at)s "
                    "WHERE id = %(id)s RETURNING "
                )
                + _FAMILY_COLUMNS,
                {"id": family_id, "at": at},
            )
            if not rows:
                return None
            return (await _attach_members(connection, _family_rows.validate_python(rows)))[0]

    async def delete_family(self, family_id: GuestFamilyId) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute("DELETE FROM guest_families WHERE id = %(id)s", {"id": family_id})
            return cursor.rowcount == 1

    async def add_member(
        self, family_id: GuestFamilyId, member_id: GuestMemberId, command: CreateGuestMember, *, at: datetime
    ) -> GuestMember | None:
        async with self._database.transaction() as connection:
            locked = await fetch_all(
                connection, "SELECT max_slots FROM guest_families WHERE id = %(id)s FOR UPDATE", {"id": family_id}
            )
            if not locked:
                return None
            existing = await _fetch_family_members(connection, family_id)
            if len(existing) >= int(str(locked[0]["max_slots"])):
                raise SlotsExceededError
            if command.is_head and any(member.is_head for member in existing):
                raise HeadAlreadyExistsError
            return await _insert_member_row(
                connection,
                _NewMemberRow(
                    member_id=member_id,
                    family_id=family_id,
                    command=command,
                    added_by=AddedBy.ADMIN,
                    rsvp_status=RsvpStatus.PENDING,
                    round_id=None,
                    responded_at=None,
                    at=at,
                ),
            )

    async def update_member(
        self, member_id: GuestMemberId, changes: UpdateGuestMember, *, at: datetime
    ) -> GuestMember | None:
        async with self._database.transaction() as connection:
            # Família antes do membro, a mesma ordem do RSVP e da importação: na ordem inversa, as duas se travariam.
            _ = await connection.execute(
                "SELECT 1 FROM guest_families WHERE id = (SELECT family_id FROM guest_members WHERE id = %(id)s) "
                "FOR UPDATE",
                {"id": member_id},
            )
            found = await fetch_all(
                connection,
                SQL("SELECT ") + _MEMBER_COLUMNS + SQL(" FROM guest_members WHERE id = %(id)s FOR UPDATE"),
                {"id": member_id},
            )
            if not found:
                return None
            current = _member_rows.validate_python(found)[0].to_member()
            if changes.is_head and not current.is_head:
                _ = await connection.execute(
                    "UPDATE guest_members SET is_head = FALSE, updated_at = %(at)s "
                    "WHERE family_id = %(family_id)s AND is_head = TRUE",
                    {"family_id": current.family_id, "at": at},
                )
            round_id, responded_at = await _resolve_admin_rsvp_update(connection, current, changes.rsvp_status, at=at)
            rows = await fetch_all(
                connection,
                SQL(
                    "UPDATE guest_members SET full_name = %(full_name)s, phone = %(phone)s, "
                    "age_bracket = %(age_bracket)s, is_head = %(is_head)s, rsvp_status = %(rsvp_status)s, "
                    "last_confirmed_round_id = %(round_id)s, last_responded_at = %(responded_at)s, "
                    "dietary_restrictions = %(dietary)s, whatsapp_opt_out = %(opt_out)s, updated_at = %(at)s "
                    "WHERE id = %(id)s RETURNING "
                )
                + _MEMBER_COLUMNS,
                {
                    "id": member_id,
                    "full_name": changes.full_name,
                    "phone": changes.phone,
                    "age_bracket": changes.age_bracket.value,
                    "is_head": changes.is_head,
                    "rsvp_status": changes.rsvp_status.value,
                    "round_id": round_id,
                    "responded_at": responded_at,
                    "dietary": changes.dietary_restrictions,
                    "opt_out": changes.whatsapp_opt_out,
                    "at": at,
                },
            )
        return _member_rows.validate_python(rows)[0].to_member()

    async def delete_member(self, member_id: GuestMemberId) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute("DELETE FROM guest_members WHERE id = %(id)s", {"id": member_id})
            return cursor.rowcount == 1

    async def submit_rsvp(
        self, family_id: GuestFamilyId, command: SubmitRsvp, *, active_round_id: RsvpRoundId, at: datetime
    ) -> RsvpOutcome | None:
        async with self._database.transaction() as connection:
            families = _family_rows.validate_python(
                await fetch_all(
                    connection,
                    SQL("SELECT ")
                    + _FAMILY_COLUMNS
                    + SQL(" FROM guest_families WHERE id = %(id)s AND list_status = 'invited' FOR UPDATE"),
                    {"id": family_id},
                )
            )
            if not families:
                return None
            family_row = families[0]
            existing = await _fetch_family_members(connection, family_id)
            by_id = {member.id: member for member in existing}
            _validate_rsvp_request(command, family_row.max_slots, by_id)

            newly_declined_ids = await _apply_rsvp_updates(
                connection, command, by_id, active_round_id=active_round_id, at=at
            )
            for companion in command.new_companions:
                _ = await _insert_member_row(
                    connection,
                    _NewMemberRow(
                        member_id=GuestMemberId(uuid7()),
                        family_id=family_id,
                        command=CreateGuestMember(
                            full_name=companion.full_name,
                            phone=companion.phone,
                            age_bracket=companion.age_bracket,
                            is_head=False,
                            dietary_restrictions=companion.dietary_restrictions,
                        ),
                        added_by=AddedBy.HEAD_OF_FAMILY,
                        rsvp_status=RsvpStatus.CONFIRMED,
                        round_id=active_round_id,
                        responded_at=at,
                        at=at,
                    ),
                )
            updated_members = await _fetch_family_members(connection, family_id)
            notices = _collect_decline_notices(
                family_id=family_id,
                actor_member_id=command.actor_member_id,
                newly_declined_ids=newly_declined_ids,
                members=updated_members,
            )
            return RsvpOutcome(family=family_row.to_family(updated_members), decline_notices=notices)

    async def promote_buyer(
        self,
        buyer_id: BuyerId,
        credentials: NewFamilyCredentials,
        command: PromoteBuyer,
        *,
        at: datetime,
    ) -> tuple[Buyer, GuestFamily] | None:
        async with self._database.transaction() as connection:
            found = await fetch_all(
                connection,
                SQL("SELECT ") + _BUYER_COLUMNS + SQL(" FROM buyers WHERE id = %(id)s FOR UPDATE"),
                {"id": buyer_id},
            )
            if not found:
                return None
            buyer = _buyer_rows.validate_python(found)[0].to_buyer()
            if buyer.linked_family_id is not None:
                raise BuyerAlreadyLinkedError
            family_row = await _insert_family_row(
                connection,
                _NewFamilyRow(
                    family_id=credentials.family_id,
                    invite_code=credentials.invite_code,
                    qr_token=credentials.qr_token,
                    label=buyer.full_name,
                    list_status=command.list_status,
                    priority=command.priority,
                    group_name=command.group_name,
                    max_slots=command.max_slots,
                    internal_notes=command.internal_notes,
                    at=at,
                ),
            )
            head = await _insert_member_row(
                connection,
                _NewMemberRow(
                    member_id=credentials.member_id,
                    family_id=credentials.family_id,
                    command=CreateGuestMember(
                        full_name=buyer.full_name, phone=buyer.phone, age_bracket=AgeBracket.ADULT, is_head=True
                    ),
                    added_by=AddedBy.ADMIN,
                    rsvp_status=RsvpStatus.PENDING,
                    round_id=None,
                    responded_at=None,
                    at=at,
                ),
            )
            updated_rows = await fetch_all(
                connection,
                SQL("UPDATE buyers SET linked_family_id = %(family_id)s, updated_at = %(at)s WHERE id = %(id)s ")
                + SQL("RETURNING ")
                + _BUYER_COLUMNS,
                {"family_id": credentials.family_id, "at": at, "id": buyer_id},
            )
            return _buyer_rows.validate_python(updated_rows)[0].to_buyer(), family_row.to_family((head,))

    async def upsert_imported_rows(
        self, rows: Sequence[SpreadsheetGuestRow], *, at: datetime
    ) -> tuple[int, int, int, int]:
        grouped: dict[str, list[SpreadsheetGuestRow]] = defaultdict(list)
        for row in rows:
            grouped[_fold_key(row.family_label)].append(row)

        new_families = 0
        updated_families = 0
        new_members = 0
        updated_members = 0
        async with self._database.transaction() as connection:
            existing_families = await _load_all_families_for_import(connection)
            for key, group_rows in grouped.items():
                first = group_rows[0]
                family = existing_families.get(key)
                if family is None:
                    slots = min(MAX_FAMILY_SLOTS, max(first.max_slots, len(group_rows)))
                    family_row = await _insert_family_row(
                        connection,
                        _NewFamilyRow(
                            family_id=GuestFamilyId(uuid7()),
                            invite_code=generate_invite_code(),
                            qr_token=generate_qr_token(),
                            label=first.family_label,
                            list_status=first.list_status,
                            priority=first.priority,
                            group_name=first.group_name,
                            max_slots=slots,
                            internal_notes=first.internal_notes,
                            at=at,
                        ),
                    )
                    family = family_row.to_family(())
                    existing_families[key] = family
                    new_families += 1
                else:
                    existing_count = len(family.members)
                    slots = min(MAX_FAMILY_SLOTS, max(first.max_slots, existing_count, len(group_rows)))
                    _ = await connection.execute(
                        "UPDATE guest_families SET group_name = %(group_name)s, priority = %(priority)s, "
                        "list_status = %(list_status)s, max_slots = GREATEST(max_slots, %(slots)s), "
                        "internal_notes = COALESCE(%(notes)s, internal_notes), updated_at = %(at)s WHERE id = %(id)s",
                        {
                            "id": family.id,
                            "group_name": first.group_name,
                            "priority": first.priority,
                            "list_status": first.list_status.value,
                            "slots": slots,
                            "notes": first.internal_notes,
                            "at": at,
                        },
                    )
                    updated_families += 1
                added, changed = await _upsert_family_members(connection, family, group_rows, at=at)
                new_members += added
                updated_members += changed
        return new_families, updated_families, new_members, updated_members


def _append_search_clause(clauses: list[SQL], params: dict[str, Param], query: str) -> None:
    stripped = query.strip()
    if stripped.isdigit() and len(stripped) in {10, 11}:
        params["phone"] = stripped
        clauses.append(
            SQL("EXISTS (SELECT 1 FROM guest_members m WHERE m.family_id = guest_families.id AND m.phone = %(phone)s)")
        )
        return
    escaped = _escape_like(stripped)
    params["pattern"] = f"%{escaped}%"
    params["exact"] = stripped
    clauses.append(
        SQL(
            "(fold_text(label) LIKE fold_text(%(pattern)s) ESCAPE '\\' "
            "OR invite_code = upper(%(exact)s) "
            "OR EXISTS (SELECT 1 FROM guest_members m WHERE m.family_id = guest_families.id "
            "AND (fold_text(m.full_name) LIKE fold_text(%(pattern)s) ESCAPE '\\' "
            "OR m.phone LIKE %(pattern)s ESCAPE '\\')))"
        )
    )


async def _load_family(connection: Connection, family_id: GuestFamilyId) -> GuestFamily | None:
    families = _family_rows.validate_python(
        await fetch_all(
            connection,
            SQL("SELECT ") + _FAMILY_COLUMNS + SQL(" FROM guest_families WHERE id = %(id)s"),
            {"id": family_id},
        )
    )
    if not families:
        return None
    return (await _attach_members(connection, families))[0]


async def _attach_members(connection: Connection, families: Sequence[_FamilyRow]) -> tuple[GuestFamily, ...]:
    if not families:
        return ()
    ids = [row.id for row in families]
    member_rows = _member_rows.validate_python(
        await fetch_all(
            connection,
            SQL("SELECT ")
            + _MEMBER_COLUMNS
            + SQL(" FROM guest_members WHERE family_id = ANY(%(ids)s) ")
            + SQL("ORDER BY family_id, is_head DESC, created_at, id"),
            {"ids": ids},
        )
    )
    grouped: defaultdict[UUID, list[GuestMember]] = defaultdict(list)
    for row in member_rows:
        grouped[row.family_id].append(row.to_member())
    return tuple(family.to_family(grouped[family.id]) for family in families)


async def _fetch_family_members(connection: Connection, family_id: GuestFamilyId) -> tuple[GuestMember, ...]:
    rows = _member_rows.validate_python(
        await fetch_all(
            connection,
            SQL("SELECT ")
            + _MEMBER_COLUMNS
            + SQL(" FROM guest_members WHERE family_id = %(id)s ORDER BY is_head DESC, created_at, id"),
            {"id": family_id},
        )
    )
    return tuple(row.to_member() for row in rows)


async def _insert_family_row(connection: Connection, new: _NewFamilyRow) -> _FamilyRow:
    rows = await fetch_all(
        connection,
        SQL(
            "INSERT INTO guest_families (id, invite_code, qr_token, label, list_status, priority, "
            "group_name, max_slots, internal_notes, created_at, updated_at) "
            "VALUES (%(id)s, %(invite_code)s, %(qr_token)s, %(label)s, %(list_status)s, %(priority)s, "
            "%(group_name)s, %(max_slots)s, %(internal_notes)s, %(at)s, %(at)s) RETURNING "
        )
        + _FAMILY_COLUMNS,
        {
            "id": new.family_id,
            "invite_code": new.invite_code,
            "qr_token": new.qr_token,
            "label": new.label,
            "list_status": new.list_status.value,
            "priority": new.priority,
            "group_name": new.group_name,
            "max_slots": new.max_slots,
            "internal_notes": new.internal_notes,
            "at": new.at,
        },
    )
    return _family_rows.validate_python(rows)[0]


async def _insert_member_row(connection: Connection, new: _NewMemberRow) -> GuestMember:
    rows = await fetch_all(
        connection,
        SQL(
            "INSERT INTO guest_members (id, family_id, full_name, phone, age_bracket, is_head, added_by, "
            "rsvp_status, last_confirmed_round_id, last_responded_at, dietary_restrictions, created_at, updated_at) "
            "VALUES (%(id)s, %(family_id)s, %(full_name)s, %(phone)s, %(age_bracket)s, %(is_head)s, %(added_by)s, "
            "%(rsvp_status)s, %(round_id)s, %(responded_at)s, %(dietary)s, %(at)s, %(at)s) RETURNING "
        )
        + _MEMBER_COLUMNS,
        {
            "id": new.member_id,
            "family_id": new.family_id,
            "full_name": new.command.full_name,
            "phone": new.command.phone,
            "age_bracket": new.command.age_bracket.value,
            "is_head": new.command.is_head,
            "added_by": new.added_by.value,
            "rsvp_status": new.rsvp_status.value,
            "round_id": new.round_id,
            "responded_at": new.responded_at,
            "dietary": new.command.dietary_restrictions,
            "at": new.at,
        },
    )
    return _member_rows.validate_python(rows)[0].to_member()


async def _resolve_admin_rsvp_update(
    connection: Connection, current: GuestMember, next_status: RsvpStatus, *, at: datetime
) -> tuple[RsvpRoundId | None, datetime | None]:
    if next_status is current.rsvp_status:
        # Corrigir nome ou telefone não é uma resposta: a rodada e a data continuam as da própria pessoa.
        return current.last_confirmed_round_id, current.last_responded_at
    if next_status is RsvpStatus.CONFIRMED:
        active = await fetch_all(
            connection, "SELECT id FROM rsvp_rounds ORDER BY is_active DESC, sort_order DESC LIMIT 1", {}
        )
        active_id = RsvpRoundId(UUID(str(active[0]["id"]))) if active else current.last_confirmed_round_id
        return active_id, at
    if next_status is RsvpStatus.PENDING:
        return None, None
    return current.last_confirmed_round_id, at


def _validate_rsvp_request(command: SubmitRsvp, max_slots: int, by_id: dict[GuestMemberId, GuestMember]) -> None:
    if command.actor_member_id is not None:
        actor = by_id.get(command.actor_member_id)
        if actor is None or actor.age_bracket is not AgeBracket.ADULT:
            raise InvalidInputError(errors=(FieldError("actor_member_id", "Selecione um adulto da família."),))
    if len(by_id) + len(command.new_companions) > max_slots:
        raise SlotsExceededError
    for item in command.responses:
        existing = by_id.get(item.member_id)
        if existing is None:
            raise InvalidInputError(errors=(FieldError("responses", "Convidado não pertence a esta família."),))
        if existing.rsvp_status is RsvpStatus.DECLINED and item.rsvp_status is RsvpStatus.CONFIRMED:
            raise RsvpLockedError


async def _apply_rsvp_updates(
    connection: Connection,
    command: SubmitRsvp,
    by_id: dict[GuestMemberId, GuestMember],
    *,
    active_round_id: RsvpRoundId,
    at: datetime,
) -> set[GuestMemberId]:
    newly_declined: set[GuestMemberId] = set()
    for item in command.responses:
        current = by_id[item.member_id]
        if item.rsvp_status is RsvpStatus.DECLINED and current.rsvp_status is not RsvpStatus.DECLINED:
            newly_declined.add(item.member_id)
        confirmed_round = (
            active_round_id if item.rsvp_status is RsvpStatus.CONFIRMED else current.last_confirmed_round_id
        )
        _ = await connection.execute(
            "UPDATE guest_members SET rsvp_status = %(status)s, dietary_restrictions = %(dietary)s, "
            "last_confirmed_round_id = %(round_id)s, last_responded_at = %(at)s, updated_at = %(at)s "
            "WHERE id = %(id)s",
            {
                "id": item.member_id,
                "status": item.rsvp_status.value,
                "dietary": item.dietary_restrictions,
                "round_id": confirmed_round,
                "at": at,
            },
        )
    return newly_declined


def _collect_decline_notices(
    *,
    family_id: GuestFamilyId,
    actor_member_id: GuestMemberId | None,
    newly_declined_ids: set[GuestMemberId],
    members: Sequence[GuestMember],
) -> tuple[RsvpDeclineNotice, ...]:
    head = next((member for member in members if member.is_head), None)
    if head is None or actor_member_id == head.id:
        return ()
    if head.phone is None or head.whatsapp_opt_out or head.rsvp_status is RsvpStatus.DECLINED:
        return ()
    return tuple(
        RsvpDeclineNotice(family_id=family_id, declined_member=member, head_member=head)
        for member in members
        if (
            member.id in newly_declined_ids
            and member.age_bracket is AgeBracket.ADULT
            and not member.is_head
            and member.added_by is AddedBy.HEAD_OF_FAMILY
        )
    )


async def _load_all_families_for_import(connection: Connection) -> dict[str, GuestFamily]:
    families = _family_rows.validate_python(
        await fetch_all(connection, SQL("SELECT ") + _FAMILY_COLUMNS + SQL(" FROM guest_families FOR UPDATE"), {})
    )
    attached = await _attach_members(connection, families)
    return {_fold_key(family.label): family for family in attached}


async def _upsert_family_members(
    connection: Connection,
    family: GuestFamily,
    rows: Sequence[SpreadsheetGuestRow],
    *,
    at: datetime,
) -> tuple[int, int]:
    by_phone = {member.phone: member for member in family.members if member.phone is not None}
    by_name = {_fold_key(member.full_name): member for member in family.members}
    has_head = any(member.is_head for member in family.members)
    added = 0
    updated = 0
    total_members = len(family.members)

    for row in rows:
        match = (by_phone.get(row.phone) if row.phone else None) or by_name.get(_fold_key(row.full_name))
        make_head = row.is_head and (not has_head or (match is not None and match.is_head))
        if match is not None:
            _ = await connection.execute(
                "UPDATE guest_members SET full_name = %(full_name)s, phone = %(phone)s, "
                "age_bracket = %(age_bracket)s, is_head = %(is_head)s, updated_at = %(at)s WHERE id = %(id)s",
                {
                    "id": match.id,
                    "full_name": row.full_name,
                    "phone": row.phone,
                    "age_bracket": row.age_bracket.value,
                    "is_head": make_head,
                    "at": at,
                },
            )
            has_head = has_head or make_head
            updated += 1
            continue
        if total_members >= MAX_FAMILY_SLOTS:
            continue
        created = await _insert_member_row(
            connection,
            _NewMemberRow(
                member_id=GuestMemberId(uuid7()),
                family_id=family.id,
                command=CreateGuestMember(
                    full_name=row.full_name, phone=row.phone, age_bracket=row.age_bracket, is_head=make_head
                ),
                added_by=AddedBy.ADMIN,
                rsvp_status=RsvpStatus.PENDING,
                round_id=None,
                responded_at=None,
                at=at,
            ),
        )
        has_head = has_head or make_head
        if created.phone:
            by_phone[created.phone] = created
        by_name[_fold_key(created.full_name)] = created
        total_members += 1
        added += 1
    _ = await connection.execute(
        "UPDATE guest_families SET max_slots = GREATEST(max_slots, %(count)s) WHERE id = %(id)s",
        {"id": family.id, "count": max(1, total_members)},
    )
    return added, updated


def _fold_key(value: str) -> str:
    table = str.maketrans("áàâãäåéèêëíìîïóòôõöúùûüçñý", "aaaaaaeeeeiiiiooooouuuucny")
    return " ".join(value.lower().translate(table).split())


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
