"""Fábricas de dados válidos. Os testes mudam só o campo que interessa."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final
from uuid import uuid7

from polyfactory.factories.pydantic_factory import ModelFactory
from pydantic import SecretStr

from app.domain.models import (
    PRIVACY_VERSION,
    Billing,
    Card,
    CardPayment,
    ChargeState,
    ImmortalTier,
    LineInput,
    Order,
    OrderId,
    OrderLine,
    OrderOrigin,
    OrderStatus,
    Payer,
    PaymentEvent,
    PaymentEventKind,
    PaymentMethod,
    PixPayment,
    PlaceOrder,
    PlaceQuadroOrder,
)

VALID_CPF: Final = "52998224725"
VALID_PHONE: Final = "11999999999"
VALID_CARD: Final = "4111111111111111"
DECLINED_CARD: Final = "4000000000000002"
AMBIGUOUS_CARD: Final = "4000000000000044"
CAPTURE_REFUSED_CARD: Final = "4000000000000028"
SECOND_CARD: Final = "5555555555554444"

type Json = dict[str, object]

# O pedido padrão tem recado comum: R$ 320,00 em presentes mais R$ 1,00.
WITHOUT_MESSAGE: Final[Json] = {"immortal_tier": "none", "message": None, "nickname": None}


class LineInputFactory(ModelFactory[LineInput]):
    item_id = "sofa-soneca"
    amount = Decimal("320.00")


class PayerFactory(ModelFactory[Payer]):
    full_name = "Maria da Silva"
    cpf = SecretStr(VALID_CPF)
    email = "maria@example.com"
    phone = VALID_PHONE


class CardFactory(ModelFactory[Card]):
    holder_name = "MARIA DA SILVA"
    number = SecretStr(VALID_CARD)
    expiry_month = "05"
    expiry_year = "2090"
    cvv = SecretStr("123")


class BillingFactory(ModelFactory[Billing]):
    postal_code = "01001000"
    address_number = "123"


class CardPaymentFactory(ModelFactory[CardPayment]):
    installments = 1
    card = CardFactory
    billing = BillingFactory


class PlaceOrderFactory(ModelFactory[PlaceOrder]):
    immortal_tier = ImmortalTier.COMMON
    message = "Felicidades!"
    nickname = "Tia do Pavê"
    privacy_version = PRIVACY_VERSION
    expected_total = None

    @classmethod
    def lines(cls) -> tuple[LineInput, ...]:
        return (LineInputFactory.build(),)

    @classmethod
    def payer(cls) -> Payer:
        return PayerFactory.build()

    @classmethod
    def payment(cls) -> PixPayment:
        return PixPayment(method="pix")


class OrderFactory(ModelFactory[Order]):
    status = OrderStatus.PENDING
    charge_state = ChargeState.IN_FLIGHT
    origin = OrderOrigin.SHOP
    frame_name = None
    nickname = "Tia do Pavê"
    message = "Felicidades!"
    immortal_tier = ImmortalTier.COMMON
    lines = (
        OrderLine(
            item_id="sofa-soneca",
            name="Sofá da Soneca Lendária",
            amount=Decimal("320.00"),
            price=Decimal("3200.00"),
        ),
    )
    gifts_total = Decimal("320.00")
    immortal_total = Decimal("1.00")
    method = PaymentMethod.PIX
    installments = 1
    payer_name = "Maria da Silva"
    payer_email = "maria@example.com"
    gateway_payment_id = None
    gateway_installment_id = None
    pix = None
    boleto = None
    cards = ()
    pix_automatic = None
    created_at = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    paid_at = None
    privacy_version = PRIVACY_VERSION
    privacy_accepted_at = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    anonymized_at = None
    refund = None

    @classmethod
    def id(cls) -> OrderId:
        return OrderId(uuid7())


class QuadroOrderFactory(OrderFactory):
    """Presente de R$ 150,00 do Quadro dos Apoiadores, com o nome que vai para a parede."""

    origin = OrderOrigin.QUADRO
    frame_name = "Tio Carlos e Tia Ana"
    nickname = None
    message = None
    immortal_tier = ImmortalTier.NONE
    lines = ()
    gifts_total = Decimal("150.00")
    immortal_total = Decimal("0.00")


class PaymentEventFactory(ModelFactory[PaymentEvent]):
    type = "PAYMENT_CONFIRMED"
    kind = PaymentEventKind.PAID
    payment_id = None
    installment_id = None
    card_position = None
    value = Decimal("321.00")
    installment_number = None
    due_date = None
    authorization_id = None
    conciliation_id = None
    customer_id = None
    instruction_id = None
    cancellation_reason = None

    @classmethod
    def event_id(cls) -> str:
        return f"evt_{uuid7()}"

    @classmethod
    def order_id(cls) -> OrderId:
        return OrderId(uuid7())


def pix_payload(**changes: object) -> Json:
    payload: Json = {
        "immortal_tier": "common",
        "message": "Felicidades!",
        "nickname": "Tia do Pavê",
        "privacy_version": PRIVACY_VERSION,
        "lines": [{"item_id": "sofa-soneca", "amount": "320.00"}],
        "payer": {
            "full_name": "Maria da Silva",
            "cpf": VALID_CPF,
            "email": "maria@example.com",
            "phone": VALID_PHONE,
        },
        "payment": {"method": "pix"},
    }
    return payload | changes


def quadro_payload(**changes: object) -> Json:
    payload: Json = {
        "amount": "150.00",
        "frame_name": "Tio Carlos e Tia Ana",
        "privacy_version": PRIVACY_VERSION,
        "payer": {
            "full_name": "Maria da Silva",
            "cpf": VALID_CPF,
            "email": "maria@example.com",
            "phone": VALID_PHONE,
        },
        "payment": {"method": "pix"},
    }
    return payload | changes


def card_payment(number: str = VALID_CARD, installments: int = 1) -> Json:
    return {
        "method": "credit_card",
        "installments": installments,
        "card": {
            "holder_name": "MARIA DA SILVA",
            "number": number,
            "expiry_month": "05",
            "expiry_year": "2090",
            "cvv": "123",
        },
        "billing": {"postal_code": "01001000", "address_number": "123"},
    }


def two_cards_payment(
    first: str = VALID_CARD,
    second: str = SECOND_CARD,
    *,
    amounts: tuple[str, str] = ("200.00", "121.00"),
    installments: tuple[int, int] = (1, 1),
) -> Json:
    """O pedido padrão, de R$ 321,00, dividido em dois."""
    billing = card_payment()["billing"]
    shares = [
        {"amount": amount, "installments": count, "card": card_payment(number)["card"]}
        for number, amount, count in zip((first, second), amounts, installments, strict=True)
    ]
    return {"method": "two_cards", "cards": shares, "billing": billing}


def pix_automatic_payment(installments: int = 3) -> Json:
    return {"method": "pix_automatic", "installments": installments}


def order_with(payment: Json, **changes: object) -> PlaceOrder:
    """O comando que a API montaria a partir deste pagamento."""
    return PlaceOrder.model_validate_json(json.dumps(pix_payload(payment=payment, **changes)))


def quadro_order_with(**changes: object) -> PlaceQuadroOrder:
    """O mesmo para o presente do quadro."""
    return PlaceQuadroOrder.model_validate_json(json.dumps(quadro_payload(**changes)))
