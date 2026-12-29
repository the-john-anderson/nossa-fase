"""Eventos de pagamento específicos do Pix Automático, sempre idempotentes e seguros fora de ordem."""

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from uuid import uuid7

from app.domain.models import (
    PAYMENT_EMAILS,
    EmailKind,
    InstallmentStatus,
    MuralEntryId,
    Order,
    OrderInstallment,
    OrderStatus,
    OutboxId,
    PaymentEvent,
    PaymentEventKind,
    PixAutoAuthStatus,
    PixAutomaticPlan,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from app.domain.ports import PaymentEventTransaction

    type _EventHandler = Callable[
        [PaymentEventTransaction, Order, PixAutomaticPlan, PaymentEvent, datetime], Awaitable[PixAutoOutcome]
    ]

logger = logging.getLogger(__name__)

PIX_AUTO_EVENT_KINDS: Final = frozenset(
    {
        PaymentEventKind.PIX_AUTO_ACTIVATED,
        PaymentEventKind.PIX_AUTO_CANCELLED,
        PaymentEventKind.PIX_AUTO_EXPIRED,
        PaymentEventKind.PIX_AUTO_REFUSED,
        PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED,
        PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED,
        PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED,
    }
)


# Nada mais será debitado. `EXPIRED` fica de fora: o aviso de ativação ainda pode desmenti-lo.
_ENDED: Final = frozenset({PixAutoAuthStatus.REFUSED, PixAutoAuthStatus.CANCELLED})
_SETTLED: Final = frozenset({InstallmentStatus.PAID, InstallmentStatus.REFUNDED})
_MISSED: Final = frozenset({InstallmentStatus.REFUSED, InstallmentStatus.CANCELLED})
_OPEN: Final = frozenset({InstallmentStatus.SCHEDULED, InstallmentStatus.CREATED})


@dataclass(frozen=True, slots=True)
class PixAutoOutcome:
    status: OrderStatus | None = None
    notify: bool = False
    wake_email: bool = False
    wake_pix_auto: bool = False


async def apply_pix_automatic_event(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, *, now: datetime
) -> PixAutoOutcome:
    handler = _HANDLERS.get(event.kind)
    if handler is None or not await _settle_authorization(tx, order, plan, event):
        return PixAutoOutcome()
    return await handler(tx, order, plan, event, now)


async def _settle_authorization(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent
) -> bool:
    """Guarda os códigos que faltarem. `False` se o aviso é de outra autorização do mesmo pedido.

    Quando a resposta da criação se perde, uma segunda tentativa pode criar outra. Vale a que o convidado ativou, e o
    vencimento da que sobrou não pode encerrar a que está valendo.
    """
    if event.authorization_id is None:
        return True
    activated = event.kind is PaymentEventKind.PIX_AUTO_ACTIVATED
    if plan.authorization_id not in {None, event.authorization_id} and not (
        activated and plan.status is not PixAutoAuthStatus.ACTIVE
    ):
        logger.warning("other_authorization_ignored", extra={"order_id": str(order.id), "event_id": event.event_id})
        return False
    # Na ativação, também: a anonimização pode ter apagado o código do cliente, e as parcelas precisam dele.
    if activated or plan.authorization_id is None:
        await tx.link_authorization(
            order.id,
            authorization_id=event.authorization_id,
            conciliation_id=event.conciliation_id,
            customer_id=event.customer_id,
        )
    return True


async def _handle_paid(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    context = {"order_id": str(order.id), "event_id": event.event_id}
    inst = _match_paid_installment(plan, event)
    if inst is None or event.value != inst.amount:
        logger.error("pix_auto_payment_unmatched" if inst is None else "payment_value_mismatch", extra=context)
        return PixAutoOutcome()
    if inst.number == 1 and order.status is not OrderStatus.REFUNDED:
        return await _pay_first_installment(tx, order, plan, event.payment_id, now=now)
    if order.status is OrderStatus.REFUNDED:
        logger.warning("paid_event_after_refund", extra=context)
    if inst.status in _SETTLED:
        return PixAutoOutcome()
    await tx.mark_installment_paid(order.id, inst.number, payment_id=event.payment_id, at=now)
    if order.status is OrderStatus.REFUNDED:
        # O débito saiu antes de o cancelamento valer. O dinheiro entrou, e só o casal pode devolvê-lo.
        return await _alert_couple(tx, order, now=now)
    return PixAutoOutcome(notify=True)


async def _pay_first_installment(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, payment_id: str | None, *, now: datetime
) -> PixAutoOutcome:
    first = plan.installments[0]
    if first.status in _SETTLED:
        if first.status is InstallmentStatus.PAID and first.payment_id is None and payment_id is not None:
            await tx.mark_installment_paid(order.id, 1, payment_id=payment_id, at=now)
        return PixAutoOutcome()
    await tx.mark_installment_paid(order.id, 1, payment_id=payment_id, at=now)
    if order.status is OrderStatus.PAID:
        return PixAutoOutcome(notify=True)
    await _mark_order_paid(tx, order, now=now)
    if plan.status in _ENDED:
        # A recusa ou o cancelamento chegou antes do pagamento, quando ainda não havia o que explicar a ninguém.
        await _enqueue_stopped_and_alert(tx, order, now=now)
    return PixAutoOutcome(status=OrderStatus.PAID, notify=True, wake_email=True)


async def _handle_activated(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    if order.status is OrderStatus.REFUNDED:
        # Ativada depois da devolução: a rotina a cancela no gateway.
        return PixAutoOutcome(wake_pix_auto=True)
    if plan.status in {PixAutoAuthStatus.CREATED, PixAutoAuthStatus.EXPIRED} or _replaces(plan, event):
        await tx.set_pix_automatic_status(order.id, PixAutoAuthStatus.ACTIVE)
        await tx.reschedule_installments(order.id)
        plan = plan.model_copy(update={"status": PixAutoAuthStatus.ACTIVE})
    # Só é ativada depois do primeiro pagamento, mesmo que o aviso dele ainda não tenha chegado.
    paid = await _pay_first_installment(tx, order, plan, None, now=now)
    return PixAutoOutcome(status=paid.status, notify=True, wake_email=paid.wake_email, wake_pix_auto=True)


def _replaces(plan: PixAutomaticPlan, event: PaymentEvent) -> bool:
    return event.authorization_id is not None and plan.authorization_id not in {None, event.authorization_id}


async def _handle_ended(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    refused = event.kind is PaymentEventKind.PIX_AUTO_REFUSED
    status = PixAutoAuthStatus.REFUSED if refused else PixAutoAuthStatus.CANCELLED
    if plan.status in _ENDED:
        return PixAutoOutcome()
    await tx.set_pix_automatic_status(order.id, status, reason=event.cancellation_reason)
    await tx.cancel_scheduled_installments(order.id)
    if order.status is OrderStatus.PENDING:
        await tx.set_status(order.id, OrderStatus.EXPIRED, paid_at=None)
        return PixAutoOutcome(status=OrderStatus.EXPIRED, notify=True)
    if order.status is OrderStatus.PAID and plan.paid_count < len(plan.installments):
        await _enqueue_stopped_and_alert(tx, order, now=now)
        return PixAutoOutcome(notify=True, wake_email=True)
    return PixAutoOutcome(notify=True)


async def _handle_expired(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, _event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    if plan.status in _ENDED:
        return PixAutoOutcome()
    await tx.set_pix_automatic_status(order.id, PixAutoAuthStatus.EXPIRED)
    await tx.cancel_scheduled_installments(order.id)
    if order.status is OrderStatus.PENDING:
        await tx.set_status(order.id, OrderStatus.EXPIRED, paid_at=None)
        return PixAutoOutcome(status=OrderStatus.EXPIRED, notify=True)
    if order.status is OrderStatus.PAID and any(inst.status in _OPEN for inst in plan.installments):
        # O prazo só costuma acabar com tudo pago. Se faltou parcela, é porque ela não pôde ser cobrada.
        await _enqueue_stopped_and_alert(tx, order, now=now)
        return PixAutoOutcome(notify=True, wake_email=True)
    return PixAutoOutcome(notify=True)


async def _handle_instruction(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    inst = _match_installment(plan, event) or _match_by_due_date(plan, event)
    if inst is None or inst.status in _SETTLED:
        return PixAutoOutcome()
    if event.kind is PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED:
        # Pode chegar antes de a resposta da criação ser gravada.
        status = InstallmentStatus.CREATED if inst.status is InstallmentStatus.SCHEDULED else inst.status
    elif event.kind is PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED:
        status = InstallmentStatus.REFUSED
    else:
        status = InstallmentStatus.CANCELLED
    await tx.mark_installment_status(
        order.id, inst.number, status, payment_id=event.payment_id, instruction_id=event.instruction_id
    )
    if status not in _MISSED or inst.status in _MISSED:
        return PixAutoOutcome(notify=True)
    return await _report_missed(tx, order, plan, inst, now=now)


async def _report_missed(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, inst: OrderInstallment, *, now: datetime
) -> PixAutoOutcome:
    """Com a autorização encerrada, o casal já soube que o resto não vem."""
    if order.status is not OrderStatus.PAID or plan.status is not PixAutoAuthStatus.ACTIVE:
        return PixAutoOutcome(notify=True)
    logger.warning("pix_auto_installment_missed", extra={"order_id": str(order.id), "installment_number": inst.number})
    return await _alert_couple(tx, order, now=now)


async def _handle_refund(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    context = {"order_id": str(order.id), "event_id": event.event_id}
    inst = _match_refund_installment(plan, event)
    if inst is None:
        logger.warning("pix_auto_refund_unmatched", extra=context)
        return PixAutoOutcome()
    if inst.status is InstallmentStatus.REFUNDED or (
        # Só se devolve o que foi pago: com o valor conferido, o estorno vale também pelo aviso que não chegou.
        inst.status is not InstallmentStatus.PAID and event.value != inst.amount
    ):
        return PixAutoOutcome()
    all_returned = await tx.mark_installment_returned(order.id, inst.number, payment_id=event.payment_id, at=now)
    if order.status is OrderStatus.REFUNDED:
        return PixAutoOutcome(notify=True)
    if not all_returned:
        logger.warning("pix_auto_partial_refund", extra={**context, "installment_number": inst.number})
        return PixAutoOutcome(notify=True)
    await tx.cancel_scheduled_installments(order.id)
    await tx.set_status(order.id, OrderStatus.REFUNDED, paid_at=None)
    await tx.remove_mural_entry(order.id)
    send_receipt = event.kind is PaymentEventKind.REFUNDED and order.payer_email is not None
    if send_receipt:
        await tx.enqueue_email(OutboxId(uuid7()), order.id, EmailKind.REFUND_DONE, at=now)
    # A autorização continua valendo no banco do convidado até a rotina cancelá-la.
    return PixAutoOutcome(status=OrderStatus.REFUNDED, notify=True, wake_email=send_receipt, wake_pix_auto=True)


async def _handle_failure(
    tx: PaymentEventTransaction, order: Order, plan: PixAutomaticPlan, event: PaymentEvent, now: datetime
) -> PixAutoOutcome:
    if order.status is OrderStatus.PENDING:
        if event.installment_number not in {None, 1}:
            return PixAutoOutcome()
        target = OrderStatus.EXPIRED if event.kind is PaymentEventKind.EXPIRED else OrderStatus.DECLINED
        await tx.cancel_scheduled_installments(order.id)
        await tx.set_status(order.id, target, paid_at=None)
        return PixAutoOutcome(status=target, notify=True)
    inst = _match_installment(plan, event)
    if inst is None or inst.status is not InstallmentStatus.CREATED:
        return PixAutoOutcome()
    # Venceu sem débito, ou a cobrança foi apagada no painel do gateway.
    status = InstallmentStatus.REFUSED if plan.status is PixAutoAuthStatus.ACTIVE else InstallmentStatus.CANCELLED
    await tx.mark_installment_status(order.id, inst.number, status)
    return await _report_missed(tx, order, plan, inst, now=now)


_HANDLERS: Final[dict[PaymentEventKind, _EventHandler]] = {
    PaymentEventKind.PAID: _handle_paid,
    PaymentEventKind.PIX_AUTO_ACTIVATED: _handle_activated,
    PaymentEventKind.PIX_AUTO_REFUSED: _handle_ended,
    PaymentEventKind.PIX_AUTO_CANCELLED: _handle_ended,
    PaymentEventKind.PIX_AUTO_EXPIRED: _handle_expired,
    PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED: _handle_instruction,
    PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED: _handle_instruction,
    PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED: _handle_instruction,
    PaymentEventKind.REFUNDED: _handle_refund,
    PaymentEventKind.DISPUTED: _handle_refund,
    PaymentEventKind.EXPIRED: _handle_failure,
    PaymentEventKind.DECLINED: _handle_failure,
}


async def _mark_order_paid(tx: PaymentEventTransaction, order: Order, *, now: datetime) -> None:
    await tx.set_status(order.id, OrderStatus.PAID, paid_at=now)
    if order.message is not None:
        await tx.publish_mural_entry(MuralEntryId(uuid7()), order.id, at=now)
    emails = PAYMENT_EMAILS if order.payer_email is not None else (EmailKind.COUPLE_ALERT,)
    for kind in emails:
        await tx.enqueue_email(OutboxId(uuid7()), order.id, kind, at=now)


async def _enqueue_stopped_and_alert(tx: PaymentEventTransaction, order: Order, *, now: datetime) -> None:
    await tx.enqueue_email(OutboxId(uuid7()), order.id, EmailKind.PIX_AUTO_ALERT, at=now)
    if order.payer_email is not None:
        await tx.enqueue_email(OutboxId(uuid7()), order.id, EmailKind.PIX_AUTO_STOPPED, at=now)


async def _alert_couple(tx: PaymentEventTransaction, order: Order, *, now: datetime) -> PixAutoOutcome:
    await tx.enqueue_email(OutboxId(uuid7()), order.id, EmailKind.PIX_AUTO_ALERT, at=now)
    return PixAutoOutcome(notify=True, wake_email=True)


def _match_installment(plan: PixAutomaticPlan, event: PaymentEvent) -> OrderInstallment | None:
    if event.installment_number is not None:
        return next((inst for inst in plan.installments if inst.number == event.installment_number), None)
    if event.payment_id is not None:
        return next((inst for inst in plan.installments if inst.payment_id == event.payment_id), None)
    return None


def _match_by_due_date(plan: PixAutomaticPlan, event: PaymentEvent) -> OrderInstallment | None:
    """O aviso da instrução não traz a nossa referência, e o código da cobrança pode ainda não estar gravado."""
    candidates = (
        inst
        for inst in plan.installments
        if inst.number > 1 and inst.payment_id is None and inst.due_date == event.due_date
    )
    return next(candidates, None)


def _match_paid_installment(plan: PixAutomaticPlan, event: PaymentEvent) -> OrderInstallment | None:
    if (matched := _match_installment(plan, event)) is not None:
        return matched
    if event.installment_number is not None or not plan.installments:
        return None
    # A cobrança do QR Code é criada pelo gateway e vem sem a nossa referência.
    first = plan.installments[0]
    if event.payment_id is not None and first.payment_id is not None and first.payment_id != event.payment_id:
        return None
    return first


def _match_refund_installment(plan: PixAutomaticPlan, event: PaymentEvent) -> OrderInstallment | None:
    """Sem certeza de qual parcela voltou, não escolhe nenhuma: errar aqui dá por devolvido o que o casal recebeu."""
    if (matched := _match_installment(plan, event)) is not None:
        return matched
    if event.installment_number is not None:
        return None
    # O código de uma cobrança conhecida já teria sido achado: só resta uma parcela paga de que ainda não o temos.
    candidates = [
        inst
        for inst in plan.installments
        if inst.status is InstallmentStatus.PAID
        and (event.payment_id is None or inst.payment_id is None)
        and event.value in {None, inst.amount}
    ]
    first = next(iter(plan.installments), None)
    if first is not None and first.status is InstallmentStatus.CREATED and first.payment_id is None:
        # O estorno chegou antes do pagamento do QR Code, a única cobrança que não tem a nossa referência.
        candidates.append(first)
    return candidates[0] if len(candidates) == 1 else None
