"""Modelos de domínio para o check-in offline da recepção (PINs temporários e eventos idempotentes)."""

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Final, LiteralString, NewType, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, Field, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

from app.domain.guests import AgeBracket, GuestFamilyId, GuestListStatus, GuestMemberId, RsvpStatus
from app.domain.models import DomainModel

CheckinPinId = NewType("CheckinPinId", UUID)
CheckinEventId = NewType("CheckinEventId", UUID)

CHECKIN_PIN_TTL: Final = timedelta(hours=24)
CHECKIN_PIN_DIGITS: Final = 8
MAX_SYNC_EVENTS: Final = 25
_MAX_EXCEPTIONAL_NAME: Final = 120
_MAX_EXCEPTIONAL_NOTES: Final = 300

_PIN_DIGITS_RE: Final = re.compile(r"^[0-9]{8}$")
_CONTROL_RE: Final = re.compile(r"[\x00-\x1f\x7f]")


def _fail(code: LiteralString, message: LiteralString) -> None:
    raise PydanticCustomError(code, message)


def _normalize_single_line(value: str, *, max_length: int, message: LiteralString) -> str:
    cleaned = " ".join(_CONTROL_RE.sub(" ", value).split())
    if not cleaned or len(cleaned) > max_length:
        _fail("plain_text", message)
    return cleaned


def _normalize_pin_label(value: str) -> str:
    return _normalize_single_line(value, max_length=80, message="Informe um nome curto para o PIN (até 80 caracteres).")


def _normalize_device_id(value: str) -> str:
    return _normalize_single_line(value, max_length=80, message="Identificador de aparelho inválido.")


def _normalize_pin(value: str) -> str:
    digits = re.sub(r"[\s-]+", "", value)
    if not _PIN_DIGITS_RE.fullmatch(digits):
        _fail("checkin_pin", "Digite o PIN de 8 dígitos.")
    return digits


def _normalize_exceptional_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(_CONTROL_RE.sub(" ", value).split())
    if not cleaned:
        return None
    if len(cleaned) > _MAX_EXCEPTIONAL_NAME:
        _fail("plain_text", "O nome não pode passar de 120 caracteres.")
    return cleaned


def _normalize_exceptional_notes(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(_CONTROL_RE.sub(" ", value).split())
    if not cleaned:
        return None
    if len(cleaned) > _MAX_EXCEPTIONAL_NOTES:
        _fail("plain_text", "As observações não podem passar de 300 caracteres.")
    return cleaned


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _to_utc_optional(value: datetime | None) -> datetime | None:
    return value.astimezone(UTC) if value is not None else None


PinLabel = Annotated[str, StringConstraints(max_length=80), AfterValidator(_normalize_pin_label)]
DeviceId = Annotated[str, StringConstraints(max_length=80), AfterValidator(_normalize_device_id)]
PinInput = Annotated[str, StringConstraints(max_length=24), AfterValidator(_normalize_pin)]
ExceptionalName = Annotated[
    Annotated[str, StringConstraints(max_length=120)] | None,
    AfterValidator(_normalize_exceptional_name),
]
ExceptionalNotes = Annotated[
    Annotated[str, StringConstraints(max_length=300)] | None,
    AfterValidator(_normalize_exceptional_notes),
]
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
OptionalUtcDatetime = Annotated[AwareDatetime | None, AfterValidator(_to_utc_optional)]


class CheckinAction(StrEnum):
    CHECK_IN = "check_in"
    UNDO_CHECK_IN = "undo_check_in"
    EXCEPTIONAL_ENTRY = "exceptional_entry"


class CreateCheckinPin(DomainModel):
    label: PinLabel


class VerifyCheckinPin(DomainModel):
    pin: PinInput


class CheckinPin(DomainModel):
    id: CheckinPinId
    label: str
    created_by_email: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None


class StoredCheckinPin(DomainModel):
    pin: CheckinPin
    pin_hash: str


class IssuedCheckinPin(DomainModel):
    pin: str
    record: CheckinPin


class CheckinSession(DomainModel):
    pin_id: CheckinPinId
    operator_label: str
    expires_at: datetime


class SyncCheckinEventInput(DomainModel):
    event_id: CheckinEventId
    action: CheckinAction
    family_id: GuestFamilyId | None = None
    member_id: GuestMemberId | None = None
    exceptional_name: ExceptionalName = None
    exceptional_notes: ExceptionalNotes = None
    device_id: DeviceId
    occurred_at: UtcDatetime

    @model_validator(mode="after")
    def _check_action_fields(self) -> Self:
        if self.action is CheckinAction.EXCEPTIONAL_ENTRY:
            if self.exceptional_name is None:
                _fail("plain_text", "Informe o nome de quem entrou excepcionalmente.")
            if self.member_id is not None or self.family_id is not None:
                _fail("plain_text", "Entrada excepcional não deve apontar para um convidado cadastrado.")
        else:
            if self.member_id is None:
                _fail("plain_text", "Informe o convidado para registrar ou desfazer a chegada.")
            if self.exceptional_name is not None:
                _fail("plain_text", "Nome excepcional só vale para entrada excepcional.")
        return self


class SyncCheckinBatch(DomainModel):
    events: Annotated[tuple[SyncCheckinEventInput, ...], Field(max_length=MAX_SYNC_EVENTS)] = ()
    since: OptionalUtcDatetime = None


class CheckinEvent(DomainModel):
    event_id: CheckinEventId
    family_id: GuestFamilyId | None = None
    member_id: GuestMemberId | None = None
    action: CheckinAction
    exceptional_name: str | None = None
    exceptional_notes: str | None = None
    device_id: str
    operator_label: str
    occurred_at: datetime
    synced_at: datetime


class CheckinSnapshotMember(DomainModel):
    id: GuestMemberId
    full_name: str
    phone: str | None = None
    age_bracket: AgeBracket
    is_head: bool
    rsvp_status: RsvpStatus
    dietary_restrictions: str | None = None
    checked_in: bool
    last_event_at: datetime | None = None


class CheckinSnapshotFamily(DomainModel):
    id: GuestFamilyId
    invite_code: str
    qr_code_hash: str
    label: str
    list_status: GuestListStatus
    group_name: str
    max_slots: int
    members: tuple[CheckinSnapshotMember, ...]


class CheckinSnapshot(DomainModel):
    server_time: datetime
    operator_label: str
    families: tuple[CheckinSnapshotFamily, ...]
    exceptional_entries: tuple[CheckinEvent, ...]


class CheckinSyncResult(DomainModel):
    accepted_ids: tuple[CheckinEventId, ...]
    delta_events: tuple[CheckinEvent, ...]
    delta_truncated: bool
    server_time: datetime


class CheckinSyncOutcome(DomainModel):
    accepted_ids: tuple[CheckinEventId, ...]
    delta_events: tuple[CheckinEvent, ...]
    delta_truncated: bool
    unknown_members: tuple[GuestMemberId, ...]


class CheckinSummary(DomainModel):
    checked_in_members: int
    expected_confirmed_members: int
    total_invited_members: int
    exceptional_count: int
    exceptional_entries: tuple[CheckinEvent, ...]
    recent_events: tuple[CheckinEvent, ...]
