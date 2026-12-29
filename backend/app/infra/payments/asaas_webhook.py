"""Traduz o webhook do Asaas para o evento de domínio."""

import logging
from typing import Final
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from app.domain.errors import InvalidInputError
from app.domain.models import MAX_PIX_AUTOMATIC_INSTALLMENTS, OrderId, PaymentEvent, PaymentEventKind
from app.infra.payments.asaas_schemas import (
    AsaasWebhook,
    AsaasWebhookAuthorization,
    AsaasWebhookPayment,
    AsaasWebhookPaymentInstruction,
)
from app.infra.payments.dates import iso_date

logger = logging.getLogger(__name__)

_KINDS: Final = {
    "PAYMENT_CONFIRMED": PaymentEventKind.PAID,
    "PAYMENT_RECEIVED": PaymentEventKind.PAID,
    "PAYMENT_OVERDUE": PaymentEventKind.EXPIRED,
    "PAYMENT_DELETED": PaymentEventKind.EXPIRED,
    "PAYMENT_REPROVED_BY_RISK_ANALYSIS": PaymentEventKind.DECLINED,
    "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED": PaymentEventKind.DECLINED,
    "PAYMENT_REFUNDED": PaymentEventKind.REFUNDED,
    "PAYMENT_CHARGEBACK_REQUESTED": PaymentEventKind.DISPUTED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED": PaymentEventKind.PIX_AUTO_ACTIVATED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED": PaymentEventKind.PIX_AUTO_CANCELLED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED": PaymentEventKind.PIX_AUTO_EXPIRED,
    "PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED": PaymentEventKind.PIX_AUTO_REFUSED,
    "PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED": PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED,
    "PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED": PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED,
    "PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CANCELLED": PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED,
}
_INSTALLMENT_NUMBERS: Final = frozenset(str(n) for n in range(1, MAX_PIX_AUTOMATIC_INSTALLMENTS + 1))
_adapter: TypeAdapter[AsaasWebhook] = TypeAdapter(AsaasWebhook)


def parse_webhook(body: bytes) -> PaymentEvent:
    """Corpo ilegível é recusado: a fila do Asaas pausa e guarda o evento, em vez de o pagamento sumir calado."""
    try:
        webhook = _adapter.validate_json(body)
    except ValidationError as exc:
        fields = [".".join(map(str, error["loc"])) for error in exc.errors(include_input=False, include_url=False)]
        logger.exception("webhook_unreadable", extra={"fields": fields})
        raise InvalidInputError from exc
    payment = webhook.payment or AsaasWebhookPayment()
    instruction = webhook.payment_instruction or AsaasWebhookPaymentInstruction()
    auth, auth_id = _authorization_of(webhook.authorization, instruction.authorization)
    order_id, card_position, installment_number = _reference(payment.external_reference)
    if order_id is None:
        order_id = _parse_uuid(auth.contract_id)
    immediate = auth.immediate_qr_code
    return PaymentEvent(
        event_id=webhook.id,
        type=webhook.event,
        kind=_KINDS.get(webhook.event, PaymentEventKind.IGNORED),
        payment_id=payment.id or instruction.payment_id,
        installment_id=payment.installment,
        order_id=order_id,
        card_position=card_position,
        value=payment.value,
        installment_number=installment_number,
        due_date=iso_date(instruction.due_date),
        authorization_id=auth_id,
        conciliation_id=immediate.conciliation_identifier if immediate is not None else None,
        customer_id=payment.customer or auth.customer_id,
        instruction_id=instruction.id,
        cancellation_reason=auth.cancellation_reason,
    )


def _authorization_of(
    direct: AsaasWebhookAuthorization | None, nested: AsaasWebhookAuthorization | str | None
) -> tuple[AsaasWebhookAuthorization, str | None]:
    if direct is not None:
        return direct, direct.id
    if isinstance(nested, AsaasWebhookAuthorization):
        return nested, nested.id
    return AsaasWebhookAuthorization(), nested


def _parse_uuid(value: str | None) -> OrderId | None:
    if not value:
        return None
    try:
        return OrderId(UUID(value))
    except ValueError:
        return None


def _reference(reference: str | None) -> tuple[OrderId | None, int | None, int | None]:
    """O pedido e o sufixo: cartão ("código/1" ou "/2") ou parcela do Pix Automático ("código/p1" a "/p12").

    Cobranças criadas à mão no painel do Asaas têm outra referência, ou nenhuma.
    """
    order_id, separator, suffix = (reference or "").partition("/")
    order = _parse_uuid(order_id)
    if order is None:
        return None, None, None
    if not separator:
        return order, None, None
    if suffix in {"1", "2"}:
        return order, int(suffix), None
    if suffix.startswith("p") and suffix[1:] in _INSTALLMENT_NUMBERS:
        return order, None, int(suffix[1:])
    return None, None, None
