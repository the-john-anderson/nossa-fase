"""Regras de valor: totais, piso do gateway, teto por pedido, parcelas e percentual."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from pydantic import ConfigDict, validate_call

from app.domain.documents import is_visa_or_mastercard
from app.domain.errors import (
    AboveLimitError,
    BelowFloorError,
    FieldError,
    InstallmentsInvalidError,
    InvalidInputError,
    UnknownItemError,
)
from app.domain.models import (
    Card,
    CardPayment,
    Catalog,
    LineInput,
    OrderLine,
    Payment,
    PaymentCapabilities,
    PixAutomaticPayment,
    TwoCardsPayment,
)
from app.domain.money import CENT, ZERO, format_money, from_cents, to_cents

# Nas contas que decidem valores, um float ou um inteiro em centavos falha na hora em vez de virar outro preço.
_STRICT: Final = ConfigDict(strict=True, hide_input_in_errors=True)
# O piso que a página do quadro anuncia. Vale mesmo se um dia o gateway aceitar menos.
QUADRO_MIN_AMOUNT: Final = Decimal("5.00")


def price_lines(catalog: Catalog, lines: tuple[LineInput, ...]) -> tuple[OrderLine, ...]:
    priced: list[OrderLine] = []
    for index, line in enumerate(lines):
        item = catalog.item(line.item_id)
        if item is None:
            raise UnknownItemError(errors=(FieldError(f"lines.{index}.item_id", "Item desconhecido."),))
        priced.append(OrderLine(item_id=item.id, name=item.name, amount=line.amount, price=item.price))
    return tuple(priced)


def sum_lines(lines: tuple[OrderLine, ...]) -> Decimal:
    return sum((line.amount for line in lines), ZERO)


@validate_call(config=_STRICT)
def percent_of(amount: Decimal, price: Decimal) -> Decimal:
    return (amount * 100 / price).quantize(CENT, rounding=ROUND_HALF_UP)


@validate_call(config=_STRICT)
def check_total(total: Decimal, *, capabilities: PaymentCapabilities, max_total: Decimal) -> None:
    if total < capabilities.min_charge:
        message = f"O valor mínimo para pagar é R$ {_brl(capabilities.min_charge)}."
        raise BelowFloorError(message)
    if total > max_total:
        message = f"O valor máximo por pedido é R$ {_brl(max_total)}."
        raise AboveLimitError(message)


@validate_call(config=_STRICT)
def check_quadro_amount(amount: Decimal, *, capabilities: PaymentCapabilities, max_total: Decimal) -> None:
    """Valor livre: tem piso próprio, e o resto é igual ao de qualquer pedido."""
    floor = max(QUADRO_MIN_AMOUNT, capabilities.min_charge)
    check_total(amount, capabilities=capabilities.model_copy(update={"min_charge": floor}), max_total=max_total)


@validate_call(config=_STRICT)
def pix_automatic_amounts(total: Decimal, count: int) -> tuple[Decimal, Decimal]:
    """Divide `total` em `count` parcelas inteiras em centavos; a sobra vai na primeira."""
    total_cents = to_cents(total)
    base_cents = total_cents // count
    first_cents = total_cents - base_cents * (count - 1)
    return from_cents(first_cents), from_cents(base_cents)


def check_payment(total: Decimal, payment: Payment, *, capabilities: PaymentCapabilities) -> None:
    """Confere o parcelamento e, com dois cartões, a divisão do valor."""
    if isinstance(payment, CardPayment):
        _check_installments(total, payment.installments, payment.card, field="payment", capabilities=capabilities)
    elif isinstance(payment, TwoCardsPayment):
        _check_split(total, payment, capabilities=capabilities)
    elif isinstance(payment, PixAutomaticPayment):
        _check_pix_automatic(total, payment.installments, capabilities=capabilities)


def _check_pix_automatic(total: Decimal, count: int, *, capabilities: PaymentCapabilities) -> None:
    if count > capabilities.pix_automatic_max_installments:
        message = f"O parcelamento vai até {capabilities.pix_automatic_max_installments}x."
        raise _installments_error(message, "payment")
    _, base_amount = pix_automatic_amounts(total, count)
    if base_amount < capabilities.min_installment:
        message = f"Cada parcela precisa ter pelo menos R$ {_brl(capabilities.min_installment)}."
        raise _installments_error(message, "payment")


def _check_split(total: Decimal, payment: TwoCardsPayment, *, capabilities: PaymentCapabilities) -> None:
    for index, share in enumerate(payment.cards):
        field = f"payment.cards.{index}"
        if share.amount < capabilities.min_charge:
            message = f"Cada cartão precisa pagar pelo menos R$ {_brl(capabilities.min_charge)}."
            raise InvalidInputError(errors=(FieldError(f"{field}.amount", message),))
        _check_installments(share.amount, share.installments, share.card, field=field, capabilities=capabilities)
    if sum((share.amount for share in payment.cards), ZERO) != total:
        message = f"Os dois valores precisam somar R$ {_brl(total)}."
        raise InvalidInputError(errors=(FieldError("payment.cards.1.amount", message),))


def _check_installments(
    total: Decimal, count: int, card: Card, *, field: str, capabilities: PaymentCapabilities
) -> None:
    if count == 1:
        return
    if count > capabilities.max_installments:
        message = f"O parcelamento vai até {capabilities.max_installments}x."
        raise _installments_error(message, field)
    if total / count < capabilities.min_installment:
        message = f"Cada parcela precisa ter pelo menos R$ {_brl(capabilities.min_installment)}."
        raise _installments_error(message, field)
    any_brand = capabilities.max_installments_other_brands
    if count > any_brand and not is_visa_or_mastercard(card.number.get_secret_value()):
        message = f"Este cartão permite parcelar em até {any_brand}x. Escolha um número menor de parcelas."
        raise _installments_error(message, field)


def matches_expected_value(value: Decimal, *, total: Decimal, installments: int) -> bool:
    """Confere o valor de um evento.

    No parcelado o Asaas joga a sobra do arredondamento em uma parcela, então a diferença é de até 1 centavo por
    parcela. Sem `validate_call`: o valor vem de fora, e um NaN precisa dar `False`, não uma exceção.
    """
    # O teto também evita estouro na conta com um expoente absurdo vindo de fora.
    if not value.is_finite() or not 0 < value <= total:
        return False
    if installments == 1:
        return value == total
    return abs(value - total / installments) <= CENT * installments


def _installments_error(message: str, field: str) -> InstallmentsInvalidError:
    return InstallmentsInvalidError(message, errors=(FieldError(f"{field}.installments", message),))


def _brl(value: Decimal) -> str:
    return format_money(value).replace(".", ",")
