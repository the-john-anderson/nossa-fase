"""Leitura do PostgreSQL para o domínio. O Pydantic confere tudo o que sai do banco."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Final, LiteralString
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from psycopg.sql import SQL, Identifier
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import (
    ANONYMOUS_NICKNAME,
    AdminMuralEntry,
    Boleto,
    ChargeState,
    ImmortalTier,
    InstallmentStatus,
    MuralEntryId,
    Order,
    OrderCard,
    OrderId,
    OrderInstallment,
    OrderLine,
    OrderOrigin,
    OrderStatus,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticPlan,
    PixCode,
    RefundReason,
    RefundRequest,
    RefundState,
)
from app.domain.money import from_cents

if TYPE_CHECKING:
    from psycopg.sql import Composed

type Connection = AsyncConnection[DictRow]
type Row = dict[str, object]
type Param = str | int | UUID | date | datetime | None
type Params = Mapping[str, Param | Sequence[UUID]]


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class OrderRow(_Row):
    id: UUID
    status: OrderStatus
    charge_state: ChargeState
    origin: OrderOrigin
    frame_name: str | None
    nickname: str | None
    message: str | None
    immortal_tier: ImmortalTier
    gifts_cents: int
    immortal_cents: int
    method: PaymentMethod
    installments: int
    payer_name: str | None
    payer_email: str | None
    gateway_payment_id: str | None
    gateway_installment_id: str | None
    pix_qr_code: str | None
    pix_copy_paste: str | None
    pix_expires_at: datetime | None
    boleto_line: str | None
    boleto_barcode: str | None
    boleto_due_date: date | None
    undoing_at: datetime | None
    created_at: datetime
    paid_at: datetime | None
    privacy_version: str | None
    privacy_accepted_at: datetime | None
    anonymized_at: datetime | None

    def to_order(
        self,
        *,
        lines: Sequence[OrderLine],
        cards: Sequence[OrderCard],
        pix_automatic: PixAutomaticPlan | None,
        refund: RefundRequest | None,
    ) -> Order:
        pix = None
        if self.pix_qr_code and self.pix_copy_paste and self.pix_expires_at:
            pix = PixCode(
                qr_code_base64=self.pix_qr_code, copy_paste=self.pix_copy_paste, expires_at=self.pix_expires_at
            )
        boleto = None
        if self.boleto_line and self.boleto_barcode and self.boleto_due_date:
            boleto = Boleto(digitable_line=self.boleto_line, barcode=self.boleto_barcode, due_date=self.boleto_due_date)
        return Order(
            id=OrderId(self.id),
            status=self.status,
            charge_state=self.charge_state,
            origin=self.origin,
            frame_name=self.frame_name,
            nickname=self.nickname,
            message=self.message,
            immortal_tier=self.immortal_tier,
            lines=tuple(lines),
            gifts_total=from_cents(self.gifts_cents),
            immortal_total=from_cents(self.immortal_cents),
            method=self.method,
            installments=self.installments,
            payer_name=self.payer_name,
            payer_email=self.payer_email,
            gateway_payment_id=self.gateway_payment_id,
            gateway_installment_id=self.gateway_installment_id,
            pix=pix,
            boleto=boleto,
            cards=tuple(cards),
            pix_automatic=pix_automatic,
            undoing_at=self.undoing_at,
            created_at=self.created_at,
            paid_at=self.paid_at,
            privacy_version=self.privacy_version,
            privacy_accepted_at=self.privacy_accepted_at,
            anonymized_at=self.anonymized_at,
            refund=refund,
        )


class LineRow(_Row):
    order_id: UUID
    item_id: str
    item_name: str
    amount_cents: int
    price_cents: int

    def to_line(self) -> OrderLine:
        return OrderLine(
            item_id=self.item_id,
            name=self.item_name,
            amount=from_cents(self.amount_cents),
            price=from_cents(self.price_cents),
        )


class CardRow(_Row):
    order_id: UUID
    position: int
    amount_cents: int
    installments: int
    payment_id: str | None
    installment_id: str | None

    def to_card(self) -> OrderCard:
        return OrderCard(
            position=self.position,
            amount=from_cents(self.amount_cents),
            installments=self.installments,
            payment_id=self.payment_id,
            installment_id=self.installment_id,
        )


class PlanRow(_Row):
    order_id: UUID
    first_cents: int
    installment_cents: int
    start_date: date
    finish_date: date
    status: PixAutoAuthStatus
    authorization_id: str | None
    conciliation_id: str | None
    customer_id: str | None
    cancellation_reason: str | None

    def to_plan(self, installments: Sequence[OrderInstallment]) -> PixAutomaticPlan:
        return PixAutomaticPlan(
            authorization_id=self.authorization_id,
            status=self.status,
            conciliation_id=self.conciliation_id,
            customer_id=self.customer_id,
            cancellation_reason=self.cancellation_reason,
            start_date=self.start_date,
            finish_date=self.finish_date,
            first_amount=from_cents(self.first_cents),
            installment_amount=from_cents(self.installment_cents),
            installments=tuple(installments),
        )


class InstallmentRow(_Row):
    order_id: UUID
    number: int
    amount_cents: int
    due_date: date
    status: InstallmentStatus
    payment_id: str | None
    instruction_id: str | None
    paid_at: datetime | None
    returned_at: datetime | None
    attempts: int
    stuck_alert_at: datetime | None

    def to_installment(self) -> OrderInstallment:
        return OrderInstallment(
            number=self.number,
            amount=from_cents(self.amount_cents),
            due_date=self.due_date,
            status=self.status,
            payment_id=self.payment_id,
            instruction_id=self.instruction_id,
            paid_at=self.paid_at,
            returned_at=self.returned_at,
            attempts=self.attempts,
            stuck_alert_at=self.stuck_alert_at,
        )


class RefundRow(_Row):
    order_id: UUID
    state: RefundState
    reason: RefundReason | None
    comment: str | None
    requested_at: datetime
    closed_at: datetime | None

    def to_request(self) -> RefundRequest:
        return RefundRequest(
            state=self.state,
            reason=self.reason,
            comment=self.comment,
            requested_at=self.requested_at,
            closed_at=self.closed_at,
        )


class MuralRow(_Row):
    id: UUID
    order_id: UUID
    nickname: str | None
    message: str
    item_names: tuple[str, ...]
    tier: ImmortalTier
    published_at: datetime
    hidden: bool

    def to_entry(self) -> AdminMuralEntry:
        return AdminMuralEntry(
            id=MuralEntryId(self.id),
            order_id=OrderId(self.order_id),
            nickname=self.nickname or ANONYMOUS_NICKNAME,
            message=self.message,
            item_names=self.item_names,
            tier=self.tier,
            published_at=self.published_at,
            hidden=self.hidden,
        )


# As colunas saem do próprio modelo, então SELECT e validação não divergem.
_SELECT_ORDERS: Final = SQL("SELECT {} FROM orders ").format(
    SQL(", ").join(Identifier("orders", name) for name in OrderRow.model_fields)
)
_order_rows: TypeAdapter[list[OrderRow]] = TypeAdapter(list[OrderRow])
_line_rows: TypeAdapter[list[LineRow]] = TypeAdapter(list[LineRow])
_card_rows: TypeAdapter[list[CardRow]] = TypeAdapter(list[CardRow])
_plan_rows: TypeAdapter[list[PlanRow]] = TypeAdapter(list[PlanRow])
_installment_rows: TypeAdapter[list[InstallmentRow]] = TypeAdapter(list[InstallmentRow])
_refund_rows: TypeAdapter[list[RefundRow]] = TypeAdapter(list[RefundRow])


async def fetch_all(connection: Connection, query: LiteralString | Composed, params: Params) -> list[Row]:
    cursor = await connection.execute(query, params)
    return await cursor.fetchall()


async def fetch_orders(connection: Connection, condition: LiteralString, params: Params) -> tuple[Order, ...]:
    """O tipo de `condition` só aceita trechos fixos do código; valores entram por `params`.

    Com `FOR UPDATE OF orders` no fim, os pedidos ficam travados, e o resto é lido já com a trava: tudo sai atual.
    """
    rows = _order_rows.validate_python(await fetch_all(connection, _SELECT_ORDERS + SQL(condition), params))
    if not rows:
        return ()
    ids = {"ids": [row.id for row in rows]}
    methods = {row.method for row in rows}
    cards: Mapping[UUID, list[OrderCard]] = {}
    plans: Mapping[UUID, PixAutomaticPlan] = {}
    if PaymentMethod.TWO_CARDS in methods:
        cards = await _fetch_cards(connection, ids)
    if PaymentMethod.PIX_AUTOMATIC in methods:
        plans = await _fetch_plans(connection, ids)
    lines = await _fetch_lines(connection, ids)
    refunds = await _fetch_refunds(connection, ids)
    return tuple(
        row.to_order(
            lines=lines[row.id],
            cards=cards.get(row.id, ()),
            pix_automatic=plans.get(row.id),
            refund=refunds.get(row.id),
        )
        for row in rows
    )


async def _fetch_lines(connection: Connection, ids: Params) -> Mapping[UUID, list[OrderLine]]:
    found = await fetch_all(
        connection,
        "SELECT order_id, item_id, item_name, amount_cents, price_cents FROM order_lines "
        "WHERE order_id = ANY(%(ids)s) ORDER BY order_id, position",
        ids,
    )
    grouped: defaultdict[UUID, list[OrderLine]] = defaultdict(list)
    for line in _line_rows.validate_python(found):
        grouped[line.order_id].append(line.to_line())
    return grouped


async def _fetch_cards(connection: Connection, ids: Params) -> Mapping[UUID, list[OrderCard]]:
    found = await fetch_all(
        connection,
        "SELECT order_id, position, amount_cents, installments, payment_id, installment_id FROM order_cards "
        "WHERE order_id = ANY(%(ids)s) ORDER BY order_id, position",
        ids,
    )
    grouped: defaultdict[UUID, list[OrderCard]] = defaultdict(list)
    for card in _card_rows.validate_python(found):
        grouped[card.order_id].append(card.to_card())
    return grouped


async def _fetch_plans(connection: Connection, ids: Params) -> Mapping[UUID, PixAutomaticPlan]:
    plans = await fetch_all(
        connection,
        "SELECT order_id, first_cents, installment_cents, start_date, finish_date, status, authorization_id, "
        "conciliation_id, customer_id, cancellation_reason FROM pix_automatic_plans WHERE order_id = ANY(%(ids)s)",
        ids,
    )
    installments = await fetch_all(
        connection,
        "SELECT order_id, number, amount_cents, due_date, status, payment_id, instruction_id, paid_at, returned_at, "
        "attempts, stuck_alert_at FROM pix_automatic_installments WHERE order_id = ANY(%(ids)s) "
        "ORDER BY order_id, number",
        ids,
    )
    grouped: defaultdict[UUID, list[OrderInstallment]] = defaultdict(list)
    for installment in _installment_rows.validate_python(installments):
        grouped[installment.order_id].append(installment.to_installment())
    return {plan.order_id: plan.to_plan(grouped[plan.order_id]) for plan in _plan_rows.validate_python(plans)}


async def _fetch_refunds(connection: Connection, ids: Params) -> Mapping[UUID, RefundRequest]:
    found = await fetch_all(
        connection,
        "SELECT order_id, state, reason, comment, requested_at, closed_at FROM refund_requests "
        "WHERE order_id = ANY(%(ids)s)",
        ids,
    )
    return {row.order_id: row.to_request() for row in _refund_rows.validate_python(found)}
