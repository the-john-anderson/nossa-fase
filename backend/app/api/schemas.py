"""Formatos de saída da API (docs/API_CONTRACT.md)."""

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Final, Self, override
from uuid import UUID

from app.domain.errors import FieldError, InvalidInputError
from app.domain.models import (
    AdminIdentity,
    AdminMuralEntry,
    AdminRole,
    Boleto,
    Buyer,
    BuyerCursor,
    BuyerId,
    Catalog,
    CatalogItem,
    Category,
    Chip,
    DomainModel,
    ImmortalOffer,
    ImmortalTier,
    InstallmentStatus,
    MuralEntry,
    Order,
    OrderOrigin,
    OrderStatus,
    PaymentCapabilities,
    PaymentMethod,
    PixAutoAuthStatus,
    PixCode,
    RefundProgress,
    RefundReason,
)
from app.domain.money import Money
from app.domain.pricing import percent_of

if TYPE_CHECKING:
    from app.application.admin import OrderPage
    from app.application.buyers import BuyerPage
    from app.application.checkout import OrderLimits
    from app.application.mural import AdminMuralPage, MuralPage
    from app.application.refunds import RefundBoard

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_CURSOR_MICROS: Final = 253_402_300_799_999_999  # 9999-12-31T23:59:59.999999Z


class Status(DomainModel):
    status: str


class Received(DomainModel):
    received: bool = True


class Limits(DomainModel):
    message_max_length: int
    nickname_max_length: int
    max_lines: int
    max_order_total: Money


class CatalogView(DomainModel):
    categories: tuple[Category, ...]
    items: tuple[CatalogItem, ...]
    chips: tuple[Chip, ...]
    default_percent: int
    immortal_tiers: tuple[ImmortalOffer, ...]
    limits: Limits
    payment: PaymentCapabilities

    @classmethod
    def build(cls, catalog: Catalog, limits: OrderLimits, capabilities: PaymentCapabilities) -> Self:
        return cls(
            categories=catalog.categories,
            items=catalog.items,
            chips=catalog.chips,
            default_percent=catalog.default_percent,
            immortal_tiers=catalog.immortal_tiers,
            limits=Limits(
                message_max_length=limits.message_max_length,
                nickname_max_length=limits.nickname_max_length,
                max_lines=limits.max_lines,
                max_order_total=limits.max_order_total,
            ),
            payment=capabilities,
        )


class OrderLineView(DomainModel):
    item_id: str
    name: str
    amount: Money
    overkill: bool


class RefundView(DomainModel):
    state: RefundProgress
    requested_at: datetime

    @classmethod
    def build(cls, order: Order) -> Self | None:
        if order.refund is None or order.refund_progress is None:
            return None
        return cls(state=order.refund_progress, requested_at=order.refund.requested_at)


class RefundAnswer(DomainModel):
    method: PaymentMethod
    refund: RefundView | None

    @classmethod
    def build(cls, order: Order) -> Self:
        return cls(method=order.method, refund=RefundView.build(order))


class CardShareView(DomainModel):
    """Quanto vai em cada um dos dois cartões. Nenhum dado do cartão."""

    amount: Money
    installments: int

    @classmethod
    def build(cls, order: Order) -> tuple[Self, ...]:
        return tuple(cls(amount=card.amount, installments=card.installments) for card in order.cards)


class OrderInstallmentView(DomainModel):
    number: int
    amount: Money
    due_date: date
    status: InstallmentStatus
    paid_at: datetime | None


class PixAutomaticView(DomainModel):
    status: PixAutoAuthStatus
    first_amount: Money
    installment_amount: Money
    installments_paid: int
    paid_amount: Money
    start_date: date
    finish_date: date
    next_due_date: date | None
    installments: tuple[OrderInstallmentView, ...]

    @classmethod
    def build(cls, order: Order) -> Self | None:
        plan = order.pix_automatic
        if plan is None:
            return None
        return cls(
            status=plan.status,
            first_amount=plan.first_amount,
            installment_amount=plan.installment_amount,
            installments_paid=plan.paid_count,
            paid_amount=plan.paid_amount,
            start_date=plan.start_date,
            finish_date=plan.finish_date,
            next_due_date=plan.next_due_date,
            installments=tuple(
                OrderInstallmentView(
                    number=inst.number,
                    amount=inst.amount,
                    due_date=inst.due_date,
                    status=inst.status,
                    paid_at=inst.paid_at,
                )
                for inst in plan.installments
            ),
        )


class OrderView(DomainModel):
    id: UUID
    status: OrderStatus
    origin: OrderOrigin
    # O que o convidado escreveu para o quadro. Vazio fica nulo: o nome do pagador não aparece aqui.
    frame_name: str | None
    total: Money
    gifts_total: Money
    immortal_total: Money
    method: PaymentMethod
    installments: int
    lines: tuple[OrderLineView, ...]
    immortal_tier: ImmortalTier
    pix: PixCode | None
    boleto: Boleto | None
    cards: tuple[CardShareView, ...]
    pix_automatic: PixAutomaticView | None
    created_at: datetime
    paid_at: datetime | None
    refund: RefundView | None

    @classmethod
    def build(cls, order: Order) -> Self:
        return cls(
            id=order.id,
            status=order.status,
            origin=order.origin,
            frame_name=order.frame_name,
            total=order.total,
            gifts_total=order.gifts_total,
            immortal_total=order.immortal_total,
            method=order.method,
            installments=order.installments,
            lines=tuple(
                OrderLineView(item_id=line.item_id, name=line.name, amount=line.amount, overkill=line.overkill)
                for line in order.lines
            ),
            immortal_tier=order.immortal_tier,
            pix=order.pix if order.status is OrderStatus.PENDING else None,
            boleto=order.boleto if order.status is OrderStatus.PENDING else None,
            cards=CardShareView.build(order),
            pix_automatic=PixAutomaticView.build(order),
            created_at=order.created_at,
            paid_at=order.paid_at,
            refund=RefundView.build(order),
        )


class MuralView(DomainModel):
    hall_of_fame: tuple[MuralEntry, ...]
    entries: tuple[MuralEntry, ...]
    next_before: UUID | None

    @classmethod
    def build(cls, page: MuralPage) -> Self:
        return cls(hall_of_fame=page.hall_of_fame, entries=page.entries, next_before=page.next_before)


class AdminOrderLineView(DomainModel):
    item_id: str
    name: str
    amount: Money
    percent: str


class AdminRefundView(RefundView):
    reason: RefundReason | None
    comment: str | None
    closed_at: datetime | None

    @override
    @classmethod
    def build(cls, order: Order) -> Self | None:
        if order.refund is None or order.refund_progress is None:
            return None
        return cls(
            state=order.refund_progress,
            requested_at=order.refund.requested_at,
            reason=order.refund.reason,
            comment=order.refund.comment,
            closed_at=order.refund.closed_at,
        )


class AdminOrderView(DomainModel):
    id: UUID
    status: OrderStatus
    origin: OrderOrigin
    frame_name: str | None
    nickname: str | None
    payer_name: str | None
    payer_email: str | None
    message: str | None
    immortal_tier: ImmortalTier
    total: Money
    method: PaymentMethod
    installments: int
    lines: tuple[AdminOrderLineView, ...]
    created_at: datetime
    paid_at: datetime | None
    privacy_version: str | None
    privacy_accepted_at: datetime | None
    anonymized_at: datetime | None
    cards: tuple[CardShareView, ...]
    pix_automatic: PixAutomaticView | None
    # Códigos das cobranças no gateway, para achá-las no painel dele. São dois no pagamento com dois cartões.
    charge_ids: tuple[str, ...]
    refund: AdminRefundView | None

    @classmethod
    def build(cls, order: Order) -> Self:
        return cls(
            id=order.id,
            status=order.status,
            origin=order.origin,
            frame_name=order.frame_name,
            nickname=order.nickname,
            payer_name=order.payer_name,
            payer_email=order.payer_email,
            message=order.message,
            immortal_tier=order.immortal_tier,
            total=order.total,
            method=order.method,
            installments=order.installments,
            lines=tuple(
                AdminOrderLineView(
                    item_id=line.item_id,
                    name=line.name,
                    amount=line.amount,
                    percent=f"{percent_of(line.amount, line.price):.2f}",
                )
                for line in order.lines
            ),
            created_at=order.created_at,
            paid_at=order.paid_at,
            privacy_version=order.privacy_version,
            privacy_accepted_at=order.privacy_accepted_at,
            anonymized_at=order.anonymized_at,
            cards=CardShareView.build(order),
            pix_automatic=PixAutomaticView.build(order),
            charge_ids=order.charge_ids,
            refund=AdminRefundView.build(order),
        )


class AdminOrdersView(DomainModel):
    orders: tuple[AdminOrderView, ...]
    next_before: UUID | None

    @classmethod
    def build(cls, page: OrderPage) -> Self:
        return cls(orders=tuple(AdminOrderView.build(order) for order in page.orders), next_before=page.next_before)


class AdminRefundsView(DomainModel):
    open: tuple[AdminOrderView, ...]
    finished: tuple[AdminOrderView, ...]

    @classmethod
    def build(cls, board: RefundBoard) -> Self:
        return cls(
            open=tuple(AdminOrderView.build(order) for order in board.open),
            finished=tuple(AdminOrderView.build(order) for order in board.finished),
        )


class AdminMuralView(DomainModel):
    entries: tuple[AdminMuralEntry, ...]
    next_before: UUID | None

    @classmethod
    def build(cls, page: AdminMuralPage) -> Self:
        return cls(entries=page.entries, next_before=page.next_before)


class HideEntry(DomainModel):
    hidden: bool


class CloseRefund(DomainModel):
    closed: bool


class AdminMeView(DomainModel):
    email: str
    role: AdminRole

    @classmethod
    def build(cls, identity: AdminIdentity) -> Self:
        return cls(email=identity.email, role=identity.role)


def format_buyer_cursor(cursor: BuyerCursor) -> str:
    delta = cursor.last_order_at.astimezone(UTC) - _EPOCH
    micros = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    return f"{micros}_{cursor.id}"


def parse_buyer_cursor(raw: str) -> BuyerCursor:
    stamp, sep, raw_id = raw.partition("_")
    if not sep or not (stamp.isascii() and stamp.isdigit()):
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),))
    micros = int(stamp)
    if micros > _MAX_CURSOR_MICROS:
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),))
    try:
        buyer_id = BuyerId(UUID(raw_id))
    except ValueError:
        raise InvalidInputError(errors=(FieldError("before", "Cursor inválido."),)) from None
    return BuyerCursor(last_order_at=_EPOCH + timedelta(microseconds=micros), id=buyer_id)


class BuyerView(DomainModel):
    id: UUID
    email: str
    full_name: str
    phone: str
    has_paid_order: bool
    orders_count: int
    last_order_status: OrderStatus
    last_order_at: datetime
    linked_family_id: UUID | None
    created_at: datetime

    @classmethod
    def build(cls, buyer: Buyer) -> Self:
        return cls(
            id=buyer.id,
            email=buyer.email,
            full_name=buyer.full_name,
            phone=buyer.phone,
            has_paid_order=buyer.has_paid_order,
            orders_count=buyer.orders_count,
            last_order_status=buyer.last_order_status,
            last_order_at=buyer.last_order_at,
            linked_family_id=buyer.linked_family_id,
            created_at=buyer.created_at,
        )


class AdminBuyersView(DomainModel):
    buyers: tuple[BuyerView, ...]
    next_before: str | None

    @classmethod
    def build(cls, page: BuyerPage) -> Self:
        return cls(
            buyers=tuple(BuyerView.build(buyer) for buyer in page.buyers),
            next_before=format_buyer_cursor(page.next_before) if page.next_before else None,
        )
