"""Casos de uso de disparo manual, alerta automático ao chefe e webhook do WhatsApp."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from uuid import uuid7

from app.domain.errors import StorageError, WhatsAppDeliveryError
from app.domain.guests import (
    GuestFamily,
    GuestFamilyId,
    GuestListStatus,
    GuestMember,
    RsvpDeclineNotice,
    RsvpRound,
    RsvpStatus,
)
from app.domain.whatsapp import (
    DispatchWhatsAppCampaign,
    DispatchWhatsAppResult,
    NewWhatsAppMessage,
    WhatsAppCampaignTemplate,
    WhatsAppMessageCursor,
    WhatsAppMessageId,
    WhatsAppMessagesPage,
    WhatsAppMessageStatus,
    WhatsAppProviderKind,
    WhatsAppRecipientFilter,
    WhatsAppSendRequest,
    WhatsAppTemplate,
    WhatsAppTriggerType,
    WhatsAppWebhookPayload,
)

if TYPE_CHECKING:
    from app.domain.ports import GuestRepository, QrCodeRenderer, WhatsAppGateway, WhatsAppRepository

logger = logging.getLogger(__name__)

_DEFAULT_SITE_URL: Final = "https://nossafase.live"
_QR_PREFIX: Final = "NF1:"
_FINISH_ALERTS_SECONDS: Final = 5.0


@dataclass
class _SkipCounts:
    declined: int = 0
    opt_out: int = 0
    no_phone: int = 0


@dataclass(frozen=True, slots=True)
class _DispatchSpec:
    family: GuestFamily
    member: GuestMember
    active_round: RsvpRound
    template: WhatsAppTemplate
    trigger: WhatsAppTriggerType
    body_parameters: tuple[str, ...]
    header_image_png: bytes | None = None


class WhatsAppService:
    def __init__(
        self,
        *,
        guests: GuestRepository,
        messages: WhatsAppRepository,
        gateway: WhatsAppGateway,
        qr: QrCodeRenderer,
        provider: WhatsAppProviderKind,
        site_url: str | None = None,
    ) -> None:
        self._guests: GuestRepository = guests
        self._messages: WhatsAppRepository = messages
        self._gateway: WhatsAppGateway = gateway
        self._qr: QrCodeRenderer = qr
        self._provider: WhatsAppProviderKind = provider
        self._site_url: str = (site_url or _DEFAULT_SITE_URL).rstrip("/")
        self._decline_alerts: asyncio.Queue[tuple[RsvpDeclineNotice, ...]] = asyncio.Queue()

    async def dispatch_campaign(self, command: DispatchWhatsAppCampaign) -> DispatchWhatsAppResult:
        active_round = await self._guests.get_active_round()
        families = await self._guests.list_families(list_status=GuestListStatus.INVITED)
        template = WhatsAppTemplate(command.template_name.value)
        trigger = (
            WhatsAppTriggerType.EVE_QR_CODE
            if command.template_name is WhatsAppCampaignTemplate.VESPERA_QRCODE
            else WhatsAppTriggerType.MANUAL_CAMPAIGN
        )
        include_qr = command.include_qr_image_header and template is WhatsAppTemplate.VESPERA_QRCODE
        skips = _SkipCounts()
        targets = _select_targets(families, command.recipient_filter, active_round, skips)

        sent = 0
        failed = 0
        qr_cache: dict[GuestFamilyId, bytes] = {}
        for family, member in targets:
            qr_bytes = _qr_for_family(family, qr_cache, self._qr) if include_qr else None
            ok = await self._send_and_record(
                _DispatchSpec(
                    family=family,
                    member=member,
                    active_round=active_round,
                    template=template,
                    trigger=trigger,
                    body_parameters=_campaign_parameters(
                        template, member, active_round, self._invite_url(family, member)
                    ),
                    header_image_png=qr_bytes,
                )
            )
            if ok:
                sent += 1
            else:
                failed += 1

        logger.info(
            "whatsapp_campaign_dispatched",
            extra={
                "template": template.value,
                "trigger_type": trigger.value,
                "round_id": str(active_round.id),
                "targeted": len(targets),
                "sent": sent,
                "failed": failed,
            },
        )
        return DispatchWhatsAppResult(
            template_name=template,
            trigger_type=trigger,
            round_id=active_round.id,
            targeted=len(targets),
            sent=sent,
            failed=failed,
            skipped_declined=skips.declined,
            skipped_opt_out=skips.opt_out,
            skipped_no_phone=skips.no_phone,
        )

    def request_decline_alert(self, notices: tuple[RsvpDeclineNotice, ...]) -> None:
        """Agenda o alerta e volta na hora: a recusa já está gravada, e o convidado não espera a Meta."""
        self._decline_alerts.put_nowait(notices)

    async def run_decline_alerts(self) -> None:
        while True:
            notices = await self._decline_alerts.get()
            try:
                await self.notify_companion_declined(notices)
            except StorageError:
                logger.exception("whatsapp_decline_alert_storage_failed")
            finally:
                self._decline_alerts.task_done()

    async def finish_decline_alerts(self) -> None:
        """No desligamento, dá um prazo curto para os alertas já agendados saírem."""
        try:
            async with asyncio.timeout(_FINISH_ALERTS_SECONDS):
                await self._decline_alerts.join()
        except TimeoutError:
            logger.warning("whatsapp_decline_alerts_abandoned", extra={"waiting": self._decline_alerts.qsize()})

    async def notify_companion_declined(self, notices: tuple[RsvpDeclineNotice, ...]) -> None:
        """Dispara alerta imediato ao Chefe da Família quando acompanhante adulto dele mesmo recusa."""
        if not notices:
            return
        active_round = await self._guests.get_active_round()
        families: dict[GuestFamilyId, GuestFamily | None] = {}
        for notice in notices:
            head = notice.head_member
            if head is None or head.phone is None or head.whatsapp_opt_out or head.rsvp_status is RsvpStatus.DECLINED:
                continue
            if notice.family_id not in families:
                families[notice.family_id] = await self._guests.get_family(notice.family_id)
            family = families[notice.family_id]
            if family is None:
                continue
            invite_url = self._invite_url(family, head)
            _ = await self._send_and_record(
                _DispatchSpec(
                    family=family,
                    member=head,
                    active_round=active_round,
                    template=WhatsAppTemplate.ALERTA_ACOMPANHANTE_RECUSADO,
                    trigger=WhatsAppTriggerType.AUTO_COMPANION_DECLINED,
                    body_parameters=(head.full_name, notice.declined_member.full_name, invite_url),
                )
            )

    async def handle_webhook(self, payload: WhatsAppWebhookPayload) -> None:
        now = datetime.now(UTC)
        updated = 0
        for item in payload.status_updates:
            changed = await self._messages.update_status_by_meta_id(
                item.meta_message_id,
                message_id=item.message_id,
                status=item.status,
                error_detail=item.error_detail,
                at=now,
            )
            if changed:
                updated += 1
        opted_out = await self._messages.mark_opt_out_by_phone(payload.opt_out_phones, at=now)
        logger.info(
            "whatsapp_webhook_processed",
            extra={
                "status_updates": len(payload.status_updates),
                "status_applied": updated,
                "opt_outs_applied": opted_out,
            },
        )

    async def list_messages(
        self,
        *,
        before: WhatsAppMessageCursor | None,
        limit: int,
        family_id: GuestFamilyId | None = None,
        status: WhatsAppMessageStatus | None = None,
    ) -> WhatsAppMessagesPage:
        rows = await self._messages.list_messages(before=before, limit=limit + 1, family_id=family_id, status=status)
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cursor = (
            WhatsAppMessageCursor(created_at=page[-1].created_at, id=page[-1].id) if has_more and page else None
        )
        return WhatsAppMessagesPage(provider=self._provider, messages=page, next_before=next_cursor)

    def _invite_url(self, family: GuestFamily, member: GuestMember) -> str:
        return f"{self._site_url}/convite?c={family.invite_code}&m={member.id}"

    async def _send_and_record(self, spec: _DispatchSpec) -> bool:
        if spec.member.phone is None:
            return False
        message_id = WhatsAppMessageId(uuid7())
        context = {"message_id": str(message_id)}
        # Gravada antes do envio: assim nenhuma mensagem sai sem registro, e o aviso da Meta sempre acha a linha dela.
        try:
            await self._messages.record_message(
                NewWhatsAppMessage(
                    id=message_id,
                    family_id=spec.family.id,
                    member_id=spec.member.id,
                    round_id=spec.active_round.id,
                    template_name=spec.template,
                    phone=spec.member.phone,
                    trigger_type=spec.trigger,
                    status=WhatsAppMessageStatus.QUEUED,
                    created_at=datetime.now(UTC),
                )
            )
        except StorageError:
            # Quem foi excluído no meio do disparo cai aqui. Os outros destinatários seguem.
            logger.exception("whatsapp_message_not_recorded", extra=context)
            return False
        invite_url = self._invite_url(spec.family, spec.member)
        try:
            result = await self._gateway.send_template(
                WhatsAppSendRequest(
                    message_id=message_id,
                    phone=spec.member.phone,
                    template_name=spec.template,
                    body_parameters=spec.body_parameters,
                    invite_url=invite_url,
                    header_image_png=spec.header_image_png,
                )
            )
            status = WhatsAppMessageStatus.SENT
            meta_id: str | None = result.meta_message_id
            error_detail: str | None = None
            delivered = True
        except WhatsAppDeliveryError as exc:
            status = WhatsAppMessageStatus.FAILED
            meta_id = None
            error_detail = exc.reason[:500]
            delivered = False
        try:
            await self._messages.record_send_result(
                message_id, status=status, meta_message_id=meta_id, error_detail=error_detail, at=datetime.now(UTC)
            )
        except StorageError:
            # O envio já aconteceu: a linha fica em `queued` até o próximo aviso da Meta.
            logger.exception("whatsapp_send_result_not_recorded", extra=context)
        return delivered


def _select_targets(
    families: tuple[GuestFamily, ...],
    recipient_filter: WhatsAppRecipientFilter,
    active_round: RsvpRound,
    skips: _SkipCounts,
) -> list[tuple[GuestFamily, GuestMember]]:
    targets: list[tuple[GuestFamily, GuestMember]] = []
    for family in families:
        for member in family.members:
            if not _matches_filter(member, recipient_filter, active_round):
                continue
            if member.rsvp_status is RsvpStatus.DECLINED:
                skips.declined += 1
                continue
            if member.whatsapp_opt_out:
                skips.opt_out += 1
                continue
            if member.phone is None:
                skips.no_phone += 1
                continue
            targets.append((family, member))
    return targets


def _matches_filter(member: GuestMember, recipient_filter: WhatsAppRecipientFilter, active_round: RsvpRound) -> bool:
    if recipient_filter is WhatsAppRecipientFilter.CONFIRMED:
        return member.rsvp_status is RsvpStatus.CONFIRMED
    if recipient_filter is WhatsAppRecipientFilter.PENDING_IN_ROUND:
        return member.rsvp_status is RsvpStatus.PENDING or (
            member.rsvp_status is RsvpStatus.CONFIRMED and member.last_confirmed_round_id != active_round.id
        )
    return True


def _campaign_parameters(
    template: WhatsAppTemplate, member: GuestMember, active_round: RsvpRound, invite_url: str
) -> tuple[str, ...]:
    if template is WhatsAppTemplate.LEMBRETE_RODADA:
        return (member.full_name, active_round.name, invite_url)
    return (member.full_name, invite_url)


def _qr_for_family(family: GuestFamily, cache: dict[GuestFamilyId, bytes], qr: QrCodeRenderer) -> bytes:
    cached = cache.get(family.id)
    if cached is not None:
        return cached
    rendered = qr.render_png(f"{_QR_PREFIX}{family.qr_token}")
    cache[family.id] = rendered
    return rendered
