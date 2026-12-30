"""Domínio da lista de convidados, rodadas de confirmação (RSVP) e dados privados do evento."""

import re
import secrets
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, LiteralString, NewType, NoReturn, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.domain.models import DomainModel, Phone, PlainLine

GuestFamilyId = NewType("GuestFamilyId", UUID)
GuestMemberId = NewType("GuestMemberId", UUID)
RsvpRoundId = NewType("RsvpRoundId", UUID)

INVITE_CODE_ALPHABET: Final = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
INVITE_CODE_LENGTH: Final = 8
MAX_FAMILY_SLOTS: Final = 30
_MAX_LABEL_LENGTH: Final = 120
_MAX_SHORT_LABEL_LENGTH: Final = 80
_INVITE_CODE_RE: Final = re.compile(r"^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{8}$")
_HEX_COLOR_RE: Final = re.compile(r"^#[0-9a-fA-F]{6}$")
_TIME_RE: Final = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INSTAGRAM_EMBED_RE: Final = re.compile(r"^https://www\.instagram\.com/[A-Za-z0-9._]{1,30}/embed/?$")
_HTTPS_URL_RE: Final = re.compile(r"^https://[^\s\"'<>]{4,500}$")
_WEIGHT_RE: Final = re.compile(r"^[0-2]\.\d{2}$", re.ASCII)
_SIGNED_SLOTS_RE: Final = re.compile(r"^-?\d{1,6}\.\d{2}$", re.ASCII)
_WEIGHT_MIN: Final = Decimal("0.00")
_WEIGHT_MAX: Final = Decimal("2.00")
_CENT: Final = Decimal("0.01")


def _fail(code: LiteralString, detail: LiteralString) -> NoReturn:
    raise PydanticCustomError(code, detail)


_MIN_PRINTABLE_ORD: Final = 0x20


def _clean_text(value: str) -> str:
    if "\x00" in value or any(ord(ch) < _MIN_PRINTABLE_ORD and ch not in {"\t", "\n", "\r"} for ch in value):
        _fail("plain_text", "O texto contém caracteres inválidos.")
    return " ".join(value.split())


def _normalize_optional_text(value: str | None, *, max_length: int) -> str | None:
    if value is None:
        return None
    cleaned = _clean_text(value)
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        _fail("plain_text", "Texto longo demais.")
    return cleaned


def _normalize_label(value: str) -> str:
    cleaned = _clean_text(value)
    if not cleaned or len(cleaned) > _MAX_LABEL_LENGTH:
        _fail("plain_text", "Informe um texto entre 1 e 120 caracteres.")
    return cleaned


def _normalize_short_label(value: str) -> str:
    cleaned = _clean_text(value)
    if not cleaned or len(cleaned) > _MAX_SHORT_LABEL_LENGTH:
        _fail("plain_text", "Informe um texto entre 1 e 80 caracteres.")
    return cleaned


def _normalize_invite_code(value: str) -> str:
    cleaned = re.sub(r"[\s-]+", "", value).upper()
    if not _INVITE_CODE_RE.fullmatch(cleaned):
        _fail("invite_code", "O código do convite deve ter 8 caracteres válidos.")
    return cleaned


def _normalize_notes(value: str | None) -> str | None:
    return _normalize_optional_text(value, max_length=1000)


def _normalize_dietary(value: str | None) -> str | None:
    return _normalize_optional_text(value, max_length=300)


def _parse_weight(value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        quantized = value.quantize(_CENT)
        if _WEIGHT_MIN <= quantized <= _WEIGHT_MAX and value == quantized:
            return abs(quantized)
    if isinstance(value, str) and _WEIGHT_RE.fullmatch(value):
        parsed = Decimal(value)
        if _WEIGHT_MIN <= parsed <= _WEIGHT_MAX:
            return parsed
    _fail("plain_text", 'Informe um peso entre "0.00" e "2.00".')


def _parse_signed_slots(value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        quantized = value.quantize(_CENT)
        return Decimal("0.00") if quantized == 0 else quantized
    if isinstance(value, str) and _SIGNED_SLOTS_RE.fullmatch(value):
        return Decimal(value)
    _fail("plain_text", "Valor de vagas inválido.")


def _format_decimal(value: Decimal) -> str:
    return f"{value:.2f}"


GuestLabel = Annotated[str, StringConstraints(max_length=200), AfterValidator(_normalize_label)]
ShortLabel = Annotated[str, StringConstraints(max_length=120), AfterValidator(_normalize_short_label)]
InviteCode = Annotated[str, StringConstraints(max_length=32), AfterValidator(_normalize_invite_code)]
InternalNotes = Annotated[Annotated[str, StringConstraints(max_length=1000)] | None, AfterValidator(_normalize_notes)]
DietaryNotes = Annotated[Annotated[str, StringConstraints(max_length=300)] | None, AfterValidator(_normalize_dietary)]
SlotWeight = Annotated[
    Decimal,
    BeforeValidator(_parse_weight),
    PlainSerializer(_format_decimal, return_type=str),
    WithJsonSchema({"type": "string", "pattern": r"^(?:[01]\.\d{2}|2\.00)$", "examples": ["1.00"]}),
]
SignedSlots = Annotated[
    Decimal,
    BeforeValidator(_parse_signed_slots),
    PlainSerializer(_format_decimal, return_type=str),
    WithJsonSchema({"type": "string", "pattern": _SIGNED_SLOTS_RE.pattern, "examples": ["12.50"]}),
]
HttpsUrl = Annotated[str, StringConstraints(pattern=_HTTPS_URL_RE.pattern)]


def generate_invite_code() -> str:
    return "".join(secrets.choice(INVITE_CODE_ALPHABET) for _ in range(INVITE_CODE_LENGTH))


def generate_qr_token() -> str:
    return secrets.token_urlsafe(24)


class GuestListStatus(StrEnum):
    INVITED = "invited"
    WAITLIST = "waitlist"
    ARCHIVED = "archived"


class AgeBracket(StrEnum):
    BABY = "baby"
    CHILD = "child"
    ADULT = "adult"


class AddedBy(StrEnum):
    ADMIN = "admin"
    HEAD_OF_FAMILY = "head_of_family"


class RsvpStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    DECLINED = "declined"


class ExportFormat(StrEnum):
    XLSX = "xlsx"
    CSV = "csv"


class DressCodeRole(StrEnum):
    BRIDE = "bride"
    BRIDESMAIDS = "bridesmaids"
    GROOMSMEN = "groomsmen"
    GROOM = "groom"


# --- Dados privados do evento (entregues apenas após validar o código do convite) ---------------------------------


class EventMaps(DomainModel):
    google_maps_url: HttpsUrl
    waze_url: HttpsUrl
    uber_url: HttpsUrl
    nine_nine_url: HttpsUrl


class EventInstagram(DomainModel):
    handle: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._]{1,30}$")]
    profile_url: HttpsUrl
    embed_url: Annotated[str, StringConstraints(pattern=_INSTAGRAM_EMBED_RE.pattern)]


class EventParking(DomainModel):
    description: Annotated[str, StringConstraints(min_length=1, max_length=400)]
    spots: Annotated[int, Field(ge=1, le=5000)] | None = None


class TransitOption(DomainModel):
    mode: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    distance: Annotated[str, StringConstraints(min_length=1, max_length=80)]


class HotelInfo(DomainModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    address: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    phone: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    price_range: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None


class ReservedColor(DomainModel):
    role: DressCodeRole
    label: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    color_name: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    hex: Annotated[str, StringConstraints(pattern=_HEX_COLOR_RE.pattern)]


class EventDressCode(DomainModel):
    style: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=600)]
    reserved_colors: tuple[ReservedColor, ...]


class EventPlanner(DomainModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    whatsapp_phone: Phone
    whatsapp_url: HttpsUrl


class EventInfo(DomainModel):
    venue_name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    address: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    event_date: Annotated[str, StringConstraints(pattern=_DATE_RE.pattern)]
    start_time: Annotated[str, StringConstraints(pattern=_TIME_RE.pattern)]
    end_time: Annotated[str, StringConstraints(pattern=_TIME_RE.pattern)]
    timezone: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    maps: EventMaps
    instagram: EventInstagram
    parking: EventParking
    transit: tuple[TransitOption, ...]
    hotels: tuple[HotelInfo, ...]
    dress_code: EventDressCode
    rules: tuple[Annotated[str, StringConstraints(min_length=1, max_length=400)], ...]
    planner: EventPlanner


# --- Configurações do buffet, rodadas e famílias ------------------------------------------------------------------


class EventSettings(DomainModel):
    target_capacity: Annotated[int, Field(ge=1, le=10000)]
    weight_adult: SlotWeight
    weight_child: SlotWeight
    weight_baby: SlotWeight
    age_label_baby: ShortLabel
    age_label_child: ShortLabel
    age_label_adult: ShortLabel
    updated_at: datetime

    def weight_for(self, bracket: AgeBracket) -> Decimal:
        if bracket is AgeBracket.ADULT:
            return self.weight_adult
        if bracket is AgeBracket.CHILD:
            return self.weight_child
        return self.weight_baby


class UpdateEventSettings(DomainModel):
    target_capacity: Annotated[int, Field(ge=1, le=10000)]
    weight_adult: SlotWeight
    weight_child: SlotWeight
    weight_baby: SlotWeight
    age_label_baby: ShortLabel
    age_label_child: ShortLabel
    age_label_adult: ShortLabel


class RsvpRound(DomainModel):
    id: RsvpRoundId
    name: ShortLabel
    sort_order: int
    is_active: bool
    created_at: datetime


class CreateRsvpRound(DomainModel):
    name: ShortLabel
    activate: bool = False


class GuestMember(DomainModel):
    id: GuestMemberId
    family_id: GuestFamilyId
    full_name: str
    phone: Phone | None = None
    age_bracket: AgeBracket
    is_head: bool
    added_by: AddedBy
    rsvp_status: RsvpStatus
    last_confirmed_round_id: RsvpRoundId | None = None
    last_responded_at: datetime | None = None
    dietary_restrictions: str | None = None
    whatsapp_opt_out: bool = False
    created_at: datetime
    updated_at: datetime


class GuestFamily(DomainModel):
    id: GuestFamilyId
    invite_code: str
    qr_token: str
    label: str
    list_status: GuestListStatus
    priority: Annotated[int, Field(ge=1, le=4)]
    group_name: str
    max_slots: Annotated[int, Field(ge=1, le=MAX_FAMILY_SLOTS)]
    internal_notes: str | None = None
    promoted_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    members: tuple[GuestMember, ...] = ()


class NewFamilyCredentials(DomainModel):
    family_id: GuestFamilyId
    member_id: GuestMemberId
    invite_code: str
    qr_token: str


class CreateGuestMember(DomainModel):
    full_name: GuestLabel
    phone: Phone | None = None
    age_bracket: AgeBracket = AgeBracket.ADULT
    is_head: bool = False
    dietary_restrictions: DietaryNotes = None

    @model_validator(mode="after")
    def _adult_requires_phone(self) -> Self:
        if self.age_bracket is AgeBracket.ADULT and self.phone is None:
            _fail("adult_phone", "Informe o telefone (WhatsApp) para convidados adultos.")
        return self


class UpdateGuestMember(DomainModel):
    full_name: GuestLabel
    phone: Phone | None = None
    age_bracket: AgeBracket
    is_head: bool
    rsvp_status: RsvpStatus
    dietary_restrictions: DietaryNotes = None
    whatsapp_opt_out: bool = False

    @model_validator(mode="after")
    def _adult_requires_phone(self) -> Self:
        if self.age_bracket is AgeBracket.ADULT and self.phone is None:
            _fail("adult_phone", "Informe o telefone (WhatsApp) para convidados adultos.")
        return self


class CreateGuestFamily(DomainModel):
    label: GuestLabel
    list_status: GuestListStatus = GuestListStatus.INVITED
    priority: Annotated[int, Field(ge=1, le=4)] = 2
    group_name: ShortLabel = "Geral"
    max_slots: Annotated[int, Field(ge=1, le=MAX_FAMILY_SLOTS)] = 1
    internal_notes: InternalNotes = None
    members: tuple[CreateGuestMember, ...] = ()

    @model_validator(mode="after")
    def _check_members(self) -> Self:
        if len(self.members) > self.max_slots:
            _fail("plain_text", "A quantidade de membros não pode passar de max_slots.")
        if sum(1 for member in self.members if member.is_head) > 1:
            _fail("plain_text", "A família pode ter no máximo um chefe.")
        return self


class UpdateGuestFamily(DomainModel):
    label: GuestLabel
    list_status: GuestListStatus
    priority: Annotated[int, Field(ge=1, le=4)]
    group_name: ShortLabel
    max_slots: Annotated[int, Field(ge=1, le=MAX_FAMILY_SLOTS)]
    internal_notes: InternalNotes = None


class PromoteBuyer(DomainModel):
    list_status: GuestListStatus = GuestListStatus.INVITED
    priority: Annotated[int, Field(ge=1, le=4)] = 2
    group_name: ShortLabel = "Geral"
    max_slots: Annotated[int, Field(ge=1, le=MAX_FAMILY_SLOTS)] = 2
    internal_notes: InternalNotes = None

    @model_validator(mode="after")
    def _not_archived(self) -> Self:
        if self.list_status is GuestListStatus.ARCHIVED:
            _fail("plain_text", "Escolha convidado ou lista de espera.")
        return self


class BracketCounts(DomainModel):
    confirmed: int
    pending: int
    declined: int


class GuestSummary(DomainModel):
    target_capacity: int
    buffet_confirmed_slots: SignedSlots
    buffet_pending_slots: SignedSlots
    buffet_committed_slots: SignedSlots
    buffet_remaining_slots: SignedSlots
    physical_confirmed: int
    physical_pending: int
    physical_declined: int
    physical_total: int
    adult: BracketCounts
    child: BracketCounts
    baby: BracketCounts
    awaiting_reconfirmation: int
    waitlist_families: int
    waitlist_people: int
    active_round: RsvpRound


# --- Fluxo do convidado em /convite -------------------------------------------------------------------------------


class InviteEnter(DomainModel):
    invite_code: InviteCode


class MemberRsvpInput(DomainModel):
    member_id: GuestMemberId
    rsvp_status: RsvpStatus
    dietary_restrictions: DietaryNotes = None

    @model_validator(mode="after")
    def _not_pending(self) -> Self:
        if self.rsvp_status is RsvpStatus.PENDING:
            _fail("plain_text", "Escolha se vai confirmar ou recusar a presença.")
        return self


class CompanionInput(DomainModel):
    full_name: PlainLine
    age_bracket: AgeBracket
    phone: Phone | None = None
    dietary_restrictions: DietaryNotes = None

    @model_validator(mode="after")
    def _adult_requires_phone(self) -> Self:
        if self.age_bracket is AgeBracket.ADULT and self.phone is None:
            _fail("adult_phone", "Informe o telefone (WhatsApp) para acompanhantes adultos.")
        return self


class SubmitRsvp(DomainModel):
    actor_member_id: GuestMemberId | None = None
    responses: tuple[MemberRsvpInput, ...] = ()
    new_companions: tuple[CompanionInput, ...] = ()

    @model_validator(mode="after")
    def _check_non_empty(self) -> Self:
        if not self.responses and not self.new_companions:
            _fail("plain_text", "Envie ao menos uma resposta ou um acompanhante.")
        ids = [item.member_id for item in self.responses]
        if len(ids) != len(set(ids)):
            _fail("plain_text", "O mesmo convidado apareceu duas vezes na resposta.")
        return self


class InviteSession(DomainModel):
    family: GuestFamily
    active_round: RsvpRound
    settings: EventSettings
    event_info: EventInfo


class RsvpDeclineNotice(DomainModel):
    """Metadados de acompanhante adulto recusado por terceiros (usado pelo gancho de WhatsApp na Fase 4)."""

    family_id: GuestFamilyId
    declined_member: GuestMember
    head_member: GuestMember | None


class RsvpOutcome(DomainModel):
    family: GuestFamily
    decline_notices: tuple[RsvpDeclineNotice, ...] = ()


# --- Importação e exportação de planilhas (.xlsx / .csv) ----------------------------------------------------------


class ImportRowError(DomainModel):
    row: int
    field: str
    message: str


class SpreadsheetGuestRow(DomainModel):
    """`None` é coluna ausente ou célula vazia: não muda quem já existe, e quem é novo recebe o padrão."""

    row_number: int
    invite_code: InviteCode | None = None
    family_label: GuestLabel
    group_name: ShortLabel | None
    priority: Annotated[int, Field(ge=1, le=4)] | None
    list_status: GuestListStatus | None
    max_slots: Annotated[int, Field(ge=1, le=MAX_FAMILY_SLOTS)]
    full_name: GuestLabel
    is_head: bool
    age_bracket: AgeBracket | None
    phone: Phone | None
    internal_notes: InternalNotes


class ImportPreview(DomainModel):
    rows_checked: int
    new_families: int
    updated_families: int
    new_members: int
    updated_members: int
    errors: tuple[ImportRowError, ...]


class ImportCommitResult(DomainModel):
    rows_checked: int
    new_families: int
    updated_families: int
    new_members: int
    updated_members: int


def compute_guest_summary(
    families: tuple[GuestFamily, ...], *, settings: EventSettings, active_round: RsvpRound
) -> GuestSummary:
    """Calcula os contadores duplos (regra do buffet e total físico) fora do SQL, sem drift."""
    zero = Decimal("0.00")
    confirmed_slots = zero
    pending_slots = zero
    counts: dict[AgeBracket, dict[RsvpStatus, int]] = {bracket: dict.fromkeys(RsvpStatus, 0) for bracket in AgeBracket}
    awaiting_reconfirmation = 0
    waitlist_families = 0
    waitlist_people = 0

    for family in families:
        if family.list_status is GuestListStatus.WAITLIST:
            waitlist_families += 1
            waitlist_people += len(family.members)
            continue
        if family.list_status is not GuestListStatus.INVITED:
            continue
        for member in family.members:
            counts[member.age_bracket][member.rsvp_status] += 1
            weight = settings.weight_for(member.age_bracket)
            if member.rsvp_status is RsvpStatus.CONFIRMED:
                confirmed_slots += weight
                if member.last_confirmed_round_id != active_round.id:
                    awaiting_reconfirmation += 1
            elif member.rsvp_status is RsvpStatus.PENDING:
                pending_slots += weight

    committed = confirmed_slots + pending_slots
    remaining = Decimal(settings.target_capacity) - committed
    physical_confirmed = sum(by_status[RsvpStatus.CONFIRMED] for by_status in counts.values())
    physical_pending = sum(by_status[RsvpStatus.PENDING] for by_status in counts.values())
    physical_declined = sum(by_status[RsvpStatus.DECLINED] for by_status in counts.values())
    return GuestSummary(
        target_capacity=settings.target_capacity,
        buffet_confirmed_slots=confirmed_slots.quantize(_CENT),
        buffet_pending_slots=pending_slots.quantize(_CENT),
        buffet_committed_slots=committed.quantize(_CENT),
        buffet_remaining_slots=remaining.quantize(_CENT),
        physical_confirmed=physical_confirmed,
        physical_pending=physical_pending,
        physical_declined=physical_declined,
        physical_total=physical_confirmed + physical_pending + physical_declined,
        adult=_bracket_counts(counts[AgeBracket.ADULT]),
        child=_bracket_counts(counts[AgeBracket.CHILD]),
        baby=_bracket_counts(counts[AgeBracket.BABY]),
        awaiting_reconfirmation=awaiting_reconfirmation,
        waitlist_families=waitlist_families,
        waitlist_people=waitlist_people,
        active_round=active_round,
    )


def _bracket_counts(by_status: dict[RsvpStatus, int]) -> BracketCounts:
    return BracketCounts(
        confirmed=by_status[RsvpStatus.CONFIRMED],
        pending=by_status[RsvpStatus.PENDING],
        declined=by_status[RsvpStatus.DECLINED],
    )
