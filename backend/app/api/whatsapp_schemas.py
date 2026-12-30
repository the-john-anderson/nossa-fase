"""Esquemas de resposta e cursor de paginação das rotas de WhatsApp."""

from datetime import UTC, datetime, timedelta
from typing import Final, Self
from uuid import UUID

from app.domain.errors import FieldError, InvalidInputError
from app.domain.models import DomainModel
from app.domain.whatsapp import (
    WhatsAppMessage,
    WhatsAppMessageCursor,
    WhatsAppMessageId,
    WhatsAppMessagesPage,
    WhatsAppMessageStatus,
    WhatsAppProviderKind,
    WhatsAppTemplate,
    WhatsAppTriggerType,
)

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_CURSOR_MICROS: Final = 253_402_300_799_999_999


def format_whatsapp_cursor(cursor: WhatsAppMessageCursor) -> str:
    delta = cursor.created_at.astimezone(UTC) - _EPOCH
    micros = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    return f"{micros}_{cursor.id}"


def parse_whatsapp_cursor(raw: str) -> WhatsAppMessageCursor:
    stamp, sep, raw_id = raw.partition("_")
    if not sep or not (stamp.isascii() and stamp.isdigit()):
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),))
    micros = int(stamp)
    if micros > _MAX_CURSOR_MICROS:
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),))
    try:
        message_id = WhatsAppMessageId(UUID(raw_id))
    except ValueError:
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),)) from None
    return WhatsAppMessageCursor(created_at=_EPOCH + timedelta(microseconds=micros), id=message_id)


class WhatsAppMessageView(DomainModel):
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

    @classmethod
    def build(cls, message: WhatsAppMessage) -> Self:
        return cls(
            id=message.id,
            family_id=message.family_id,
            member_id=message.member_id,
            round_id=message.round_id,
            family_label=message.family_label,
            member_name=message.member_name,
            template_name=message.template_name,
            phone=message.phone,
            trigger_type=message.trigger_type,
            meta_message_id=message.meta_message_id,
            status=message.status,
            error_detail=message.error_detail,
            created_at=message.created_at,
            updated_at=message.updated_at,
        )


class AdminWhatsAppMessagesView(DomainModel):
    provider: WhatsAppProviderKind
    messages: tuple[WhatsAppMessageView, ...]
    next_before: str | None

    @classmethod
    def build(cls, page: WhatsAppMessagesPage) -> Self:
        return cls(
            provider=page.provider,
            messages=tuple(WhatsAppMessageView.build(item) for item in page.messages),
            next_before=format_whatsapp_cursor(page.next_before) if page.next_before else None,
        )
