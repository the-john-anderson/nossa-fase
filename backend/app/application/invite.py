"""Sessão do convidado em /convite, confirmação de presença (RSVP) e QR Code."""

import hashlib
import hmac
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from app.domain.errors import NotFoundError, UnauthorizedError
from app.domain.guests import (
    EventInfo,
    GuestFamily,
    GuestFamilyId,
    GuestListStatus,
    InviteSession,
    RsvpDeclineNotice,
    SubmitRsvp,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import SecretStr

    from app.domain.ports import GuestRepository, QrCodeRenderer

logger = logging.getLogger(__name__)

# Cookie de sessão do convidado vale até o dia seguinte à festa (30/05/2027 23:59:59 BRT = 31/05/2027 02:59:59 UTC).
GUEST_SESSION_EXPIRES: Final = datetime(2027, 5, 31, 2, 59, 59, tzinfo=UTC)
_QR_PREFIX: Final = "NF1:"

# Só agenda o aviso e nunca espera: a resposta do convidado não depende do WhatsApp.
type DeclineNoticeHook = Callable[[tuple[RsvpDeclineNotice, ...]], None]


class InviteService:
    def __init__(
        self,
        *,
        guests: GuestRepository,
        qr: QrCodeRenderer,
        event_info: EventInfo,
        secret: SecretStr,
        on_decline_notices: DeclineNoticeHook | None = None,
    ) -> None:
        self._guests: GuestRepository = guests
        self._qr: QrCodeRenderer = qr
        self._event_info: EventInfo = event_info
        self._secret: bytes = secret.get_secret_value().encode("utf-8")
        self._on_decline_notices: DeclineNoticeHook | None = on_decline_notices

    async def enter(self, invite_code: str) -> tuple[str, InviteSession]:
        family = await self._guests.get_family_by_invite_code(invite_code)
        if family is None or family.list_status is not GuestListStatus.INVITED:
            raise NotFoundError
        token = self._sign(family)
        session = await self._build_session(family)
        logger.info("guest_invite_entered", extra={"family_id": str(family.id)})
        return token, session

    async def authenticate(self, cookie_value: str | None) -> GuestFamily:
        if not cookie_value or "." not in cookie_value:
            raise UnauthorizedError
        raw_id, _, signature = cookie_value.partition(".")
        try:
            family_id = GuestFamilyId(UUID(raw_id))
        except ValueError:
            raise UnauthorizedError from None
        family = await self._guests.get_family(family_id)
        if family is None or family.list_status is not GuestListStatus.INVITED:
            raise UnauthorizedError
        expected = self._signature(family)
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise UnauthorizedError
        return family

    async def get_session(self, cookie_value: str | None) -> InviteSession:
        family = await self.authenticate(cookie_value)
        return await self._build_session(family)

    async def submit_rsvp(self, cookie_value: str | None, command: SubmitRsvp) -> InviteSession:
        family = await self.authenticate(cookie_value)
        active_round = await self._guests.get_active_round()
        outcome = await self._guests.submit_rsvp(
            family.id, command, active_round_id=active_round.id, at=datetime.now(UTC)
        )
        if outcome is None:
            raise UnauthorizedError
        logger.info(
            "guest_rsvp_submitted",
            extra={
                "family_id": str(family.id),
                "responses": len(command.responses),
                "new_companions": len(command.new_companions),
                "decline_notices": [
                    {
                        "declined_member_id": str(notice.declined_member.id),
                        "head_member_id": str(notice.head_member.id) if notice.head_member else None,
                    }
                    for notice in outcome.decline_notices
                ],
            },
        )
        if outcome.decline_notices and self._on_decline_notices is not None:
            self._on_decline_notices(outcome.decline_notices)
        return await self._build_session(outcome.family)

    async def qr_png(self, cookie_value: str | None) -> bytes:
        family = await self.authenticate(cookie_value)
        return self._qr.render_png(f"{_QR_PREFIX}{family.qr_token}")

    async def qr_svg(self, cookie_value: str | None) -> bytes:
        family = await self.authenticate(cookie_value)
        return self._qr.render_svg(f"{_QR_PREFIX}{family.qr_token}")

    async def _build_session(self, family: GuestFamily) -> InviteSession:
        settings = await self._guests.get_settings()
        active_round = await self._guests.get_active_round()
        return InviteSession(
            family=family,
            active_round=active_round,
            settings=settings,
            event_info=self._event_info,
        )

    def _sign(self, family: GuestFamily) -> str:
        return f"{family.id}.{self._signature(family)}"

    def _signature(self, family: GuestFamily) -> str:
        message = f"guest-session:{family.id}:{family.qr_token}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()
