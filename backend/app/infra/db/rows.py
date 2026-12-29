"""Leitura do SQLite para o domínio. O Pydantic confere tudo o que sai do banco."""

import json
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Annotated, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Json, TypeAdapter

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
    import sqlite3

    import aiosqlite

type Params = Mapping[str, str | int | None]

# Ainda há parcela a criar no gateway, e é com o código do cliente que ela é criada.
CUSTOMER_IN_USE: Final = (
    "orders.status = 'paid' AND orders.pix_auto_status = 'active' AND EXISTS (SELECT 1 FROM order_installments AS i "
    "WHERE i.order_id = orders.id AND i.status = 'scheduled')"
)


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class OrderRow(_Row):
    id: UUID
    status: OrderStatus
    charge_state: ChargeState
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
    pix_auto_auth_id: str | None
    pix_auto_status: PixAutoAuthStatus | None
    pix_auto_conciliation_id: str | None
    pix_auto_customer_id: str | None
    pix_auto_cancellation_reason: str | None
    pix_auto_start_date: date | None
    pix_auto_finish_date: date | None
    pix_auto_first_cents: int | None
    pix_auto_installment_cents: int | None

    def to_order(
        self,
        lines: tuple[OrderLine, ...],
        cards: tuple[OrderCard, ...],
        installments: tuple[OrderInstallment, ...],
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
            nickname=self.nickname,
            message=self.message,
            immortal_tier=self.immortal_tier,
            lines=lines,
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
            cards=cards,
            pix_automatic=self._to_pix_automatic(installments),
            undoing_at=self.undoing_at,
            created_at=self.created_at,
            paid_at=self.paid_at,
            privacy_version=self.privacy_version,
            privacy_accepted_at=self.privacy_accepted_at,
            anonymized_at=self.anonymized_at,
            refund=refund,
        )

    def _to_pix_automatic(self, installments: tuple[OrderInstallment, ...]) -> PixAutomaticPlan | None:
        if (
            self.pix_auto_status is None
            or self.pix_auto_start_date is None
            or self.pix_auto_finish_date is None
            or self.pix_auto_first_cents is None
            or self.pix_auto_installment_cents is None
        ):
            return None
        return PixAutomaticPlan(
            authorization_id=self.pix_auto_auth_id,
            status=self.pix_auto_status,
            conciliation_id=self.pix_auto_conciliation_id,
            customer_id=self.pix_auto_customer_id,
            cancellation_reason=self.pix_auto_cancellation_reason,
            start_date=self.pix_auto_start_date,
            finish_date=self.pix_auto_finish_date,
            first_amount=from_cents(self.pix_auto_first_cents),
            installment_amount=from_cents(self.pix_auto_installment_cents),
            installments=installments,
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
    item_names: Annotated[tuple[str, ...], Json]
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
_ORDER_COLUMNS: Final = ", ".join(OrderRow.model_fields)
_order_rows: TypeAdapter[list[OrderRow]] = TypeAdapter(list[OrderRow])
_line_rows: TypeAdapter[list[LineRow]] = TypeAdapter(list[LineRow])
_card_rows: TypeAdapter[list[CardRow]] = TypeAdapter(list[CardRow])
_installment_rows: TypeAdapter[list[InstallmentRow]] = TypeAdapter(list[InstallmentRow])
_refund_rows: TypeAdapter[list[RefundRow]] = TypeAdapter(list[RefundRow])


def as_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, object]]:
    return [dict(row) for row in rows]


def timestamp(value: datetime) -> str:
    """ISO 8601 em UTC com largura fixa, para que a ordem do texto seja a ordem do tempo."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


async def fetch_all(connection: aiosqlite.Connection, sql: str, params: Params) -> list[dict[str, object]]:
    """Executa e lê tudo de uma vez.

    A conexão de leitura é compartilhada: um cursor aberto entre os dois passos prenderia todos à foto antiga do
    banco, e um pedido recém-gravado pareceria não existir.
    """
    return as_dicts(await connection.execute_fetchall(sql, params))


async def fetch_orders(connection: aiosqlite.Connection, condition: str, params: Params) -> tuple[Order, ...]:
    """`condition` é sempre um trecho fixo do código; valores só entram por `params`."""
    found = await fetch_all(connection, f"SELECT {_ORDER_COLUMNS} FROM orders {condition}", params)  # noqa: S608
    rows = _order_rows.validate_python(found)
    if not rows:
        return ()
    ids = {"ids": json.dumps([str(row.id) for row in rows])}
    lines = await _fetch_lines(connection, ids, rows)
    cards = await _fetch_cards(connection, ids, rows)
    installments = await _fetch_installments(connection, ids, rows)
    refunds = await _fetch_refunds(connection, ids)
    return tuple(
        row.to_order(tuple(lines[row.id]), tuple(cards[row.id]), tuple(installments[row.id]), refunds.get(row.id))
        for row in rows
    )


async def _fetch_lines(
    connection: aiosqlite.Connection, ids: Params, rows: list[OrderRow]
) -> dict[UUID, list[OrderLine]]:
    grouped: dict[UUID, list[OrderLine]] = {row.id: [] for row in rows}
    found = await fetch_all(
        connection,
        "SELECT order_id, item_id, item_name, amount_cents, price_cents FROM order_lines "
        "WHERE order_id IN (SELECT value FROM json_each(:ids)) ORDER BY order_id, position",
        ids,
    )
    for line in _line_rows.validate_python(found):
        grouped[line.order_id].append(line.to_line())
    return grouped


async def _fetch_cards(
    connection: aiosqlite.Connection, ids: Params, rows: list[OrderRow]
) -> dict[UUID, list[OrderCard]]:
    grouped: dict[UUID, list[OrderCard]] = {row.id: [] for row in rows}
    found = await fetch_all(
        connection,
        "SELECT order_id, position, amount_cents, installments, payment_id, installment_id FROM order_cards "
        "WHERE order_id IN (SELECT value FROM json_each(:ids)) ORDER BY order_id, position",
        ids,
    )
    for card in _card_rows.validate_python(found):
        grouped[card.order_id].append(card.to_card())
    return grouped


async def _fetch_installments(
    connection: aiosqlite.Connection, ids: Params, rows: list[OrderRow]
) -> dict[UUID, list[OrderInstallment]]:
    grouped: dict[UUID, list[OrderInstallment]] = {row.id: [] for row in rows}
    found = await fetch_all(
        connection,
        "SELECT order_id, number, amount_cents, due_date, status, payment_id, instruction_id, paid_at, returned_at, "
        "attempts, stuck_alert_at FROM order_installments WHERE order_id IN (SELECT value FROM json_each(:ids)) "
        "ORDER BY order_id, number",
        ids,
    )
    for inst in _installment_rows.validate_python(found):
        grouped[inst.order_id].append(inst.to_installment())
    return grouped


async def _fetch_refunds(connection: aiosqlite.Connection, ids: Params) -> dict[UUID, RefundRequest]:
    found = await fetch_all(
        connection,
        "SELECT order_id, state, reason, comment, requested_at, closed_at FROM refund_requests "
        "WHERE order_id IN (SELECT value FROM json_each(:ids))",
        ids,
    )
    return {row.order_id: row.to_request() for row in _refund_rows.validate_python(found)}
