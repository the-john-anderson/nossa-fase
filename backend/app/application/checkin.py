"""Caso de uso do check-in offline na recepção: PINs 24h, snapshot e sincronização idempotente."""

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid7

from app.domain.checkin import (
    CHECKIN_PIN_DIGITS,
    CHECKIN_PIN_TTL,
    CheckinPin,
    CheckinPinId,
    CheckinSession,
    CheckinSnapshot,
    CheckinSummary,
    CheckinSyncResult,
    CreateCheckinPin,
    IssuedCheckinPin,
    StoredCheckinPin,
    SyncCheckinBatch,
)
from app.domain.errors import NotFoundError, UnauthorizedError

if TYPE_CHECKING:
    from pydantic import SecretStr

    from app.domain.ports import CheckinRepository

logger = logging.getLogger(__name__)


class CheckinService:
    def __init__(self, *, repository: CheckinRepository, secret: SecretStr) -> None:
        self._repository: CheckinRepository = repository
        self._secret: bytes = secret.get_secret_value().encode("utf-8")

    async def create_pin(self, command: CreateCheckinPin, *, created_by_email: str) -> IssuedCheckinPin:
        now = datetime.now(UTC)
        pin_id = CheckinPinId(uuid7())
        raw_pin = f"{secrets.randbelow(10**CHECKIN_PIN_DIGITS):0{CHECKIN_PIN_DIGITS}d}"
        pin_hash = self._hash_pin(raw_pin)
        record = await self._repository.create_pin(
            pin_id=pin_id,
            pin_hash=pin_hash,
            label=command.label,
            created_by_email=created_by_email,
            created_at=now,
            expires_at=now + CHECKIN_PIN_TTL,
        )
        logger.info("checkin_pin_created", extra={"pin_id": str(pin_id)})
        return IssuedCheckinPin(pin=raw_pin, record=record)

    async def list_pins(self) -> tuple[CheckinPin, ...]:
        return await self._repository.list_pins()

    async def revoke_pin(self, pin_id: CheckinPinId) -> None:
        revoked = await self._repository.revoke_pin(pin_id, at=datetime.now(UTC))
        if not revoked:
            raise NotFoundError
        logger.info("checkin_pin_revoked", extra={"pin_id": str(pin_id)})

    async def summary(self) -> CheckinSummary:
        return await self._repository.summary()

    async def authenticate_pin(self, raw_pin: str) -> tuple[str, CheckinSession]:
        now = datetime.now(UTC)
        stored = await self._repository.find_active_pin_by_hash(self._hash_pin(raw_pin), now=now)
        if stored is None:
            raise UnauthorizedError
        cookie_value = self._sign_session(stored)
        session = CheckinSession(
            pin_id=stored.pin.id,
            operator_label=stored.pin.label,
            expires_at=stored.pin.expires_at,
        )
        logger.info("checkin_pin_authenticated", extra={"pin_id": str(stored.pin.id)})
        return cookie_value, session

    async def verify_session(self, cookie_value: str | None) -> CheckinSession:
        if not cookie_value or "." not in cookie_value:
            raise UnauthorizedError
        raw_id, _, signature = cookie_value.partition(".")
        try:
            pin_id = CheckinPinId(UUID(raw_id))
        except ValueError:
            raise UnauthorizedError from None
        stored = await self._repository.find_active_pin_by_id(pin_id, now=datetime.now(UTC))
        if stored is None:
            raise UnauthorizedError
        expected = self._session_signature(stored)
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise UnauthorizedError
        return CheckinSession(
            pin_id=stored.pin.id,
            operator_label=stored.pin.label,
            expires_at=stored.pin.expires_at,
        )

    async def snapshot(self, cookie_value: str | None) -> CheckinSnapshot:
        session = await self.verify_session(cookie_value)
        return await self._repository.build_snapshot(operator_label=session.operator_label, now=datetime.now(UTC))

    async def sync(self, cookie_value: str | None, batch: SyncCheckinBatch) -> CheckinSyncResult:
        session = await self.verify_session(cookie_value)
        now = datetime.now(UTC)
        outcome = await self._repository.sync_events(
            batch.events,
            operator_label=session.operator_label,
            since=batch.since,
            now=now,
        )
        if outcome.unknown_members:
            logger.warning(
                "checkin_sync_unknown_members",
                extra={"pin_id": str(session.pin_id), "count": len(outcome.unknown_members)},
            )
        logger.info(
            "checkin_synced",
            extra={
                "pin_id": str(session.pin_id),
                "received": len(batch.events),
                "accepted": len(outcome.accepted_ids),
                "delta": len(outcome.delta_events),
            },
        )
        return CheckinSyncResult(
            accepted_ids=outcome.accepted_ids,
            delta_events=outcome.delta_events,
            delta_truncated=outcome.delta_truncated,
            server_time=now,
        )

    def _hash_pin(self, raw_pin: str) -> str:
        return hmac.new(self._secret, f"checkin-pin:{raw_pin}".encode(), hashlib.sha256).hexdigest()

    def _sign_session(self, stored: StoredCheckinPin) -> str:
        return f"{stored.pin.id}.{self._session_signature(stored)}"

    def _session_signature(self, stored: StoredCheckinPin) -> str:
        message = f"checkin-session:{stored.pin.id}:{stored.pin_hash}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()
