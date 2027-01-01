"""Máquina de estados contra o PostgreSQL de verdade: qualquer ordem e repetição de eventos mantém as invariantes."""

import asyncio
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, ClassVar, Final, override
from uuid import uuid4

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    initialize,
    invariant,
    rule,
    run_state_machine_as_test,
)

from app.application.mural import MuralService
from app.domain.errors import OrderPendingError
from app.domain.models import (
    ANONYMOUS_NICKNAME,
    PAYMENT_EMAILS,
    EmailKind,
    ImmortalTier,
    OrderStatus,
    PaymentEvent,
    PaymentEventKind,
    PaymentMethod,
)
from app.domain.money import CENT
from app.infra.catalog import load_catalog
from app.infra.config import Settings
from app.infra.db.admin import PostgresAdminRepository
from app.infra.db.database import Database
from app.infra.db.mural import PostgresMuralRepository
from app.infra.payments.mock import MockPaymentGateway
from tests.adversarial.support import place
from tests.conftest import World, build_world, default_capabilities
from tests.factories import (
    CardPaymentFactory,
    PaymentEventFactory,
    PlaceOrderFactory,
    order_with,
    two_cards_payment,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from app.domain.models import Catalog, Order, OrderId, Payment
    from tests.postgres import PostgresServer

_LISTING_LIMIT = 100
_GIFTS: Final = Decimal("320.00")
_PAYMENTS: Final = (
    (PaymentMethod.PIX, 1),
    (PaymentMethod.BOLETO, 1),
    (PaymentMethod.TWO_CARDS, 1),
    (PaymentMethod.CREDIT_CARD, 1),
    (PaymentMethod.CREDIT_CARD, 3),
    (PaymentMethod.CREDIT_CARD, 7),
)


def _payment(method: PaymentMethod, installments: int, total: Decimal) -> Payment:
    match method:
        case PaymentMethod.PIX | PaymentMethod.BOLETO:
            return order_with({"method": method.value}).payment
        case PaymentMethod.TWO_CARDS:
            return order_with(two_cards_payment(amounts=("100.00", f"{total - 100:.2f}"))).payment
        case PaymentMethod.CREDIT_CARD:
            return CardPaymentFactory.build(installments=installments)
        case PaymentMethod.PIX_AUTOMATIC:
            return order_with({"method": "pix_automatic", "installments": installments}).payment


@dataclass
class Expected:
    """Modelo independente do pedido, escrito a partir da tabela de eventos do contrato."""

    order: Order
    status: OrderStatus = OrderStatus.PENDING
    times_paid: int = 0
    wakes: int = 0
    hidden: bool = False
    anonymized_at: datetime | None = None
    # Quais dos dois cartões já devolveram o dinheiro.
    returned: frozenset[int] = frozenset()
    boleto_email: bool = False
    emails: frozenset[EmailKind] = field(init=False)

    def __post_init__(self) -> None:
        self.emails = frozenset({EmailKind.BOLETO_ISSUED}) if self.boleto_email else frozenset()

    def apply_to_card(self, kind: PaymentEventKind, position: int, *, matches_card: bool = True) -> bool:
        """O aviso de um só cartão conta apenas quando devolve dinheiro, e só os dois juntos mudam o pedido."""
        if (
            not matches_card
            or self.status is not OrderStatus.PAID
            or kind not in {PaymentEventKind.REFUNDED, PaymentEventKind.DISPUTED}
        ):
            return False
        self.returned |= {position}
        return len(self.returned) == len(self.order.cards) and self.apply(kind, right_value=True)

    def apply(self, kind: PaymentEventKind, *, right_value: bool) -> bool:
        before = self.status
        if kind in {PaymentEventKind.REFUNDED, PaymentEventKind.DISPUTED}:
            self.status = OrderStatus.REFUNDED
            # Na contestação quem devolve é a operadora, e o site não diz que devolveu.
            if kind is PaymentEventKind.REFUNDED and before is OrderStatus.PAID and self.anonymized_at is None:
                self.emails |= {EmailKind.REFUND_DONE}
                self.wakes += 1
        elif kind is PaymentEventKind.PAID and right_value and before not in {OrderStatus.PAID, OrderStatus.REFUNDED}:
            self.status = OrderStatus.PAID
            self.times_paid += 1
            self.wakes += 1
            # Sem os dados do convidado, só o casal é avisado.
            self.emails |= {EmailKind.COUPLE_ALERT} if self.anonymized_at else set(PAYMENT_EMAILS)
        elif kind is PaymentEventKind.EXPIRED and before is OrderStatus.PENDING:
            self.status = OrderStatus.EXPIRED
        elif kind is PaymentEventKind.DECLINED and before is OrderStatus.PENDING:
            self.status = OrderStatus.DECLINED
        return self.status is not before

    @property
    def in_mural(self) -> bool:
        has_message = self.order.message is not None and self.anonymized_at is None
        return self.status is OrderStatus.PAID and has_message and not self.hidden


@dataclass
class Book:
    orders: dict[OrderId, Expected] = field(default_factory=dict)
    delivered: set[str] = field(default_factory=set)
    changes: int = 0


class OrderMachine(RuleBasedStateMachine):
    """Cada exemplo tem um banco só dele, apagado no fim mesmo que o exemplo falhe."""

    server: ClassVar[PostgresServer]
    placed: Bundle[OrderId] = Bundle("placed")
    events: Bundle[PaymentEvent] = Bundle("events")

    def __init__(self) -> None:
        super().__init__()
        self.catalog: Catalog = load_catalog(Settings().catalog_path)
        self.book: Book = Book()
        with ExitStack() as opened:
            self.runner: asyncio.Runner = opened.enter_context(asyncio.Runner())
            self.database: Database = Database(opened.enter_context(self.server.new_database()))
            self.world: World = build_world(self.database, self.catalog, MockPaymentGateway(default_capabilities()))
            self.mural: PostgresMuralRepository = PostgresMuralRepository(self.database)
            self.opened: ExitStack = opened.pop_all()

    def run[T](self, work: Coroutine[object, object, T]) -> T:
        return self.runner.run(work)

    @initialize()
    def open_database(self) -> None:
        self.run(self.database.open())

    @rule(
        target=placed,
        tier=st.sampled_from(ImmortalTier),
        nickname=st.sampled_from(["Tia do Pavê", None]),
        payment=st.sampled_from(_PAYMENTS),
    )
    def place_order(self, tier: ImmortalTier, nickname: str | None, payment: tuple[PaymentMethod, int]) -> OrderId:
        has_message = tier is not ImmortalTier.NONE
        command = PlaceOrderFactory.build(
            immortal_tier=tier,
            message="Felicidades!" if has_message else None,
            nickname=nickname if has_message else None,
        )
        total = _GIFTS + self.catalog.immortal_price(tier)
        same_address_boletos = sum(
            EmailKind.BOLETO_ISSUED in item.emails
            and item.order.payer_email is not None
            and item.order.payer_email.lower() == command.payer.email.lower()
            for item in self.book.orders.values()
        )
        order = self.run(place(self.world, command.model_copy(update={"payment": _payment(*payment, total)})))
        boleto_email = order.method is PaymentMethod.BOLETO and same_address_boletos < 3
        self.book.orders[order.id] = Expected(order, boleto_email=boleto_email)
        return order.id

    @rule(
        target=events,
        order_id=placed,
        kind=st.sampled_from(PaymentEventKind),
        off_by=st.sampled_from(["0.00", "0.00", "0.00", "-100.00", "1000.00", "1e9999999"]),
        by_gateway_id=st.booleans(),
        card=st.sampled_from([1, 2, None]),
        other_charge=st.booleans(),
    )
    def deliver_event(
        self,
        order_id: OrderId,
        kind: PaymentEventKind,
        off_by: str,
        card: int | None,
        *,
        by_gateway_id: bool,
        other_charge: bool,
    ) -> PaymentEvent:
        expected = self.book.orders[order_id]
        order = expected.order
        share = (order.total / order.installments).quantize(CENT)
        value = share + Decimal(off_by) if "e" not in off_by else Decimal(off_by)
        card_share = next((item for item in order.cards if item.position == card), None) if order.cards else None
        if card_share is not None:
            payment_id = "pay_reserva_antiga" if other_charge else card_share.payment_id
            installment_id = None if other_charge else card_share.installment_id
            event_order_id: OrderId | None = order_id
        else:
            payment_id = order.gateway_payment_id
            installment_id = order.gateway_installment_id
            event_order_id = None if by_gateway_id else order_id
        event = PaymentEventFactory.build(
            event_id=f"evt_{uuid4()}",
            kind=kind,
            value=value,
            order_id=event_order_id,
            payment_id=payment_id,
            installment_id=installment_id,
            card_position=card if order.cards else None,
        )
        self._deliver(event, order_id, matches_card=not other_charge)
        return event

    @rule(event=events, order_id=placed)
    def redeliver_event(self, event: PaymentEvent, order_id: OrderId) -> None:
        # A mesma chave de evento nunca faz efeito de novo, nem apontando para outro pedido.
        forged = event.model_copy(update={"order_id": order_id})
        for repeated in (event, forged):
            assert self.run(self.world.payment_events.handle(repeated)) is None

    @rule(target=events, order_id=placed)
    def event_for_nobody(self, order_id: OrderId) -> PaymentEvent:
        event = PaymentEventFactory.build(payment_id=f"pay_{uuid4()}")
        assert event.order_id != order_id
        assert self.run(self.world.payment_events.handle(event)) is None
        self.book.delivered.add(event.event_id)
        return event

    @rule()
    def capture_cards(self) -> None:
        # A rotina cobra de uma vez todos os pedidos divididos que ainda esperam.
        self.run(self.world.card_capture.process_due())
        for expected in self.book.orders.values():
            if expected.order.cards and expected.status is OrderStatus.PENDING:
                self.book.changes += expected.apply(PaymentEventKind.PAID, right_value=True)

    @rule(order_id=placed, hidden=st.booleans())
    def moderate(self, order_id: OrderId, *, hidden: bool) -> None:
        entries = self.run(self.mural.admin_entries(before=None, limit=_LISTING_LIMIT))
        for entry in entries:
            if entry.order_id == order_id:
                _ = self.run(self.mural.set_hidden(entry.id, hidden=hidden))
                self.book.orders[order_id].hidden = hidden

    @rule(order_id=placed)
    def anonymize(self, order_id: OrderId) -> None:
        expected = self.book.orders[order_id]
        if expected.status is OrderStatus.PENDING:
            with pytest.raises(OrderPendingError):
                _ = self.run(self.world.admin.anonymize(order_id))
            return
        erased = self.run(self.world.admin.anonymize(order_id))
        assert erased.anonymized_at is not None
        if expected.anonymized_at is None:
            expected.anonymized_at, expected.emails = erased.anonymized_at, frozenset()
        assert erased.anonymized_at == expected.anonymized_at

    @invariant()
    def orders_match_the_model(self) -> None:
        for order_id, expected in self.book.orders.items():
            stored = self.run(self.world.orders.get(order_id))
            assert stored is not None
            assert stored.status is expected.status
            assert expected.times_paid <= 1
            assert (stored.paid_at is not None) is (expected.times_paid == 1)
            assert stored.total == expected.order.total
            assert stored.lines == expected.order.lines
            assert stored.gateway_payment_id == expected.order.gateway_payment_id
            assert stored.cards == expected.order.cards
            self._only_an_anonymized_order_loses_its_data(stored, expected)

    def _only_an_anonymized_order_loses_its_data(self, stored: Order, expected: Expected) -> None:
        assert stored.anonymized_at == expected.anonymized_at
        texts = (stored.payer_name, stored.payer_email, stored.nickname, stored.message, stored.pix, stored.boleto)
        order = expected.order
        # O código Pix e o boleto só ficam guardados enquanto o pedido espera o pagamento.
        codes = (order.pix, order.boleto) if stored.status is OrderStatus.PENDING else (None, None)
        original = (order.payer_name, order.payer_email, order.nickname, order.message, *codes)
        assert texts == (original if expected.anonymized_at is None else (None,) * len(original))
        assert bool(self.run(self.world.orders.token_hashes(order.id))) is (expected.anonymized_at is None)

    @invariant()
    def emails_are_queued_once_per_payment(self) -> None:
        if not self.book.orders:
            return
        later = datetime.now(UTC) + timedelta(minutes=1)
        due = self.run(self.world.outbox.due_emails(now=later, limit=1000))
        queued = sorted((str(email.order_id), email.kind) for email in due)
        assert queued == sorted(
            (str(order_id), kind) for order_id, expected in self.book.orders.items() for kind in expected.emails
        )

    @invariant()
    def mural_shows_only_paid_visible_messages(self) -> None:
        if not self.book.orders:
            return
        page = self.run(MuralService(self.mural).public_page(before=None, limit=_LISTING_LIMIT))
        signed = sorted(
            (expected.order.immortal_tier.value, expected.order.nickname or ANONYMOUS_NICKNAME)
            for expected in self.book.orders.values()
            if expected.in_mural
        )
        assert sorted((entry.tier.value, entry.nickname) for entry in (*page.hall_of_fame, *page.entries)) == signed
        assert {entry.tier for entry in page.hall_of_fame} <= {ImmortalTier.GOLD, ImmortalTier.LEGENDARY}
        assert {entry.tier for entry in page.entries} <= {ImmortalTier.COMMON}

    @invariant()
    def totals_count_only_paid_orders(self) -> None:
        if not self.book.orders:
            return
        summary = self.run(PostgresAdminRepository(self.database).summary())
        paid = [expected.order for expected in self.book.orders.values() if expected.status is OrderStatus.PAID]
        assert summary.paid_orders == len(paid)
        assert summary.paid_total == sum((order.total for order in paid), Decimal(0))
        assert sum((item.total for item in summary.items), Decimal(0)) == summary.gifts_total

    @invariant()
    def followers_are_notified_once_per_change(self) -> None:
        assert len(self.world.signals.notified) == self.book.changes
        assert self.world.signals.wakes == sum(expected.wakes for expected in self.book.orders.values())

    @override
    def teardown(self) -> None:
        with self.opened:
            self.run(self.database.close())

    def _deliver(self, event: PaymentEvent, order_id: OrderId, *, matches_card: bool = True) -> None:
        expected = self.book.orders[order_id]
        share = expected.order.total / expected.order.installments
        value = event.value or Decimal(0)
        if event.card_position is not None:
            changed = expected.apply_to_card(event.kind, event.card_position, matches_card=matches_card)
        else:
            changed = expected.apply(event.kind, right_value=value.adjusted() < 6 and abs(value - share) < CENT)
        status = self.run(self.world.payment_events.handle(event))
        assert status is (expected.status if changed else None)
        self.book.delivered.add(event.event_id)
        self.book.changes += changed


# Depois de cada passo, todos os pedidos são relidos do banco, por isso há menos exemplos aqui.
@pytest.mark.timeout(120)
def test_any_sequence_of_events_keeps_the_invariants(postgres: PostgresServer) -> None:
    class Machine(OrderMachine):
        server = postgres

    run_state_machine_as_test(Machine, settings=settings(max_examples=40, stateful_step_count=25))
