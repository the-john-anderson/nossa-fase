"""Domínio de disparos de WhatsApp via Meta Cloud API, alertas automáticos e webhooks."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, NewType
from uuid import UUID

from pydantic import StringConstraints

from app.domain.guests import GuestFamilyId, GuestMemberId, RsvpRoundId
from app.domain.models import DomainModel, Phone

WhatsAppMessageId = NewType("WhatsAppMessageId", UUID)

type WhatsAppProviderKind = Literal["mock", "meta"]


class WhatsAppTemplate(StrEnum):
    CONVITE_INICIAL = "convite_inicial"
    LEMBRETE_RODADA = "lembrete_rodada"
    VESPERA_QRCODE = "vespera_qrcode"
    ALERTA_ACOMPANHANTE_RECUSADO = "alerta_acompanhante_recusado"


class WhatsAppCampaignTemplate(StrEnum):
    CONVITE_INICIAL = "convite_inicial"
    LEMBRETE_RODADA = "lembrete_rodada"
    VESPERA_QRCODE = "vespera_qrcode"


class WhatsAppTriggerType(StrEnum):
    MANUAL_CAMPAIGN = "manual_campaign"
    AUTO_COMPANION_DECLINED = "auto_companion_declined"
    EVE_QR_CODE = "eve_qr_code"


class WhatsAppMessageStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"


class WhatsAppRecipientFilter(StrEnum):
    ALL_INVITED = "all_invited"
    PENDING_IN_ROUND = "pending_in_round"
    CONFIRMED = "confirmed"


class WhatsAppMessageCursor(DomainModel):
    created_at: datetime
    id: WhatsAppMessageId


class WhatsAppMessage(DomainModel):
    id: WhatsAppMessageId
    family_id: GuestFamilyId
    member_id: GuestMemberId
    round_id: RsvpRoundId | None = None
    family_label: str
    member_name: str
    template_name: WhatsAppTemplate
    phone: Phone
    trigger_type: WhatsAppTriggerType
    meta_message_id: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = None
    status: WhatsAppMessageStatus
    error_detail: Annotated[str, StringConstraints(max_length=500)] | None = None
    created_at: datetime
    updated_at: datetime


class NewWhatsAppMessage(DomainModel):
    id: WhatsAppMessageId
    family_id: GuestFamilyId
    member_id: GuestMemberId
    round_id: RsvpRoundId | None = None
    template_name: WhatsAppTemplate
    phone: Phone
    trigger_type: WhatsAppTriggerType
    meta_message_id: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = None
    status: WhatsAppMessageStatus
    error_detail: Annotated[str, StringConstraints(max_length=500)] | None = None
    created_at: datetime


class DispatchWhatsAppCampaign(DomainModel):
    template_name: WhatsAppCampaignTemplate
    recipient_filter: WhatsAppRecipientFilter = WhatsAppRecipientFilter.ALL_INVITED
    include_qr_image_header: bool = False


class DispatchWhatsAppResult(DomainModel):
    template_name: WhatsAppTemplate
    trigger_type: WhatsAppTriggerType
    round_id: RsvpRoundId
    targeted: int
    sent: int
    failed: int
    skipped_declined: int
    skipped_opt_out: int
    skipped_no_phone: int


class WhatsAppSendRequest(DomainModel):
    message_id: WhatsAppMessageId
    phone: Phone
    template_name: WhatsAppTemplate
    body_parameters: tuple[str, ...]
    invite_url: str
    header_image_png: bytes | None = None


class WhatsAppSendResult(DomainModel):
    meta_message_id: Annotated[str, StringConstraints(min_length=1, max_length=160)]


class WhatsAppStatusUpdate(DomainModel):
    meta_message_id: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    # O nosso id, que a Meta devolve no aviso. Acha a mensagem mesmo antes de o id da Meta ser gravado.
    message_id: WhatsAppMessageId | None = None
    status: WhatsAppMessageStatus
    error_detail: Annotated[str, StringConstraints(max_length=500)] | None = None


class WhatsAppWebhookPayload(DomainModel):
    status_updates: tuple[WhatsAppStatusUpdate, ...] = ()
    opt_out_phones: tuple[Phone, ...] = ()


class WhatsAppMessagesPage(DomainModel):
    provider: WhatsAppProviderKind
    messages: tuple[WhatsAppMessage, ...]
    next_before: WhatsAppMessageCursor | None = None
