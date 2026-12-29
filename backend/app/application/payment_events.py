"""Webhook de pagamento: um evento, uma transação, efeito único por pedido."""

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID, uuid7

from app.application.pix_automatic_events import PIX_AUTO_EVENT_KINDS, apply_pix_automatic_event
from app.domain.errors import NotFoundError
from app.domain.lifecycle import next_status
from app.domain.models import (
    PAYMENT_EMAILS,
    EmailKind,
    MuralEntryId,
    Order,
    OrderCard,
    OrderId,
    OrderInstallment,
    OrderStatus,
    OutboxId,
    PaymentEvent,
    PaymentEventKind,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticCharge,
)
from app.domain.money import CENT
from app.domain.pricing import matches_expected_value

if TYPE_CHECKING:
    from app.domain.ports import OrderNotifier, OrderRepository, PaymentEventTransaction, Wakeable

logger = logging.getLogger(__name__)

_MONEY_BACK: Final = frozenset({PaymentEventKind.REFUNDED, PaymentEventKind.DISPUTED})
_AUTHORIZATION_KINDS: Final = {
    PixAutoAuthStatus.ACTIVE: PaymentEventKind.PIX_AUTO_ACTIVATED,
    PixAutoAuthStatus.CANCELLED: PaymentEventKind.PIX_AUTO_CANCELLED,
    PixAutoAuthStatus.REFUSED: PaymentEventKind.PIX_AUTO_REFUSED,
    PixAutoAuthStatus.EXPIRED: PaymentEventKind.PIX_AUTO_EXPIRED,
}


class PaymentEventService:
    def __init__(
        self,
        *,
        orders: OrderRepository,
        notifier: OrderNotifier,
        email_worker: Wakeable,
        pix_auto_worker: Wakeable | None = None,
    ) -> None:
        self._orders: OrderRepository = orders
        self._notifier: OrderNotifier = notifier
        self._email_worker: Wakeable = email_worker
        self._pix_auto_worker: Wakeable | None = pix_auto_worker

    async def handle(self, event: PaymentEvent) -> OrderStatus | None:
        """Aplica o evento e devolve o novo status, ou `None` se nada mudou."""
        now = datetime.now(UTC)
        async with self._orders.payment_event_transaction() as tx:
            if not await tx.record_event(event, received_at=now):
                return None
            order = await tx.find_order(event)
            if order is None:
                return None
            if order.method is PaymentMethod.PIX_AUTOMATIC and order.pix_automatic is not None:
                outcome = await apply_pix_automatic_event(tx, order, order.pix_automatic, event, now=now)
                status, notify, has_emails, wake_pix_auto = (
                    outcome.status,
                    outcome.notify,
                    outcome.wake_email,
                    outcome.wake_pix_auto,
                )
            else:
                status, has_emails = await _apply_standard(tx, order, event, now=now)
                notify, wake_pix_auto = status is not None, False
        if notify:
            self._notifier.notify(order.id)
        if has_emails:
            self._email_worker.wake()
        if wake_pix_auto and self._pix_auto_worker is not None:
            self._pix_auto_worker.wake()
        return status

    async def confirm_cards(self, order: Order) -> OrderStatus | None:
        """Os dois cartões foram cobrados. Segue o mesmo caminho do webhook, e repetir não muda nada."""
        return await self.handle(
            PaymentEvent(
                event_id=f"two-cards-{order.id}",
                type="TWO_CARDS_CAPTURED",
                kind=PaymentEventKind.PAID,
                order_id=order.id,
                value=order.total,
            )
        )

    async def settle_authorization(self, order: Order, found: PixAutomaticCharge) -> None:
        """Aplica o que uma consulta descobriu sobre a autorização, como se o aviso tivesse chegado."""
        kind = _AUTHORIZATION_KINDS.get(found.status)
        if kind is None:
            return
        _ = await self.handle(
            PaymentEvent(
                event_id=f"pix-auto-{found.authorization_id}-{found.status}",
                type="PIX_AUTOMATIC_AUTHORIZATION_CHECKED",
                kind=kind,
                order_id=order.id,
                authorization_id=found.authorization_id,
                conciliation_id=found.conciliation_id,
                customer_id=found.customer_id,
            )
        )

    async def settle_installment(self, order: Order, installment: OrderInstallment, kind: PaymentEventKind) -> None:
        """Aplica o desfecho que uma consulta encontrou para uma parcela, como se o aviso tivesse chegado."""
        _ = await self.handle(
            PaymentEvent(
                event_id=f"pix-auto-{installment.payment_id}-{kind}",
                type="PAYMENT_CHECKED",
                kind=kind,
                order_id=order.id,
                payment_id=installment.payment_id,
                installment_number=installment.number,
                value=installment.amount,
            )
        )

    async def simulate_confirmation(self, order_id: UUID) -> None:
        """Só para o gateway mock: confirma pelo mesmo caminho do webhook real."""
        order = await self._orders.get(OrderId(order_id))
        if order is None:
            raise NotFoundError
        if order.method is PaymentMethod.PIX_AUTOMATIC and order.pix_automatic is not None:
            plan = order.pix_automatic
            _ = await self.handle(
                PaymentEvent(
                    event_id=f"mock-{uuid7()}",
                    type="PAYMENT_RECEIVED",
                    kind=PaymentEventKind.PAID,
                    payment_id=f"pay_mock_{order.id.hex}_p1",
                    order_id=order.id,
                    installment_number=1,
                    value=plan.first_amount,
                )
            )
            _ = await self.handle(
                PaymentEvent(
                    event_id=f"mock-{uuid7()}",
                    type="PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED",
                    kind=PaymentEventKind.PIX_AUTO_ACTIVATED,
                    order_id=order.id,
                    authorization_id=plan.authorization_id,
                )
            )
            return
        _ = await self.handle(
            PaymentEvent(
                event_id=f"mock-{uuid7()}",
                type="PAYMENT_CONFIRMED",
                kind=PaymentEventKind.PAID,
                payment_id=order.gateway_payment_id,
                order_id=order.id,
                value=(order.total / order.installments).quantize(CENT),
            )
        )


async def _apply_standard(
    tx: PaymentEventTransaction, order: Order, event: PaymentEvent, *, now: datetime
) -> tuple[OrderStatus | None, bool]:
    if event.kind in PIX_AUTO_EVENT_KINDS:
        return None, False
    if event.card_position is not None and not await _both_cards_returned(tx, order, event, now=now):
        return None, False
    status = _decide(order, event)
    if status is None:
        return None, False
    return status, await _apply(tx, order, event, status, now=now)


async def _both_cards_returned(
    tx: PaymentEventTransaction, order: Order, event: PaymentEvent, *, now: datetime
) -> bool:
    """Trata o aviso de um só dos dois cartões. Quem cobra e desfaz é o site: daqui só interessa dinheiro que volta.

    O pedido só vira `refunded` quando os dois valores voltaram.
    """
    card = next((card for card in order.cards if card.position == event.card_position), None)
    if card is None or order.status is not OrderStatus.PAID or event.kind not in _MONEY_BACK:
        return False
    # "card" no nome esconderia o número: o log apaga campos de cartão.
    context = {"order_id": str(order.id), "position": card.position, "kind": event.kind.value}
    if not _is_charge_of(card, event):
        # A reserva de uma tentativa anterior tem a mesma referência, e soltá-la também gera um aviso.
        logger.info("other_charge_returned", extra=context)
        return False
    if await tx.mark_card_returned(order.id, card.position, at=now):
        return True
    logger.warning("one_card_returned", extra=context)
    return False


def _is_charge_of(card: OrderCard, event: PaymentEvent) -> bool:
    """Cada parcela avisa com o próprio código, e só o de uma delas está guardado: aí vale o do parcelamento."""
    if card.installment_id is not None and event.installment_id == card.installment_id:
        return True
    return card.payment_id is not None and event.payment_id == card.payment_id


def _decide(order: Order, event: PaymentEvent) -> OrderStatus | None:
    status = next_status(order.status, event.kind)
    if order.status is OrderStatus.REFUNDED and event.kind is PaymentEventKind.PAID:
        # Contestação ganha, por exemplo: o dinheiro ficou, mas `refunded` é final. Quem decide é o extrato do Asaas.
        logger.warning("paid_event_after_refund", extra={"order_id": str(order.id), "event_id": event.event_id})
    if status is not OrderStatus.PAID:
        return status
    if event.value is None or not matches_expected_value(
        event.value, total=order.total, installments=order.installments
    ):
        logger.error("payment_value_mismatch", extra={"order_id": str(order.id), "event_id": event.event_id})
        return None
    return status


async def _apply(
    tx: PaymentEventTransaction, order: Order, event: PaymentEvent, status: OrderStatus, *, now: datetime
) -> bool:
    """Devolve se pôs algum e-mail na fila."""
    emails: tuple[EmailKind, ...] = ()
    await tx.set_status(order.id, status, paid_at=now if status is OrderStatus.PAID else None)
    if status is OrderStatus.PAID:
        if order.message is not None:
            await tx.publish_mural_entry(MuralEntryId(uuid7()), order.id, at=now)
        # Pago depois de anonimizado, o pedido não tem mais para quem mandar o recibo.
        emails = PAYMENT_EMAILS if order.payer_email is not None else (EmailKind.COUPLE_ALERT,)
    elif status is OrderStatus.REFUNDED:
        await tx.remove_mural_entry(order.id)
        # Na contestação quem devolve é a operadora, e um pedido que não constava como pago não teve recibo.
        was_returned = event.kind is PaymentEventKind.REFUNDED and order.status is OrderStatus.PAID
        if was_returned and order.payer_email is not None:
            emails = (EmailKind.REFUND_DONE,)
    for kind in emails:
        await tx.enqueue_email(OutboxId(uuid7()), order.id, kind, at=now)
    return bool(emails)
