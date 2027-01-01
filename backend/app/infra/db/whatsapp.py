"""Persistência do histórico de disparos WhatsApp e opt-out no PostgreSQL."""

from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.guests import GuestFamilyId, GuestMemberId, RsvpRoundId
from app.domain.whatsapp import (
    NewWhatsAppMessage,
    WhatsAppMessage,
    WhatsAppMessageCursor,
    WhatsAppMessageId,
    WhatsAppMessageStatus,
    WhatsAppTemplate,
    WhatsAppTriggerType,
)
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.infra.db.database import Database
    from app.infra.db.rows import Param

_SELECT_JOINED: Final = SQL(
    "SELECT m.id, m.family_id, m.member_id, m.round_id, f.label AS family_label, "
    "gm.full_name AS member_name, m.template_name, m.phone, m.trigger_type, "
    "m.meta_message_id, m.status, m.error_detail, m.created_at, m.updated_at "
    "FROM whatsapp_messages AS m "
    "JOIN guest_families AS f ON f.id = m.family_id "
    "JOIN guest_members AS gm ON gm.id = m.member_id"
)

_UPDATE_STATUS_SQL: Final = SQL(
    "UPDATE whatsapp_messages SET status = %(status)s, "
    "error_detail = COALESCE(%(error_detail)s, error_detail), updated_at = %(at)s "
    "WHERE (meta_message_id = %(meta_id)s OR id = %(message_id)s) AND ("
    "CASE status WHEN 'queued' THEN 0 WHEN 'sent' THEN 1 WHEN 'delivered' THEN 2 WHEN 'read' THEN 3 ELSE 4 END"
    ") <= %(rank)s"
)


# Só sai de `queued`: um aviso da Meta pode ter chegado antes da resposta do envio.
_SEND_RESULT_SQL: Final = SQL(
    "UPDATE whatsapp_messages SET meta_message_id = %(meta_id)s, "
    "status = CASE WHEN status = 'queued' THEN %(status)s ELSE status END, "
    "error_detail = CASE WHEN status = 'queued' THEN %(error_detail)s ELSE error_detail END, "
    "updated_at = GREATEST(updated_at, %(at)s) "
    "WHERE id = %(id)s"
)


class _MessageRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: UUID
    family_id: UUID
    member_id: UUID
    round_id: UUID | None
    family_label: str
    member_name: str
    template_name: WhatsAppTemplate
    phone: str
    trigger_type: WhatsAppTriggerType
    meta_message_id: str | None
    status: WhatsAppMessageStatus
    error_detail: str | None
    created_at: datetime
    updated_at: datetime

    def to_message(self) -> WhatsAppMessage:
        return WhatsAppMessage(
            id=WhatsAppMessageId(self.id),
            family_id=GuestFamilyId(self.family_id),
            member_id=GuestMemberId(self.member_id),
            round_id=RsvpRoundId(self.round_id) if self.round_id else None,
            family_label=self.family_label,
            member_name=self.member_name,
            template_name=self.template_name,
            phone=self.phone,
            trigger_type=self.trigger_type,
            meta_message_id=self.meta_message_id,
            status=self.status,
            error_detail=self.error_detail,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


_rows: TypeAdapter[list[_MessageRow]] = TypeAdapter(list[_MessageRow])


class PostgresWhatsAppRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def record_message(self, message: NewWhatsAppMessage) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "INSERT INTO whatsapp_messages (id, family_id, member_id, round_id, template_name, phone, "
                "trigger_type, meta_message_id, status, error_detail, created_at, updated_at) "
                "VALUES (%(id)s, %(family_id)s, %(member_id)s, %(round_id)s, %(template_name)s, %(phone)s, "
                "%(trigger_type)s, %(meta_message_id)s, %(status)s, %(error_detail)s, %(at)s, %(at)s)",
                {
                    "id": message.id,
                    "family_id": message.family_id,
                    "member_id": message.member_id,
                    "round_id": message.round_id,
                    "template_name": message.template_name.value,
                    "phone": message.phone,
                    "trigger_type": message.trigger_type.value,
                    "meta_message_id": message.meta_message_id,
                    "status": message.status.value,
                    "error_detail": message.error_detail,
                    "at": message.created_at,
                },
            )

    async def record_send_result(
        self,
        message_id: WhatsAppMessageId,
        *,
        status: WhatsAppMessageStatus,
        meta_message_id: str | None,
        error_detail: str | None,
        at: datetime,
    ) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                _SEND_RESULT_SQL,
                {
                    "id": message_id,
                    "meta_id": meta_message_id,
                    "status": status.value,
                    "error_detail": error_detail,
                    "at": at,
                },
            )

    async def update_status_by_meta_id(
        self,
        meta_message_id: str,
        *,
        message_id: WhatsAppMessageId | None = None,
        status: WhatsAppMessageStatus,
        error_detail: str | None,
        at: datetime,
    ) -> bool:
        target_rank = _rank(status)
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                _UPDATE_STATUS_SQL,
                {
                    "meta_id": meta_message_id,
                    "message_id": message_id,
                    "status": status.value,
                    "error_detail": error_detail,
                    "at": at,
                    "rank": target_rank,
                },
            )
            return cursor.rowcount == 1

    async def list_messages(
        self,
        *,
        before: WhatsAppMessageCursor | None,
        limit: int,
        family_id: GuestFamilyId | None = None,
        status: WhatsAppMessageStatus | None = None,
    ) -> tuple[WhatsAppMessage, ...]:
        clauses: list[SQL] = []
        params: dict[str, Param] = {"n": limit}
        if family_id is not None:
            clauses.append(SQL("m.family_id = %(family_id)s"))
            params["family_id"] = family_id
        if status is not None:
            clauses.append(SQL("m.status = %(status)s"))
            params["status"] = status.value
        if before is not None:
            clauses.append(SQL("(m.created_at, m.id) < (%(before_at)s, %(before_id)s)"))
            params["before_at"] = before.created_at
            params["before_id"] = before.id
        where = SQL(" WHERE ") + SQL(" AND ").join(clauses) if clauses else SQL("")
        statement = _SELECT_JOINED + where + SQL(" ORDER BY m.created_at DESC, m.id DESC LIMIT %(n)s")
        async with self._database.connection() as connection:
            rows = await fetch_all(connection, statement, params)
        return tuple(row.to_message() for row in _rows.validate_python(rows))

    async def mark_opt_out_by_phone(self, phones: Sequence[str], *, at: datetime) -> int:
        if not phones:
            return 0
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE guest_members SET whatsapp_opt_out = TRUE, updated_at = %(at)s "
                "WHERE phone = ANY(%(phones)s) AND whatsapp_opt_out = FALSE",
                {"phones": list(phones), "at": at},
            )
            return cursor.rowcount


def _rank(status: WhatsAppMessageStatus) -> int:
    return {
        WhatsAppMessageStatus.QUEUED: 0,
        WhatsAppMessageStatus.SENT: 1,
        WhatsAppMessageStatus.DELIVERED: 2,
        WhatsAppMessageStatus.READ: 3,
        WhatsAppMessageStatus.FAILED: 4,
    }[status]
