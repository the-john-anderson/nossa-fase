"""Modelos de resposta da API de convidados e /convite (separa o que é do painel do que o convidado vê)."""

from datetime import datetime
from typing import Self
from uuid import UUID

from app.domain.guests import (
    AddedBy,
    AgeBracket,
    EventInfo,
    EventSettings,
    GuestFamily,
    GuestListStatus,
    GuestMember,
    InviteSession,
    RsvpRound,
    RsvpStatus,
)
from app.domain.models import Buyer, DomainModel


class AdminGuestMemberView(DomainModel):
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

    @classmethod
    def build(cls, member: GuestMember) -> Self:
        return cls(
            id=member.id,
            family_id=member.family_id,
            full_name=member.full_name,
            phone=member.phone,
            age_bracket=member.age_bracket,
            is_head=member.is_head,
            added_by=member.added_by,
            rsvp_status=member.rsvp_status,
            last_confirmed_round_id=member.last_confirmed_round_id,
            last_responded_at=member.last_responded_at,
            dietary_restrictions=member.dietary_restrictions,
            whatsapp_opt_out=member.whatsapp_opt_out,
            created_at=member.created_at,
            updated_at=member.updated_at,
        )


class AdminGuestFamilyView(DomainModel):
    id: UUID
    invite_code: str
    label: str
    list_status: GuestListStatus
    priority: int
    group_name: str
    max_slots: int
    internal_notes: str | None
    promoted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    members: tuple[AdminGuestMemberView, ...]

    @classmethod
    def build(cls, family: GuestFamily) -> Self:
        return cls(
            id=family.id,
            invite_code=family.invite_code,
            label=family.label,
            list_status=family.list_status,
            priority=family.priority,
            group_name=family.group_name,
            max_slots=family.max_slots,
            internal_notes=family.internal_notes,
            promoted_at=family.promoted_at,
            created_at=family.created_at,
            updated_at=family.updated_at,
            members=tuple(AdminGuestMemberView.build(member) for member in family.members),
        )


class AdminGuestsListView(DomainModel):
    families: tuple[AdminGuestFamilyView, ...]
    active_round: RsvpRound
    settings: EventSettings


class AdminRoundsView(DomainModel):
    rounds: tuple[RsvpRound, ...]


class BuyerPromoteView(DomainModel):
    buyer_id: UUID
    linked_family_id: UUID
    family: AdminGuestFamilyView

    @classmethod
    def build(cls, buyer: Buyer, family: GuestFamily) -> Self:
        return cls(
            buyer_id=buyer.id,
            linked_family_id=family.id,
            family=AdminGuestFamilyView.build(family),
        )


class InviteMemberView(DomainModel):
    """Visão do convidado na tela /convite: sem flags internos nem notas administrativas."""

    id: UUID
    full_name: str
    phone: str | None
    age_bracket: AgeBracket
    is_head: bool
    rsvp_status: RsvpStatus
    last_confirmed_round_id: UUID | None
    last_responded_at: datetime | None
    dietary_restrictions: str | None

    @classmethod
    def build(cls, member: GuestMember) -> Self:
        return cls(
            id=member.id,
            full_name=member.full_name,
            phone=member.phone,
            age_bracket=member.age_bracket,
            is_head=member.is_head,
            rsvp_status=member.rsvp_status,
            last_confirmed_round_id=member.last_confirmed_round_id,
            last_responded_at=member.last_responded_at,
            dietary_restrictions=member.dietary_restrictions,
        )


class InviteFamilyView(DomainModel):
    id: UUID
    invite_code: str
    label: str
    max_slots: int
    members: tuple[InviteMemberView, ...]

    @classmethod
    def build(cls, family: GuestFamily) -> Self:
        return cls(
            id=family.id,
            invite_code=family.invite_code,
            label=family.label,
            max_slots=family.max_slots,
            members=tuple(InviteMemberView.build(member) for member in family.members),
        )


class InviteAgeLabelsView(DomainModel):
    baby: str
    child: str
    adult: str


class InviteSessionView(DomainModel):
    family: InviteFamilyView
    active_round: RsvpRound
    age_labels: InviteAgeLabelsView
    event_info: EventInfo

    @classmethod
    def build(cls, session: InviteSession) -> Self:
        return cls(
            family=InviteFamilyView.build(session.family),
            active_round=session.active_round,
            age_labels=InviteAgeLabelsView(
                baby=session.settings.age_label_baby,
                child=session.settings.age_label_child,
                adult=session.settings.age_label_adult,
            ),
            event_info=session.event_info,
        )
