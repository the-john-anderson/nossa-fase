"""Gateway de mentira para desenvolvimento e testes. Proibido em produção pela configuração."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from app.domain.errors import PaymentAmbiguousError, PaymentDeclinedError, PaymentUnavailableError
from app.domain.models import (
    Boleto,
    CardPayment,
    Charge,
    Order,
    OrderId,
    OrderInstallment,
    PaymentCapabilities,
    PaymentEventKind,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticCharge,
    PixCode,
    TwoCardsPayment,
)
from app.infra.payments.dates import boleto_due_date, end_of_day_utc, pix_due_date
from app.infra.payments.messages import two_cards_declined
from app.infra.payments.qr_placeholder import placeholder_qr_base64

if TYPE_CHECKING:
    from app.domain.models import OrderCommand

DECLINED_SUFFIX: Final = "0002"
AMBIGUOUS_SUFFIX: Final = "0044"
# Aprovado na reserva e recusado na hora de cobrar: só faz diferença no pagamento com dois cartões.
CAPTURE_REFUSED_SUFFIX: Final = "0028"
# Só zeros: nenhum banco aceita.
_BOLETO_LINE: Final = "0" * 47
_BOLETO_BARCODE: Final = "0" * 44


class MockPaymentGateway:
    def __init__(self, capabilities: PaymentCapabilities) -> None:
        self._capabilities: PaymentCapabilities = capabilities
        self.charges: dict[OrderId, Charge] = {}
        self.refunds: list[OrderId] = []
        self.captured: list[OrderId] = []
        self.undone: list[OrderId] = []
        self.released: list[OrderId] = []
        self.created_installments: list[tuple[OrderId, int]] = []
        self.cancelled_authorizations: list[str] = []
        self.installment_outcomes: dict[str, PaymentEventKind] = {}
        self._capture_refused: set[OrderId] = set()

    @property
    def capabilities(self) -> PaymentCapabilities:
        return self._capabilities

    async def create_charge(self, order: Order, command: OrderCommand, *, client_ip: str) -> Charge:
        del client_ip
        numbers = _card_numbers(command)
        declined = [number.endswith(DECLINED_SUFFIX) for number in numbers]
        if any(declined):
            raise PaymentDeclinedError(
                two_cards_declined(first=declined[0], second=declined[1]) if order.cards else None
            )
        is_unanswered = any(number.endswith(AMBIGUOUS_SUFFIX) for number in numbers)
        if is_unanswered and order.cards:
            # Reserva sem resposta não é cobrança: o pedido não vai adiante e nada fica em dúvida.
            raise PaymentUnavailableError
        if any(number.endswith(CAPTURE_REFUSED_SUFFIX) for number in numbers):
            self._capture_refused.add(order.id)
        charge = _charge(order)
        self.charges[order.id] = charge
        if is_unanswered:
            raise PaymentAmbiguousError
        return charge

    async def find_charge(self, order: Order) -> Charge | None:
        return self.charges.get(order.id)

    async def capture_cards(self, order: Order) -> bool:
        if order.id in self._capture_refused:
            return False
        self.captured.append(order.id)
        return True

    async def undo_cards(self, order: Order) -> None:
        self.undone.append(order.id)

    async def release_cards(self, order: Order) -> None:
        self.released.append(order.id)

    async def refund(self, order: Order) -> None:
        self.refunds.append(order.id)

    async def create_pix_automatic_installment(self, order: Order, installment: OrderInstallment) -> str:
        self.created_installments.append((order.id, installment.number))
        return f"pay_mock_{order.id.hex}_p{installment.number}"

    async def cancel_pix_automatic(self, authorization_id: str) -> None:
        self.cancelled_authorizations.append(authorization_id)

    async def find_installment_outcome(self, payment_id: str) -> PaymentEventKind | None:
        return self.installment_outcomes.get(payment_id)


def _card_numbers(command: OrderCommand) -> list[str]:
    match command.payment:
        case CardPayment(card=card):
            cards = [card]
        case TwoCardsPayment(cards=shares):
            cards = [share.card for share in shares]
        case _:
            cards = []
    return [card.number.get_secret_value() for card in cards]


def _charge(order: Order) -> Charge:
    if order.method is PaymentMethod.PIX_AUTOMATIC and order.pix_automatic is not None:
        auth_id = f"auth_mock_{order.id.hex}"
        return Charge(
            payment_id=auth_id,
            pix=_pix_code(order),
            pix_automatic=PixAutomaticCharge(
                authorization_id=auth_id,
                conciliation_id=f"conc_mock_{order.id.hex}",
                customer_id=f"cus_mock_{order.id.hex}",
                start_date=order.pix_automatic.start_date,
                finish_date=order.pix_automatic.finish_date,
                status=PixAutoAuthStatus.CREATED,
            ),
        )
    cards = tuple(
        card.model_copy(
            update={
                "payment_id": f"pay_mock_{order.id.hex}_{card.position}",
                "installment_id": f"ins_mock_{order.id.hex}_{card.position}" if card.installments > 1 else None,
            }
        )
        for card in order.cards
    )
    return Charge(
        payment_id=f"pay_mock_{order.id.hex}",
        installment_id=f"ins_mock_{order.id.hex}"
        if order.method is PaymentMethod.CREDIT_CARD and order.installments > 1
        else None,
        pix=_pix_code(order) if order.method is PaymentMethod.PIX else None,
        boleto=_boleto() if order.method is PaymentMethod.BOLETO else None,
        cards=cards,
    )


def _pix_code(order: Order) -> PixCode:
    payload = f"NOSSAFASE-SIMULADO-NAO-PAGAR-{order.id.hex}"
    return PixCode(
        qr_code_base64=placeholder_qr_base64(payload),
        copy_paste=payload,
        expires_at=end_of_day_utc(pix_due_date(datetime.now(UTC))),
    )


def _boleto() -> Boleto:
    return Boleto(digitable_line=_BOLETO_LINE, barcode=_BOLETO_BARCODE, due_date=boleto_due_date(datetime.now(UTC)))
