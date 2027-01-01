"""Objetos de valor, entidades e comandos. Tudo imutável, estrito e sem campos extras."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Final, Literal, NewType, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.domain.documents import is_card_expired, is_valid_card_number, is_valid_cpf
from app.domain.money import ZERO, Money

OrderId = NewType("OrderId", UUID)
MuralEntryId = NewType("MuralEntryId", UUID)
OutboxId = NewType("OutboxId", UUID)
AdminSessionId = NewType("AdminSessionId", UUID)
BuyerId = NewType("BuyerId", UUID)

# Versão vigente dos Termos de Uso e da Política de Privacidade. Muda junto com a do frontend (core/legal/legal.ts).
PRIVACY_VERSION: Final = "2027-01-01"
# Assina o recado de quem não informou apelido. O nome civil do pagador nunca entra no lugar.
ANONYMOUS_NICKNAME: Final = "Anônimo"
# O Asaas aceita até 21 parcelas em Visa e Mastercard e até 12 nas outras bandeiras.
MAX_INSTALLMENTS: Final = 21
MAX_INSTALLMENTS_OTHER_BRANDS: Final = 12
MAX_PIX_AUTOMATIC_INSTALLMENTS: Final = 12
# O nome do quadro físico, contado depois da limpeza.
FRAME_NAME_MAX_LENGTH: Final = 60
# Teto do texto cru, antes da normalização; o limite real (280/40) é contado depois dela.
_RAW_TEXT_MAX: Final = 2000
_CATALOG_SIZE: Final = range(12, 33)
_CATEGORY_COUNT: Final = 9
_UPSELL_MIN: Final = Decimal("30.00")
_UPSELL_MAX: Final = Decimal("50.00")

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)]
CatalogText = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class DomainModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    DECLINED = "declined"
    EXPIRED = "expired"
    REFUNDED = "refunded"


FINAL_STATUSES: Final = frozenset({OrderStatus.PAID, OrderStatus.DECLINED, OrderStatus.EXPIRED, OrderStatus.REFUNDED})


class OrderOrigin(StrEnum):
    """Por onde o presente entrou: a lojinha ou o Quadro dos Apoiadores, a página do dia da festa."""

    SHOP = "shop"
    QUADRO = "quadro"


class PaymentMethod(StrEnum):
    PIX = "pix"
    CREDIT_CARD = "credit_card"
    BOLETO = "boleto"
    # Um pedido dividido entre dois cartões de crédito.
    TWO_CARDS = "two_cards"
    # Presente parcelado em débito mensal via Pix Automático (Jornada 3).
    PIX_AUTOMATIC = "pix_automatic"


CARD_METHODS: Final = frozenset({PaymentMethod.CREDIT_CARD, PaymentMethod.TWO_CARDS})


class PixAutoAuthStatus(StrEnum):
    """Situação da autorização recorrente do Pix Automático."""

    CREATED = "created"
    ACTIVE = "active"
    CANCELLED = "cancelled"
    REFUSED = "refused"
    EXPIRED = "expired"


class InstallmentStatus(StrEnum):
    """Situação de cada parcela do Pix Automático."""

    SCHEDULED = "scheduled"
    CREATED = "created"
    PAID = "paid"
    REFUSED = "refused"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class ImmortalTier(StrEnum):
    """Nível do recado. `none` é o pedido sem recado: não soma nada e nunca vai para o mural."""

    NONE = "none"
    COMMON = "common"
    GOLD = "gold"
    LEGENDARY = "legendary"


class ChargeState(StrEnum):
    """Situação da cobrança no gateway, separada do status que o convidado vê."""

    IN_FLIGHT = "in_flight"
    CREATED = "created"
    AMBIGUOUS = "ambiguous"
    NOT_CHARGED = "not_charged"


class PaymentEventKind(StrEnum):
    PAID = "paid"
    EXPIRED = "expired"
    DECLINED = "declined"
    REFUNDED = "refunded"
    # Contestação no cartão: o dinheiro também sai, mas quem devolveu foi a operadora.
    DISPUTED = "disputed"
    PIX_AUTO_ACTIVATED = "pix_auto_activated"
    PIX_AUTO_CANCELLED = "pix_auto_cancelled"
    PIX_AUTO_EXPIRED = "pix_auto_expired"
    PIX_AUTO_REFUSED = "pix_auto_refused"
    PIX_AUTO_INSTRUCTION_SCHEDULED = "pix_auto_instruction_scheduled"
    PIX_AUTO_INSTRUCTION_REFUSED = "pix_auto_instruction_refused"
    PIX_AUTO_INSTRUCTION_CANCELLED = "pix_auto_instruction_cancelled"
    IGNORED = "ignored"


class EmailKind(StrEnum):
    COUPLE_ALERT = "couple_alert"
    GUEST_RECEIPT = "guest_receipt"
    # Sai quando o boleto é gerado: ele pode ser pago dias depois, longe da página do pedido.
    BOLETO_ISSUED = "boleto_issued"
    # Os dois cartões foram aprovados, mas a cobrança falhou depois e tudo foi desfeito.
    PAYMENT_UNDONE = "payment_undone"
    # A autorização do Pix Automático foi recusada depois da 1ª parcela ou cancelada no meio do caminho.
    PIX_AUTO_STOPPED = "pix_auto_stopped"
    # Aviso ao casal quando a autorização cai depois da 1ª parcela ou quando uma parcela recorrente é recusada.
    PIX_AUTO_ALERT = "pix_auto_alert"
    REFUND_ALERT = "refund_alert"
    REFUND_RECEIVED = "refund_received"
    REFUND_FAILED = "refund_failed"
    REFUND_DONE = "refund_done"
    # Código de seis dígitos para entrar no painel. Enviado fora da fila de pedidos.
    ADMIN_LOGIN_CODE = "admin_login_code"


class AdminRole(StrEnum):
    """Papel no painel. Os noivos veem tudo; a cerimonialista não vê finanças nem compradores."""

    COUPLE = "couple"
    PLANNER = "planner"


class BuyerStatusFilter(StrEnum):
    PAID = "paid"
    UNPAID = "unpaid"


# Os dois que saem quando o pagamento cai.
PAYMENT_EMAILS: Final = (EmailKind.COUPLE_ALERT, EmailKind.GUEST_RECEIPT)


class RefundReason(StrEnum):
    DUPLICATE = "duplicate"
    WRONG_AMOUNT = "wrong_amount"
    SITE_FAILURE = "site_failure"
    UNRECOGNIZED = "unrecognized"
    CHANGED_MIND = "changed_mind"
    OTHER = "other"


class RefundState(StrEnum):
    """De quem é a vez. Não há "concluído": isso quem diz é o status do pedido."""

    AWAITING_COUPLE = "awaiting_couple"
    # Na fila para o site pedir o estorno ao gateway.
    QUEUED = "queued"
    # O gateway aceitou; falta o webhook confirmar.
    REQUESTED = "requested"
    CLOSED = "closed"


class RefundProgress(StrEnum):
    """Como a devolução aparece para o convidado e no painel."""

    AWAITING_COUPLE = "awaiting_couple"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"
    DONE = "done"


# --- Catálogo -----------------------------------------------------------------------------------------------------

_PAID_TIERS: Final = (ImmortalTier.COMMON, ImmortalTier.GOLD, ImmortalTier.LEGENDARY)


class Category(DomainModel):
    id: Slug
    name: CatalogText
    tagline: CatalogText


class Caption(DomainModel):
    min_percent: Annotated[int, Field(ge=1, le=100)]
    text: CatalogText


class CatalogItem(DomainModel):
    id: Slug
    category_id: Slug
    name: CatalogText
    description: CatalogText
    price: Annotated[Money, Field(gt=0)]
    sprite: Slug
    captions: Annotated[tuple[Caption, ...], Field(min_length=1)]
    overkill_caption: CatalogText
    upsell: bool

    @model_validator(mode="after")
    def _check_item(self) -> Self:
        percents = [caption.min_percent for caption in self.captions]
        if percents[0] != 1 or percents != sorted(set(percents)):
            message = f"{self.id}: as legendas devem começar em 1% e ser crescentes"
            raise ValueError(message)
        if self.upsell and not _UPSELL_MIN <= self.price <= _UPSELL_MAX:
            message = f"{self.id}: item de upsell deve custar entre R$ 30 e R$ 50"
            raise ValueError(message)
        return self


class Chip(DomainModel):
    id: Slug
    label: CatalogText
    percent: Annotated[int, Field(ge=1, le=100)]


class ImmortalOffer(DomainModel):
    id: Literal[ImmortalTier.COMMON, ImmortalTier.GOLD, ImmortalTier.LEGENDARY]
    name: CatalogText
    price: Annotated[Money, Field(gt=0)]
    description: CatalogText


class Catalog(DomainModel):
    categories: tuple[Category, ...]
    items: tuple[CatalogItem, ...]
    chips: Annotated[tuple[Chip, ...], Field(min_length=1)]
    default_percent: Annotated[int, Field(ge=1, le=100)]
    immortal_tiers: tuple[ImmortalOffer, ...]

    @model_validator(mode="after")
    def _check_catalog(self) -> Self:
        problems = [
            message
            for failed, message in (
                (len(self.categories) != _CATEGORY_COUNT, "o catálogo precisa de 9 categorias"),
                (len(self.items) not in _CATALOG_SIZE, "o catálogo precisa de 12 a 32 itens"),
                (_has_duplicates([category.id for category in self.categories]), "categoria repetida"),
                (_has_duplicates([item.id for item in self.items]), "item repetido"),
                (_has_duplicates([chip.id for chip in self.chips]), "chip repetido"),
                (
                    {item.category_id for item in self.items} != {category.id for category in self.categories},
                    "toda categoria precisa de itens e todo item, de uma categoria existente",
                ),
                (
                    tuple(offer.id for offer in self.immortal_tiers) != _PAID_TIERS,
                    "os recados são exatamente três, nesta ordem: common, gold e legendary",
                ),
                (
                    not _is_increasing([offer.price for offer in self.immortal_tiers]),
                    "o preço do recado precisa subir a cada nível",
                ),
            )
            if failed
        ]
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def item(self, item_id: str) -> CatalogItem | None:
        return next((item for item in self.items if item.id == item_id), None)

    def immortal_price(self, tier: ImmortalTier) -> Decimal:
        return next((offer.price for offer in self.immortal_tiers if offer.id == tier), Decimal("0.00"))


def _has_duplicates(values: list[str]) -> bool:
    return len(set(values)) != len(values)


def _is_increasing(values: list[Decimal]) -> bool:
    return all(low < high for low, high in pairwise(values))


# --- Pedido recebido do convidado ---------------------------------------------------------------------------------


def _check_plain_line(value: str) -> str:
    text = value.strip()
    if not text or not text.isprintable():
        code = "plain_text"
        raise PydanticCustomError(code, "Preencha este campo sem caracteres especiais invisíveis.")
    return text


def _check_cpf(value: SecretStr) -> SecretStr:
    if not is_valid_cpf(value.get_secret_value()):
        code = "cpf"
        raise PydanticCustomError(code, "CPF inválido. Confira os 11 números.")
    return value


def _check_card_number(value: SecretStr) -> SecretStr:
    if not is_valid_card_number(value.get_secret_value()):
        code = "card_number"
        raise PydanticCustomError(code, "Número de cartão inválido.")
    return value


def _check_cvv(value: SecretStr) -> SecretStr:
    digits = value.get_secret_value()
    if not (digits.isascii() and digits.isdigit() and len(digits) in {3, 4}):
        code = "cvv"
        raise PydanticCustomError(code, "Código de segurança inválido.")
    return value


PlainLine = Annotated[str, StringConstraints(min_length=1, max_length=100), AfterValidator(_check_plain_line)]
Email = Annotated[
    str,
    StringConstraints(
        max_length=254,
        pattern=r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
        r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$",
    ),
]
RawText = Annotated[str, StringConstraints(min_length=1, max_length=_RAW_TEXT_MAX)]
Phone = Annotated[str, StringConstraints(pattern=r"^[0-9]{10,11}$")]
OtpCode = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class LineInput(DomainModel):
    item_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    amount: Annotated[Money, Field(ge=Decimal("0.01"))]


class Payer(DomainModel):
    full_name: PlainLine
    cpf: Annotated[SecretStr, Field(max_length=11), AfterValidator(_check_cpf)]
    email: Email
    phone: Phone


class PixPayment(DomainModel):
    method: Literal["pix"]


class Card(DomainModel):
    holder_name: PlainLine
    number: Annotated[SecretStr, Field(max_length=19), AfterValidator(_check_card_number)]
    expiry_month: Annotated[str, StringConstraints(pattern=r"^(?:0[1-9]|1[0-2])$")]
    expiry_year: Annotated[str, StringConstraints(pattern=r"^20[0-9]{2}$")]
    cvv: Annotated[SecretStr, Field(max_length=4), AfterValidator(_check_cvv)]

    @field_validator("expiry_year")
    @classmethod
    def _check_year(cls, value: str) -> str:
        if int(value) < datetime.now(UTC).year:
            raise _expired_card()
        return value

    @model_validator(mode="after")
    def _check_expiry(self) -> Self:
        if is_card_expired(month=int(self.expiry_month), year=int(self.expiry_year), now=datetime.now(UTC)):
            raise _expired_card()
        return self


def _expired_card() -> PydanticCustomError:
    return PydanticCustomError("card_expired", "Este cartão está vencido.")


class Billing(DomainModel):
    postal_code: Annotated[str, StringConstraints(pattern=r"^[0-9]{8}$")]
    address_number: Annotated[PlainLine, StringConstraints(max_length=10)]


class CardPayment(DomainModel):
    method: Literal["credit_card"]
    installments: Annotated[int, Field(ge=1, le=MAX_INSTALLMENTS)] = 1
    card: Card
    billing: Billing


class BoletoPayment(DomainModel):
    method: Literal["boleto"]


class CardShare(DomainModel):
    """A parte do pedido que vai em um dos dois cartões."""

    amount: Annotated[Money, Field(ge=Decimal("0.01"))]
    installments: Annotated[int, Field(ge=1, le=MAX_INSTALLMENTS)] = 1
    card: Card


class TwoCardsPayment(DomainModel):
    method: Literal["two_cards"]
    cards: tuple[CardShare, CardShare]
    billing: Billing

    @field_validator("cards")
    @classmethod
    def _check_distinct(cls, value: tuple[CardShare, CardShare]) -> tuple[CardShare, CardShare]:
        first, second = (share.card.number.get_secret_value() for share in value)
        if first == second:
            code = "same_card"
            raise PydanticCustomError(code, "Use dois cartões diferentes.")
        return value


class PixAutomaticPayment(DomainModel):
    method: Literal["pix_automatic"]
    installments: Annotated[int, Field(ge=2, le=MAX_PIX_AUTOMATIC_INSTALLMENTS)]


type Payment = PixPayment | CardPayment | BoletoPayment | TwoCardsPayment | PixAutomaticPayment


class PlaceOrder(DomainModel):
    immortal_tier: ImmortalTier = ImmortalTier.NONE
    message: RawText | None = None
    # Em branco vale como ausente, por isso não tem tamanho mínimo.
    nickname: Annotated[str, StringConstraints(max_length=_RAW_TEXT_MAX)] | None = None
    privacy_version: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    # O total que a tela mostrou. Se o preço de um recado mudou depois, o pedido é recusado, e não cobrado diferente.
    expected_total: Money | None = None
    lines: Annotated[tuple[LineInput, ...], Field(min_length=1, max_length=100)]
    payer: Payer
    payment: Annotated[
        PixPayment | CardPayment | BoletoPayment | TwoCardsPayment | PixAutomaticPayment, Field(discriminator="method")
    ]

    @field_validator("lines")
    @classmethod
    def _check_unique_items(cls, value: tuple[LineInput, ...]) -> tuple[LineInput, ...]:
        if _has_duplicates([line.item_id for line in value]):
            code = "duplicate_item"
            raise PydanticCustomError(code, "Cada presente só pode aparecer uma vez no pedido.")
        return value

    @property
    def method(self) -> PaymentMethod:
        return PaymentMethod(self.payment.method)

    @property
    def installments(self) -> int:
        return self.payment.installments if isinstance(self.payment, CardPayment | PixAutomaticPayment) else 1


class PlaceQuadroOrder(DomainModel):
    """Presente de valor livre: não tem itens, recado nem apelido, e por isso nunca vai para o mural."""

    amount: Money
    # Em branco vale como ausente. O limite de 60 é contado depois da limpeza (domain/frame_name.py).
    frame_name: Annotated[str, StringConstraints(max_length=_RAW_TEXT_MAX)] | None = None
    privacy_version: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    payer: Payer
    payment: Annotated[PixPayment | CardPayment, Field(discriminator="method")]

    @property
    def method(self) -> PaymentMethod:
        return PaymentMethod(self.payment.method)

    @property
    def installments(self) -> int:
        return self.payment.installments if isinstance(self.payment, CardPayment) else 1

    @property
    def expected_total(self) -> Decimal:
        """Quem escolhe o valor é o convidado, então o que a tela mostrou é sempre o que ele enviou."""
        return self.amount


type OrderCommand = PlaceOrder | PlaceQuadroOrder


class AskRefund(DomainModel):
    order_id: UUID
    # O do pagamento: junto com o código do pedido, é o que identifica quem pede.
    email: Email
    reason: RefundReason
    comment: RawText | None = None


# --- Entidades ----------------------------------------------------------------------------------------------------


class OrderLine(DomainModel):
    item_id: str
    name: str
    amount: Money
    price: Money

    @property
    def overkill(self) -> bool:
        return self.amount > self.price


class PixCode(DomainModel):
    qr_code_base64: str
    copy_paste: str
    expires_at: datetime


class Boleto(DomainModel):
    digitable_line: Annotated[str, StringConstraints(pattern=r"^[0-9]{47,48}$")]
    barcode: Annotated[str, StringConstraints(pattern=r"^[0-9]{44}$")]
    due_date: date


class OrderCard(DomainModel):
    """Um dos dois cartões do pedido. Os identificadores só existem depois da reserva."""

    position: Annotated[int, Field(ge=1, le=2)]
    amount: Money
    installments: int
    payment_id: str | None = None
    installment_id: str | None = None

    @property
    def charge_id(self) -> str | None:
        return self.installment_id or self.payment_id


class OrderInstallment(DomainModel):
    """Uma parcela do Pix Automático."""

    number: Annotated[int, Field(ge=1, le=MAX_PIX_AUTOMATIC_INSTALLMENTS)]
    amount: Money
    due_date: date
    status: InstallmentStatus
    payment_id: str | None = None
    instruction_id: str | None = None
    paid_at: datetime | None = None
    returned_at: datetime | None = None
    # Tentativas sem resultado: criar a cobrança, antes do vencimento, ou saber o desfecho dela, depois.
    attempts: int = 0
    # O casal já soube que o prazo chegou sem que o site conseguisse criar a cobrança.
    stuck_alert_at: datetime | None = None


class PixAutomaticPlan(DomainModel):
    """Autorização recorrente e cronograma de parcelas do Pix Automático."""

    authorization_id: str | None = None
    status: PixAutoAuthStatus = PixAutoAuthStatus.CREATED
    conciliation_id: str | None = None
    customer_id: str | None = None
    cancellation_reason: str | None = None
    start_date: date
    finish_date: date
    first_amount: Money
    installment_amount: Money
    installments: tuple[OrderInstallment, ...] = ()

    @property
    def paid_count(self) -> int:
        return sum(inst.status is InstallmentStatus.PAID for inst in self.installments)

    @property
    def paid_amount(self) -> Decimal:
        return sum((inst.amount for inst in self.installments if inst.status is InstallmentStatus.PAID), ZERO)

    @property
    def returned_amount(self) -> Decimal:
        return sum((inst.amount for inst in self.installments if inst.status is InstallmentStatus.REFUNDED), ZERO)

    @property
    def stuck(self) -> tuple[OrderInstallment, ...]:
        """As parcelas que o site ainda não conseguiu criar no gateway, com o prazo já no fim."""
        return tuple(
            inst
            for inst in self.installments
            if inst.status is InstallmentStatus.SCHEDULED and inst.stuck_alert_at is not None
        )

    @property
    def missed(self) -> tuple[OrderInstallment, ...]:
        """As parcelas que não foram e não serão pagas."""
        lost = {InstallmentStatus.REFUSED, InstallmentStatus.CANCELLED}
        return tuple(inst for inst in self.installments if inst.status in lost)

    @property
    def next_due_date(self) -> date | None:
        if self.status is not PixAutoAuthStatus.ACTIVE:
            return None
        upcoming = (
            inst.due_date
            for inst in self.installments
            if inst.status in {InstallmentStatus.SCHEDULED, InstallmentStatus.CREATED}
        )
        return min(upcoming, default=None)


class PixAutomaticCharge(DomainModel):
    """Dados da autorização devolvidos pelo gateway ao criar o Pix Automático."""

    authorization_id: str
    conciliation_id: str | None = None
    customer_id: str | None = None
    start_date: date
    finish_date: date
    status: PixAutoAuthStatus = PixAutoAuthStatus.CREATED


_REFUND_PROGRESS: Final = {
    RefundState.AWAITING_COUPLE: RefundProgress.AWAITING_COUPLE,
    RefundState.QUEUED: RefundProgress.IN_PROGRESS,
    RefundState.REQUESTED: RefundProgress.IN_PROGRESS,
    RefundState.CLOSED: RefundProgress.CLOSED,
}


class RefundRequest(DomainModel):
    state: RefundState
    # O motivo e o comentário somem na anonimização.
    reason: RefundReason | None
    comment: str | None
    requested_at: datetime
    closed_at: datetime | None = None


class DueRefund(DomainModel):
    order_id: OrderId
    state: RefundState
    attempts: int
    requested_at: datetime


class Order(DomainModel):
    id: OrderId
    status: OrderStatus
    charge_state: ChargeState
    origin: OrderOrigin
    # Só nos pedidos do quadro, e só quando o convidado preencheu. O nome civil do pagador nunca entra no lugar.
    frame_name: str | None
    nickname: str | None
    message: str | None
    immortal_tier: ImmortalTier
    lines: tuple[OrderLine, ...]
    gifts_total: Money
    immortal_total: Money
    method: PaymentMethod
    installments: int
    # Só ficam nulos depois da anonimização.
    payer_name: str | None
    payer_email: str | None
    gateway_payment_id: str | None = None
    gateway_installment_id: str | None = None
    pix: PixCode | None = None
    boleto: Boleto | None = None
    # Só no pagamento com dois cartões, e então são sempre os dois.
    cards: tuple[OrderCard, ...] = ()
    pix_automatic: PixAutomaticPlan | None = None
    # Um dos dois cartões falhou na cobrança. Daqui em diante só se devolve, nunca se cobra.
    undoing_at: datetime | None = None
    created_at: datetime
    paid_at: datetime | None = None
    # Nulos nos pedidos anteriores ao aceite dos Termos e da Política.
    privacy_version: str | None = None
    privacy_accepted_at: datetime | None = None
    anonymized_at: datetime | None = None
    refund: RefundRequest | None = None

    @property
    def refund_progress(self) -> RefundProgress | None:
        if self.refund is None:
            return None
        if self.status is OrderStatus.REFUNDED:
            return RefundProgress.DONE
        return _REFUND_PROGRESS[self.refund.state]

    @property
    def total(self) -> Decimal:
        return self.gifts_total + self.immortal_total

    @property
    def paid_amount(self) -> Decimal:
        """O que já saiu da conta de quem pagou. Só no Pix Automático difere do total."""
        return self.total if self.pix_automatic is None else self.pix_automatic.paid_amount

    @property
    def is_known_uncharged(self) -> bool:
        """Com certeza nada foi cobrado. Um webhook que pagou ou estornou o pedido desmente a recusa do gateway."""
        contradicted = self.status in {OrderStatus.PAID, OrderStatus.REFUNDED}
        return self.charge_state is ChargeState.NOT_CHARGED and not contradicted

    @property
    def charge_ids(self) -> tuple[str, ...]:
        """Os códigos para achar o pedido no painel do gateway."""
        if self.cards:
            return tuple(card.charge_id for card in self.cards if card.charge_id is not None)
        if self.pix_automatic is not None:
            raw = (
                self.pix_automatic.authorization_id or self.gateway_payment_id,
                *(inst.payment_id for inst in self.pix_automatic.installments),
            )
            return tuple(dict.fromkeys(code for code in raw if code is not None))
        code = self.gateway_installment_id or self.gateway_payment_id
        return () if code is None else (code,)

    @property
    def lacks_payment_code(self) -> bool:
        """Falta o QR Code do Pix ou a linha do boleto de uma cobrança que existe ou pode existir."""
        has_no_code = (self.method in {PaymentMethod.PIX, PaymentMethod.PIX_AUTOMATIC} and self.pix is None) or (
            self.method is PaymentMethod.BOLETO and self.boleto is None
        )
        return has_no_code and self.status is OrderStatus.PENDING and self.charge_state is not ChargeState.NOT_CHARGED


class NewOrder(DomainModel):
    order: Order
    idempotency_key: UUID
    fingerprint: str
    token_hash: str
    payer_phone: Phone


class Reservation(DomainModel):
    """Resultado de reservar a chave de idempotência: pedido novo ou o que já existia com ela."""

    order: Order
    fingerprint: str
    created: bool


class UnconfirmedOrder(DomainModel):
    """Pedido pendente que o gateway nunca confirmou ter registrado."""

    id: OrderId
    idempotency_key: UUID


class Charge(DomainModel):
    payment_id: str
    installment_id: str | None = None
    pix: PixCode | None = None
    boleto: Boleto | None = None
    # As duas reservas do pagamento com dois cartões. Nenhuma foi cobrada ainda.
    cards: tuple[OrderCard, ...] = ()
    pix_automatic: PixAutomaticCharge | None = None


class PaymentCapabilities(DomainModel):
    methods: tuple[PaymentMethod, ...]
    min_charge: Money
    min_installment: Money
    max_installments: Annotated[int, Field(ge=1, le=MAX_INSTALLMENTS)]
    max_installments_other_brands: Annotated[int, Field(ge=1, le=MAX_INSTALLMENTS_OTHER_BRANDS)]
    pix_automatic_max_installments: Annotated[int, Field(ge=2, le=MAX_PIX_AUTOMATIC_INSTALLMENTS)] = (
        MAX_PIX_AUTOMATIC_INSTALLMENTS
    )
    sandbox: bool


class PaymentEvent(DomainModel):
    event_id: str
    type: str
    kind: PaymentEventKind
    payment_id: str | None = None
    installment_id: str | None = None
    order_id: OrderId | None = None
    # Qual dos dois cartões, quando o aviso é de uma das cobranças de um pedido dividido.
    card_position: int | None = None
    value: Decimal | None = None
    installment_number: int | None = None
    # O vencimento da parcela: às vezes é só por ele que se sabe de qual se trata.
    due_date: date | None = None
    authorization_id: str | None = None
    conciliation_id: str | None = None
    customer_id: str | None = None
    instruction_id: str | None = None
    cancellation_reason: str | None = None


class MuralEntry(DomainModel):
    id: MuralEntryId
    nickname: str
    message: str
    item_names: tuple[str, ...]
    tier: ImmortalTier
    published_at: datetime


class AdminMuralEntry(MuralEntry):
    hidden: bool
    order_id: OrderId


class ItemTotal(DomainModel):
    item_id: str
    name: str
    total: Money
    contributions: int


class SalesSummary(DomainModel):
    paid_total: Money
    received_total: Money
    gifts_total: Money
    immortal_total: Money
    paid_orders: int
    pending_orders: int
    refunded_orders: int
    # Só os que esperam uma decisão do casal.
    open_refunds: int
    items: tuple[ItemTotal, ...]


class OutboxEmail(DomainModel):
    id: OutboxId
    order_id: OrderId
    kind: EmailKind
    attempts: int
    created_at: datetime


class EmailMessage(DomainModel):
    id: OutboxId
    kind: EmailKind
    to: tuple[str, ...]
    subject: str
    html: str
    text: str


# --- Login do painel e base de compradores ------------------------------------------------------------------------


class AdminIdentity(DomainModel):
    email: str
    role: AdminRole


class RequestLoginCode(DomainModel):
    email: Email


class VerifyLoginCode(DomainModel):
    email: Email
    code: OtpCode


class NewLoginCode(DomainModel):
    id: UUID
    email: str
    code_hash: str
    created_at: datetime
    expires_at: datetime


class NewAdminSession(DomainModel):
    id: AdminSessionId
    token_hash: str
    email: str
    role: AdminRole
    created_at: datetime
    expires_at: datetime


class Buyer(DomainModel):
    id: BuyerId
    email: str
    full_name: str
    phone: Phone
    has_paid_order: bool
    orders_count: int
    last_order_status: OrderStatus
    last_order_at: datetime
    linked_family_id: UUID | None = None
    created_at: datetime


class UpdateBuyer(DomainModel):
    full_name: PlainLine
    phone: Phone


class BuyerCursor(DomainModel):
    last_order_at: datetime
    id: BuyerId
