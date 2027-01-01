"""Persistência em PostgreSQL para PINs temporários e eventos de check-in offline."""

import hashlib
from collections import defaultdict
from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.checkin import (
    CheckinAction,
    CheckinEvent,
    CheckinEventId,
    CheckinPin,
    CheckinPinId,
    CheckinSnapshot,
    CheckinSnapshotFamily,
    CheckinSnapshotMember,
    CheckinSummary,
    CheckinSyncOutcome,
    StoredCheckinPin,
    SyncCheckinEventInput,
)
from app.domain.guests import (
    AgeBracket,
    GuestFamilyId,
    GuestListStatus,
    GuestMemberId,
    RsvpStatus,
)
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.infra.db.database import Database

_QR_PREFIX: Final = "NF1:"
_DELTA_LIMIT: Final = 500
# `synced_at` é marcado antes do commit: um envio simultâneo pode aparecer só depois do `since` que o outro aparelho
# guardou. A folga reentrega esses eventos, e o aparelho elimina os repetidos por `event_id`.
_DELTA_OVERLAP_SECONDS: Final = 60


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class _PinRow(_Row):
    id: UUID
    label: str
    created_by_email: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None

    def to_pin(self) -> CheckinPin:
        return CheckinPin(
            id=CheckinPinId(self.id),
            label=self.label,
            created_by_email=self.created_by_email,
            created_at=self.created_at,
            expires_at=self.expires_at,
            revoked_at=self.revoked_at,
        )


class _StoredPinRow(_PinRow):
    pin_hash: str

    def to_stored(self) -> StoredCheckinPin:
        return StoredCheckinPin(pin=self.to_pin(), pin_hash=self.pin_hash)


class _SnapshotFamilyRow(_Row):
    id: UUID
    invite_code: str
    qr_token: str
    label: str
    list_status: GuestListStatus
    group_name: str
    max_slots: int


class _SnapshotMemberRow(_Row):
    id: UUID
    family_id: UUID
    full_name: str
    phone: str | None
    age_bracket: AgeBracket
    is_head: bool
    rsvp_status: RsvpStatus
    dietary_restrictions: str | None
    checked_in: bool
    last_event_at: datetime | None

    def to_member(self) -> CheckinSnapshotMember:
        return CheckinSnapshotMember(
            id=GuestMemberId(self.id),
            full_name=self.full_name,
            phone=self.phone,
            age_bracket=self.age_bracket,
            is_head=self.is_head,
            rsvp_status=self.rsvp_status,
            dietary_restrictions=self.dietary_restrictions,
            checked_in=self.checked_in,
            last_event_at=self.last_event_at,
        )


class _EventRow(_Row):
    event_id: UUID
    family_id: UUID | None
    member_id: UUID | None
    action: CheckinAction
    exceptional_name: str | None
    exceptional_notes: str | None
    device_id: str
    operator_label: str
    occurred_at: datetime
    synced_at: datetime

    def to_event(self) -> CheckinEvent:
        return CheckinEvent(
            event_id=CheckinEventId(self.event_id),
            family_id=GuestFamilyId(self.family_id) if self.family_id is not None else None,
            member_id=GuestMemberId(self.member_id) if self.member_id is not None else None,
            action=self.action,
            exceptional_name=self.exceptional_name,
            exceptional_notes=self.exceptional_notes,
            device_id=self.device_id,
            operator_label=self.operator_label,
            occurred_at=self.occurred_at,
            synced_at=self.synced_at,
        )


class _MemberFamilyRow(_Row):
    id: UUID
    family_id: UUID


class _SummaryCountsRow(_Row):
    total_invited_members: int
    expected_confirmed_members: int
    checked_in_members: int


class _CountRow(_Row):
    total: int


_pin_rows: TypeAdapter[list[_PinRow]] = TypeAdapter(list[_PinRow])
_stored_pin_rows: TypeAdapter[list[_StoredPinRow]] = TypeAdapter(list[_StoredPinRow])
_family_rows: TypeAdapter[list[_SnapshotFamilyRow]] = TypeAdapter(list[_SnapshotFamilyRow])
_member_rows: TypeAdapter[list[_SnapshotMemberRow]] = TypeAdapter(list[_SnapshotMemberRow])
_event_rows: TypeAdapter[list[_EventRow]] = TypeAdapter(list[_EventRow])
_member_family_rows: TypeAdapter[list[_MemberFamilyRow]] = TypeAdapter(list[_MemberFamilyRow])
_summary_rows: TypeAdapter[list[_SummaryCountsRow]] = TypeAdapter(list[_SummaryCountsRow])
_count_rows: TypeAdapter[list[_CountRow]] = TypeAdapter(list[_CountRow])


class PostgresCheckinRepository:
    def __init__(self, database: Database) -> None:
        self._db: Database = database

    async def create_pin(
        self,
        *,
        pin_id: CheckinPinId,
        pin_hash: str,
        label: str,
        created_by_email: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> CheckinPin:
        async with self._db.transaction() as conn:
            found = await fetch_all(
                conn,
                """
                INSERT INTO checkin_pins (id, pin_hash, label, created_by_email, created_at, expires_at)
                VALUES (%(id)s, %(pin_hash)s, %(label)s, %(created_by_email)s, %(created_at)s, %(expires_at)s)
                RETURNING id, label, created_by_email, created_at, expires_at, revoked_at
                """,
                {
                    "id": pin_id,
                    "pin_hash": pin_hash,
                    "label": label,
                    "created_by_email": created_by_email.lower(),
                    "created_at": created_at,
                    "expires_at": expires_at,
                },
            )
        return _pin_rows.validate_python(found)[0].to_pin()

    async def list_pins(self, *, limit: int = 50) -> tuple[CheckinPin, ...]:
        async with self._db.connection() as conn:
            found = await fetch_all(
                conn,
                """
                SELECT id, label, created_by_email, created_at, expires_at, revoked_at
                FROM checkin_pins
                ORDER BY created_at DESC, id DESC
                LIMIT %(limit)s
                """,
                {"limit": limit},
            )
        return tuple(row.to_pin() for row in _pin_rows.validate_python(found))

    async def revoke_pin(self, pin_id: CheckinPinId, *, at: datetime) -> bool:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                """
                UPDATE checkin_pins
                SET revoked_at = COALESCE(revoked_at, %(at)s)
                WHERE id = %(id)s
                """,
                {"id": pin_id, "at": at},
            )
            return cursor.rowcount > 0

    async def find_active_pin_by_hash(self, pin_hash: str, *, now: datetime) -> StoredCheckinPin | None:
        async with self._db.connection() as conn:
            found = await fetch_all(
                conn,
                """
                SELECT id, pin_hash, label, created_by_email, created_at, expires_at, revoked_at
                FROM checkin_pins
                WHERE pin_hash = %(pin_hash)s AND revoked_at IS NULL AND expires_at > %(now)s
                """,
                {"pin_hash": pin_hash, "now": now},
            )
        rows = _stored_pin_rows.validate_python(found)
        return rows[0].to_stored() if rows else None

    async def find_active_pin_by_id(self, pin_id: CheckinPinId, *, now: datetime) -> StoredCheckinPin | None:
        async with self._db.connection() as conn:
            found = await fetch_all(
                conn,
                """
                SELECT id, pin_hash, label, created_by_email, created_at, expires_at, revoked_at
                FROM checkin_pins
                WHERE id = %(id)s AND revoked_at IS NULL AND expires_at > %(now)s
                """,
                {"id": pin_id, "now": now},
            )
        rows = _stored_pin_rows.validate_python(found)
        return rows[0].to_stored() if rows else None

    async def build_snapshot(self, *, operator_label: str, now: datetime) -> CheckinSnapshot:
        async with self._db.connection() as conn:
            raw_families = await fetch_all(
                conn,
                """
                SELECT id, invite_code, qr_token, label, list_status, group_name, max_slots
                FROM guest_families
                WHERE list_status IN ('invited', 'waitlist')
                ORDER BY list_status ASC, label ASC, id ASC
                """,
                {},
            )
            raw_members = await fetch_all(
                conn,
                """
                SELECT
                    m.id,
                    m.family_id,
                    m.full_name,
                    m.phone,
                    m.age_bracket,
                    m.is_head,
                    m.rsvp_status,
                    m.dietary_restrictions,
                    COALESCE(latest.action = 'check_in', FALSE) AS checked_in,
                    latest.occurred_at AS last_event_at
                FROM guest_members AS m
                JOIN guest_families AS f ON f.id = m.family_id
                LEFT JOIN (
                    SELECT DISTINCT ON (member_id) member_id, action, occurred_at
                    FROM checkin_events
                    WHERE member_id IS NOT NULL
                    ORDER BY member_id, occurred_at DESC, event_id DESC
                ) AS latest ON latest.member_id = m.id
                WHERE f.list_status IN ('invited', 'waitlist')
                ORDER BY m.family_id ASC, m.is_head DESC, m.created_at ASC, m.id ASC
                """,
                {},
            )
            raw_exceptional = await fetch_all(
                conn,
                """
                SELECT
                    event_id, family_id, member_id, action,
                    exceptional_name, exceptional_notes,
                    device_id, operator_label, occurred_at, synced_at
                FROM checkin_events
                WHERE action = 'exceptional_entry'
                ORDER BY occurred_at DESC, event_id DESC
                LIMIT 500
                """,
                {},
            )

        members_by_family: dict[UUID, list[CheckinSnapshotMember]] = defaultdict(list)
        for member_row in _member_rows.validate_python(raw_members):
            members_by_family[member_row.family_id].append(member_row.to_member())

        families = tuple(
            CheckinSnapshotFamily(
                id=GuestFamilyId(row.id),
                invite_code=row.invite_code,
                qr_code_hash=qr_payload_hash(row.qr_token),
                label=row.label,
                list_status=row.list_status,
                group_name=row.group_name,
                max_slots=row.max_slots,
                members=tuple(members_by_family.get(row.id, ())),
            )
            for row in _family_rows.validate_python(raw_families)
        )
        return CheckinSnapshot(
            server_time=now,
            operator_label=operator_label,
            families=families,
            exceptional_entries=tuple(row.to_event() for row in _event_rows.validate_python(raw_exceptional)),
        )

    async def sync_events(
        self,
        events: Sequence[SyncCheckinEventInput],
        *,
        operator_label: str,
        since: datetime | None,
        now: datetime,
    ) -> CheckinSyncOutcome:
        accepted: list[CheckinEventId] = []
        unknown_members: list[GuestMemberId] = []
        member_ids = sorted({event.member_id for event in events if event.member_id is not None})

        async with self._db.transaction() as conn:
            member_families: dict[GuestMemberId, GuestFamilyId] = {}
            if member_ids:
                raw_pairs = await fetch_all(
                    conn,
                    "SELECT id, family_id FROM guest_members WHERE id = ANY(%(ids)s)",
                    {"ids": member_ids},
                )
                for pair in _member_family_rows.validate_python(raw_pairs):
                    member_families[GuestMemberId(pair.id)] = GuestFamilyId(pair.family_id)

            for event in events:
                if event.action is CheckinAction.EXCEPTIONAL_ENTRY or event.member_id is None:
                    family_id: GuestFamilyId | None = None
                    member_id: GuestMemberId | None = None
                else:
                    resolved_family = member_families.get(event.member_id)
                    if resolved_family is None:
                        unknown_members.append(event.member_id)
                        accepted.append(event.event_id)
                        continue
                    family_id = resolved_family
                    member_id = event.member_id

                _ = await conn.execute(
                    """
                    INSERT INTO checkin_events (
                        event_id, family_id, member_id, action,
                        exceptional_name, exceptional_notes,
                        device_id, operator_label, occurred_at, synced_at
                    )
                    VALUES (
                        %(event_id)s, %(family_id)s, %(member_id)s, %(action)s,
                        %(exceptional_name)s, %(exceptional_notes)s,
                        %(device_id)s, %(operator_label)s, %(occurred_at)s, %(synced_at)s
                    )
                    ON CONFLICT (event_id) DO NOTHING
                    """,
                    {
                        "event_id": event.event_id,
                        "family_id": family_id,
                        "member_id": member_id,
                        "action": event.action.value,
                        "exceptional_name": event.exceptional_name,
                        "exceptional_notes": event.exceptional_notes,
                        "device_id": event.device_id,
                        "operator_label": operator_label,
                        "occurred_at": event.occurred_at,
                        "synced_at": now,
                    },
                )
                accepted.append(event.event_id)

            if since is not None:
                raw_delta = await fetch_all(
                    conn,
                    """
                    SELECT
                        event_id, family_id, member_id, action,
                        exceptional_name, exceptional_notes,
                        device_id, operator_label, occurred_at, synced_at
                    FROM checkin_events
                    WHERE synced_at >= %(since)s::timestamptz - make_interval(secs => %(overlap)s)
                    ORDER BY synced_at DESC, event_id DESC
                    LIMIT %(limit)s
                    """,
                    {"since": since, "overlap": _DELTA_OVERLAP_SECONDS, "limit": _DELTA_LIMIT + 1},
                )
            else:
                raw_delta = await fetch_all(
                    conn,
                    """
                    SELECT
                        event_id, family_id, member_id, action,
                        exceptional_name, exceptional_notes,
                        device_id, operator_label, occurred_at, synced_at
                    FROM checkin_events
                    ORDER BY synced_at DESC, event_id DESC
                    LIMIT %(limit)s
                    """,
                    {"limit": _DELTA_LIMIT + 1},
                )

        return CheckinSyncOutcome(
            accepted_ids=tuple(accepted),
            delta_events=tuple(row.to_event() for row in _event_rows.validate_python(raw_delta[:_DELTA_LIMIT])),
            delta_truncated=len(raw_delta) > _DELTA_LIMIT,
            unknown_members=tuple(unknown_members),
        )

    async def summary(self, *, recent_limit: int = 50) -> CheckinSummary:
        async with self._db.connection() as conn:
            counts_raw = await fetch_all(
                conn,
                """
                SELECT
                    COUNT(*) FILTER (WHERE f.list_status = 'invited') AS total_invited_members,
                    COUNT(*) FILTER (
                        WHERE f.list_status = 'invited' AND m.rsvp_status = 'confirmed'
                    ) AS expected_confirmed_members,
                    COUNT(*) FILTER (WHERE latest.action = 'check_in') AS checked_in_members
                FROM guest_members AS m
                JOIN guest_families AS f ON f.id = m.family_id
                LEFT JOIN (
                    SELECT DISTINCT ON (member_id) member_id, action
                    FROM checkin_events
                    WHERE member_id IS NOT NULL
                    ORDER BY member_id, occurred_at DESC, event_id DESC
                ) AS latest ON latest.member_id = m.id
                WHERE f.list_status <> 'archived'
                """,
                {},
            )
            exc_count_raw = await fetch_all(
                conn,
                "SELECT COUNT(*) AS total FROM checkin_events WHERE action = 'exceptional_entry'",
                {},
            )
            exc_raw = await fetch_all(
                conn,
                """
                SELECT
                    event_id, family_id, member_id, action,
                    exceptional_name, exceptional_notes,
                    device_id, operator_label, occurred_at, synced_at
                FROM checkin_events
                WHERE action = 'exceptional_entry'
                ORDER BY occurred_at DESC, event_id DESC
                LIMIT 200
                """,
                {},
            )
            recent_raw = await fetch_all(
                conn,
                """
                SELECT
                    event_id, family_id, member_id, action,
                    exceptional_name, exceptional_notes,
                    device_id, operator_label, occurred_at, synced_at
                FROM checkin_events
                ORDER BY synced_at DESC, event_id DESC
                LIMIT %(limit)s
                """,
                {"limit": recent_limit},
            )

        counts = _summary_rows.validate_python(counts_raw)[0]
        exc_count = _count_rows.validate_python(exc_count_raw)[0].total
        return CheckinSummary(
            checked_in_members=counts.checked_in_members,
            expected_confirmed_members=counts.expected_confirmed_members,
            total_invited_members=counts.total_invited_members,
            exceptional_count=exc_count,
            exceptional_entries=tuple(row.to_event() for row in _event_rows.validate_python(exc_raw)),
            recent_events=tuple(row.to_event() for row in _event_rows.validate_python(recent_raw)),
        )


def qr_payload_hash(qr_token: str) -> str:
    return hashlib.sha256(f"{_QR_PREFIX}{qr_token}".encode()).hexdigest()
