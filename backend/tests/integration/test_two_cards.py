"""Um pedido em dois cartões: ou os dois são cobrados, ou nenhum fica cobrado."""

import asyncio
import json
import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final, override
from uuid import uuid4

import httpx
import pytest
import time_machine
from pydantic import SecretStr, TypeAdapter

from app.api.schemas import AdminOrdersView, OrderView
from app.application.card_capture import RELEASE_DELAYS, CardCaptureWorker, CardQueue
from app.application.checkout import CardControls, CheckoutService, OrderLimits
from app.application.order_sweeper import UNCONFIRMED_TTL, OrderSweeper
from app.domain.errors import PaymentDeclinedError, PaymentUnavailableError, StorageError
from app.domain.models import (
    PAYMENT_EMAILS,
    ChargeState,
    EmailKind,
    Order,
    OrderId,
    OrderStatus,
    PaymentEventKind,
    PaymentMethod,
    PlaceOrder,
    RefundProgress,
)
from app.infra.logging import configure_logging, redact_event
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.security.rate_limit import SlidingWindowCardBrake
from tests.adversarial.support import ScriptedGateway, as_object, assert_problem, order_id_of, place, submit
from tests.conftest import ADMIN_ASSERTION, World, build_world
from tests.factories import (
    AMBIGUOUS_CARD,
    CAPTURE_REFUSED_CARD,
    DECLINED_CARD,
    SECOND_CARD,
    VALID_CARD,
    Json,
    PaymentEventFactory,
    card_payment,
    order_with,
    pix_payload,
    two_cards_payment,
)
from tests.fake_clock import FakeClock
from tests.fake_http import FakeHttp, bank_refusal, reply
from tests.log_state import restored_logging

if TYPE_CHECKING:
    from pathlib import Path
    from uuid import UUID

    from app.domain.models import Catalog, Charge, PaymentCapabilities
    from app.infra.db.database import Database
    from tests.adversarial.support import Hook

pytestmark = pytest.mark.anyio

ADMIN: Final = {"Cf-Access-Jwt-Assertion": ADMIN_ASSERTION}
AMEX: Final = "378282246310005"
NICKNAME: Final = "Tia do Pavê"


@dataclass
class TwoCardsGateway(ScriptedGateway):
    """Gateway mock que anota a ordem das chamadas e deixa o teste agir antes de cobrar, desfazer e soltar."""

    before_capture: Hook | None = None
    before_undo: Hook | None = None
    before_release: Hook | None = None
    calls: list[str] = field(default_factory=list)

    @override
    async def create_charge(self, order: Order, command: PlaceOrder, *, client_ip: str) -> Charge:
        self.calls.append("reserve")
        return await super().create_charge(order, command, client_ip=client_ip)

    @override
    async def capture_cards(self, order: Order) -> bool:
        self.calls.append("capture")
        if self.before_capture is not None:
            await self.before_capture(order)
        return await super().capture_cards(order)

    @override
    async def undo_cards(self, order: Order) -> None:
        self.calls.append("undo")
        if self.before_undo is not None:
            await self.before_undo(order)
        await super().undo_cards(order)

    @override
    async def release_cards(self, order: Order) -> None:
        self.calls.append("release")
        if self.before_release is not None:
            await self.before_release(order)
        await super().release_cards(order)


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> TwoCardsGateway:
    return TwoCardsGateway(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: TwoCardsGateway) -> World:
    return build_world(database, catalog, gateway)


async def _offline(_order: Order) -> None:
    raise PaymentUnavailableError


async def _stored(world: World, order_id: OrderId) -> Order:
    order = await world.orders.get(order_id)
    assert order is not None
    return order


async def _by_key(world: World, key: UUID) -> Order:
    order = await world.orders.get_by_key(key)
    assert order is not None
    return order


async def _emails(world: World) -> list[EmailKind]:
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=50)
    return sorted(email.kind for email in due)


async def _until_paid(world: World, order_id: OrderId) -> None:
    while True:
        if await world.orders.get_status(order_id) is OrderStatus.PAID:
            return
        await asyncio.sleep(0.005)


async def _times_in_mural(client: httpx.AsyncClient) -> int:
    return (await client.get("/api/mural")).text.count(NICKNAME)


async def _notice(
    world: World,
    order: Order,
    kind: PaymentEventKind,
    position: int | None,
    *,
    value: Decimal | None = None,
    charge_ids: tuple[str | None, str | None] | None = None,
) -> OrderStatus | None:
    """O aviso do Asaas sobre a cobrança de um dos dois cartões."""
    if charge_ids is not None:
        payment_id, installment_id = charge_ids
    else:
        card = next((item for item in order.cards if item.position == position), None)
        payment_id, installment_id = (card.payment_id, card.installment_id) if card is not None else (None, None)
    event = PaymentEventFactory.build(
        order_id=order.id,
        kind=kind,
        payment_id=payment_id,
        installment_id=installment_id,
        card_position=position,
        value=order.total if value is None else value,
    )
    return await world.payment_events.handle(event)


async def _paid(world: World) -> Order:
    order = await place(world, order_with(two_cards_payment()))
    await world.card_capture.process_due()
    return await _stored(world, order.id)


def _with_clock(world: World, catalog: Catalog, clock: FakeClock) -> World:
    """O mesmo mundo, com a fila dos cartões no relógio do teste."""
    queue = CardQueue(clock=clock)
    checkout = CheckoutService(
        catalog=catalog,
        limits=OrderLimits(
            message_max_length=280, nickname_max_length=40, max_lines=32, max_order_total=Decimal("50000.00")
        ),
        orders=world.orders,
        gateway=world.gateway,
        fingerprint_key=SecretStr("chave-de-teste"),
        card_controls=CardControls(brake=SlidingWindowCardBrake(limit=1_000, window_seconds=60), queue=queue),
    )
    capture = CardCaptureWorker(
        queue=queue,
        orders=world.orders,
        gateway=world.gateway,
        checkout=checkout,
        payment_events=world.payment_events,
        notifier=world.signals,
    )
    return replace(world, checkout=checkout, card_queue=queue, card_capture=capture)


# --- Divisão do valor ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payment", "slug", "field"),
    [
        (two_cards_payment(amounts=("200.00", "120.99")), "validation", "payment.cards.1.amount"),
        (two_cards_payment(amounts=("200.00", "121.01")), "validation", "payment.cards.1.amount"),
        (two_cards_payment(amounts=("4.99", "316.01")), "validation", "payment.cards.0.amount"),
        (two_cards_payment(amounts=("316.01", "4.99")), "validation", "payment.cards.1.amount"),
        (two_cards_payment(VALID_CARD, VALID_CARD), "validation", "payment.cards"),
        (two_cards_payment(AMEX, installments=(13, 1)), "installments-invalid", "payment.cards.0.installments"),
        (two_cards_payment(second=AMEX, installments=(1, 13)), "installments-invalid", "payment.cards.1.installments"),
        # O piso da parcela vale sobre a parte de cada cartão, não sobre o total do pedido.
        (
            two_cards_payment(amounts=("310.00", "11.00"), installments=(1, 3)),
            "installments-invalid",
            "payment.cards.1.installments",
        ),
        (two_cards_payment(installments=(1, 22)), "validation", "payment.cards.1.installments"),
        (two_cards_payment(second="5555555555554445"), "validation", "payment.cards.1.card.number"),
        (two_cards_payment(amounts=("200", "121.00")), "validation", "payment.cards.0.amount"),
        ({"method": "two_cards", "billing": card_payment()["billing"]}, "validation", "payment.cards"),
        (two_cards_payment() | {"billing": None}, "validation", "payment.billing"),
    ],
)
async def test_a_wrong_split_points_to_the_field_and_reserves_nothing(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway, payment: Json, slug: str, field: str
) -> None:
    key = uuid4()
    answer = await submit(client, key=str(key), payment=payment)
    _ = assert_problem(answer, 422, slug)
    assert f'"field":"{field}"' in answer.text
    for number in (VALID_CARD, SECOND_CARD, AMEX, "5555555555554445"):
        assert number not in answer.text
    assert gateway.calls == []
    assert await world.orders.get_by_key(key) is None


async def test_repeating_the_same_card_returns_the_user_facing_message(client: httpx.AsyncClient) -> None:
    answer = await submit(client, payment=two_cards_payment(VALID_CARD, VALID_CARD))
    problem = assert_problem(answer, 422, "validation")
    assert problem["errors"] == [{"field": "payment.cards", "message": "Use dois cartões diferentes."}]
    assert VALID_CARD not in answer.text


@pytest.mark.parametrize(
    ("second", "amounts", "installments"),
    [
        (SECOND_CARD, ("5.00", "316.00"), (1, 1)),
        (SECOND_CARD, ("200.00", "121.00"), (21, 21)),
        (AMEX, ("200.00", "121.00"), (1, 12)),
    ],
)
async def test_each_card_may_go_to_its_own_limit(
    client: httpx.AsyncClient, second: str, amounts: tuple[str, str], installments: tuple[int, int]
) -> None:
    payment = two_cards_payment(second=second, amounts=amounts, installments=installments)
    answer = await submit(client, payment=payment)
    assert answer.status_code == 201, answer.text
    view = OrderView.model_validate_json(answer.content)
    assert (view.method, view.installments, view.total) == (PaymentMethod.TWO_CARDS, 1, Decimal("321.00"))
    assert [(str(card.amount), card.installments) for card in view.cards] == list(
        zip(amounts, installments, strict=True)
    )


@pytest.mark.parametrize("payment", [{"method": "boleto"}, two_cards_payment()])
async def test_a_method_out_of_the_catalog_is_refused(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities, payment: Json
) -> None:
    offered = (PaymentMethod.PIX, PaymentMethod.CREDIT_CARD)
    gateway = TwoCardsGateway(capabilities.model_copy(update={"methods": offered}))
    shop = build_world(database, catalog, gateway)
    transport = httpx.ASGITransport(app=shop.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as guest:
        problem = assert_problem(await submit(guest, payment=payment), 422, "validation")
        assert problem["errors"] == [
            {"field": "payment.method", "message": "Esta forma de pagamento não está disponível."}
        ]
        assert (await submit(guest, payment=card_payment())).status_code == 201
    assert gateway.calls == ["reserve"]


# --- Reserva e cobrança -------------------------------------------------------------------------------------------


async def test_the_order_is_paid_only_after_both_charges_and_only_once(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    created = await submit(client, payment=two_cards_payment())
    assert created.status_code == 201, created.text
    order_id = order_id_of(created)
    seen = as_object(created)
    assert (seen["status"], seen["pix"], seen["boleto"]) == ("pending", None, None)
    assert gateway.captured == []
    assert await _emails(world) == []
    assert await _times_in_mural(client) == 0

    for _ in range(3):
        await world.card_capture.process_due()
    assert gateway.calls == ["reserve", "capture"]
    assert as_object(await client.get(f"/api/orders/{order_id}"))["status"] == "paid"
    assert await _emails(world) == sorted(PAYMENT_EMAILS)
    assert await _times_in_mural(client) == 1
    assert (world.signals.notified, world.signals.wakes) == ([order_id], 1)

    order = await _stored(world, order_id)
    assert await asyncio.gather(*(world.payment_events.confirm_cards(order) for _ in range(5))) == [None] * 5
    assert await _emails(world) == sorted(PAYMENT_EMAILS)
    assert await _times_in_mural(client) == 1
    assert (await _stored(world, order_id)).paid_at == order.paid_at


async def test_the_panel_shows_both_charges(client: httpx.AsyncClient, world: World) -> None:
    order = await place(world, order_with(two_cards_payment(installments=(1, 3))))
    page = AdminOrdersView.model_validate_json((await client.get("/api/admin/orders", headers=ADMIN)).content)
    (listed,) = page.orders
    # No parcelado, o código que serve no painel do Asaas é o do parcelamento.
    assert listed.charge_ids == (f"pay_mock_{order.id.hex}_1", f"ins_mock_{order.id.hex}_2")
    assert [(card.amount, card.installments) for card in listed.cards] == [
        (Decimal("200.00"), 1),
        (Decimal("121.00"), 3),
    ]


async def test_a_card_refused_at_the_charge_undoes_the_order(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    payment, key = two_cards_payment(second=CAPTURE_REFUSED_CARD), str(uuid4())
    order_id = order_id_of(await submit(client, key=key, payment=payment))
    assert await world.orders.get_status(order_id) is OrderStatus.PENDING
    for _ in range(2):
        await world.card_capture.process_due()
    order = await _stored(world, order_id)
    assert (order.status, order.charge_state) == (OrderStatus.DECLINED, ChargeState.NOT_CHARGED)
    assert order.undoing_at is not None
    assert gateway.calls == ["reserve", "capture", "undo"]
    assert gateway.undone == [order_id]
    assert world.signals.notified == [order_id]
    # Quem fechou a página fica sabendo, uma vez só.
    assert (await _emails(world), await _times_in_mural(client)) == ([EmailKind.PAYMENT_UNDONE], 0)
    _ = assert_problem(await submit(client, key=key, payment=payment), 402, "payment-declined")
    assert gateway.calls == ["reserve", "capture", "undo"]


async def test_an_interrupted_undo_never_captures_again_on_the_next_round(
    world: World, gateway: TwoCardsGateway, caplog: pytest.LogCaptureFixture
) -> None:
    """Se desfazer falhar no meio, a decisão já está no banco: a ronda seguinte só termina de desfazer."""
    order = await place(world, order_with(two_cards_payment(second=CAPTURE_REFUSED_CARD)))
    gateway.before_undo = _offline
    await world.card_capture.process_due()
    interrupted = await _stored(world, order.id)
    assert (interrupted.status, interrupted.charge_state) == (OrderStatus.PENDING, ChargeState.CREATED)
    assert interrupted.undoing_at is not None
    assert gateway.calls == ["reserve", "capture", "undo"]
    assert "card_capture_undone" in caplog.text
    assert "card_capture_postponed" in caplog.text

    gateway.before_undo = None
    await world.card_capture.process_due()
    finished = await _stored(world, order.id)
    assert (finished.status, finished.charge_state) == (OrderStatus.DECLINED, ChargeState.NOT_CHARGED)
    assert finished.undoing_at == interrupted.undoing_at
    assert gateway.calls == ["reserve", "capture", "undo", "undo"]
    assert gateway.captured == []
    assert gateway.undone == [order.id]
    assert await _emails(world) == [EmailKind.PAYMENT_UNDONE]


async def test_undoing_persisted_stops_asaas_from_capturing_card_two_after_refund_timeout(
    world: World, capabilities: PaymentCapabilities
) -> None:
    """Cartão 1 cobrado + estorno dando timeout e cartão 2 ainda capturável: a próxima ronda não captura o 2."""
    order = await place(world, order_with(two_cards_payment()))
    card_1, card_2 = order.cards
    assert card_1.payment_id is not None
    assert card_2.payment_id is not None
    capture_1 = f"POST /v3/payments/{card_1.payment_id}/captureAuthorizedPayment"
    capture_2 = f"POST /v3/payments/{card_2.payment_id}/captureAuthorizedPayment"
    refund_1 = f"POST /v3/payments/{card_1.payment_id}/refund"
    refund_2 = f"POST /v3/payments/{card_2.payment_id}/refund"
    api = FakeHttp(
        {
            # Ronda 1 capture_cards lê ambos (AUTHORIZED, AUTHORIZED), captura 1 (CONFIRMED), captura 2 (recusada,
            # segue AUTHORIZED); undo_cards lê ambos (CONFIRMED, AUTHORIZED), solta 2 (OK) e estorno do 1 dá timeout.
            # Ronda 2 undo_cards lê ambos (CONFIRMED, AUTHORIZED -> mesmo se 2 ainda pudesse ser capturado!) e desfaz.
            f"GET /v3/payments/{card_1.payment_id}": [
                reply(200, {"id": card_1.payment_id, "status": "AUTHORIZED"}),
                reply(200, {"id": card_1.payment_id, "status": "CONFIRMED"}),
                reply(200, {"id": card_1.payment_id, "status": "CONFIRMED"}),
                reply(200, {"id": card_1.payment_id, "status": "CONFIRMED"}),
            ],
            f"GET /v3/payments/{card_2.payment_id}": [
                reply(200, {"id": card_2.payment_id, "status": "AUTHORIZED"}),
                reply(200, {"id": card_2.payment_id, "status": "AUTHORIZED"}),
                reply(200, {"id": card_2.payment_id, "status": "AUTHORIZED"}),
                reply(200, {"id": card_2.payment_id, "status": "AUTHORIZED"}),
            ],
            capture_1: [reply(200, {})],
            # Se a ronda 2 chamasse capture_cards de novo, o segundo POST teria resposta 200 e cobraria o cartão 2!
            capture_2: [bank_refusal(), reply(200, {})],
            refund_1: [httpx.ReadTimeout("demorou"), reply(200, {})],
            refund_2: [reply(200, {})],
        }
    )
    asaas = AsaasPaymentGateway(
        client=api.client(),
        base_url="https://api-sandbox.asaas.com",
        api_key=SecretStr("chave-de-teste-do-asaas"),
        capabilities=capabilities,
    )
    worker = CardCaptureWorker(
        queue=world.card_queue,
        orders=world.orders,
        gateway=asaas,
        checkout=world.checkout,
        payment_events=world.payment_events,
        notifier=world.signals,
    )

    await worker.process_due()
    after_first = await _stored(world, order.id)
    assert (after_first.status, after_first.charge_state) == (OrderStatus.PENDING, ChargeState.CREATED)
    assert after_first.undoing_at is not None
    posts_round_1 = [f"POST {req.url.path}" for req in api.requests if req.method == "POST"]
    assert posts_round_1 == [capture_1, capture_2, refund_2, refund_1]

    await worker.process_due()
    after_second = await _stored(world, order.id)
    assert (after_second.status, after_second.charge_state) == (OrderStatus.DECLINED, ChargeState.NOT_CHARGED)
    posts_all = [f"POST {req.url.path}" for req in api.requests if req.method == "POST"]
    # Nenhuma nova captura na ronda 2: foi direto para undo_cards.
    assert posts_all == [capture_1, capture_2, refund_2, refund_1, refund_2, refund_1]
    assert await _emails(world) == [EmailKind.PAYMENT_UNDONE]
    assert world.signals.notified == [order.id]


async def test_a_card_refused_at_the_reservation_ends_the_order(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    payment, key = two_cards_payment(second=DECLINED_CARD), uuid4()
    for _ in range(2):
        _ = assert_problem(await submit(client, key=str(key), payment=payment), 402, "payment-declined")
    assert gateway.calls == ["reserve"]
    order = await _by_key(world, key)
    assert (order.status, order.charge_state) == (OrderStatus.DECLINED, ChargeState.NOT_CHARGED)
    await world.card_capture.process_due()
    assert gateway.captured == []
    assert (await _emails(world), await _times_in_mural(client)) == ([], 0)


async def test_a_refusal_schedules_every_release(world: World, catalog: Catalog, gateway: TwoCardsGateway) -> None:
    clock = FakeClock()
    shop, key = _with_clock(world, catalog, clock), uuid4()
    with pytest.raises(PaymentDeclinedError):
        _ = await place(shop, order_with(two_cards_payment(second=DECLINED_CARD)), key=key)
    order = await _by_key(world, key)
    start = clock.now
    for times, delay in enumerate(RELEASE_DELAYS):
        if delay:
            clock.now = start + delay - 1
            await shop.card_capture.process_due()
            assert gateway.released == [order.id] * times
        clock.now = start + delay
        await shop.card_capture.process_due()
        assert gateway.released == [order.id] * (times + 1)
    clock.now += 100_000
    await shop.card_capture.process_due()
    assert len(gateway.released) == len(RELEASE_DELAYS)


async def test_a_failed_release_waits_for_the_next(
    world: World, catalog: Catalog, gateway: TwoCardsGateway, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FakeClock()
    shop = _with_clock(world, catalog, clock)
    with pytest.raises(PaymentDeclinedError):
        _ = await place(shop, order_with(two_cards_payment(DECLINED_CARD)))
    gateway.before_release = _offline
    await shop.card_capture.process_due()
    assert gateway.released == []
    assert "card_release_postponed" in caplog.text
    gateway.before_release = None
    clock.now += RELEASE_DELAYS[1]
    await shop.card_capture.process_due()
    assert len(gateway.released) == 1


async def test_without_an_answer_nothing_was_charged(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    key = uuid4()
    answer = await submit(client, key=str(key), payment=two_cards_payment(second=AMBIGUOUS_CARD))
    assert assert_problem(answer, 503, "payment-unavailable")["not_charged"] is True
    order = await _by_key(world, key)
    assert (order.status, order.charge_state) == (OrderStatus.PENDING, ChargeState.NOT_CHARGED)
    await world.card_capture.process_due()
    assert gateway.calls == ["reserve", "release"]


async def test_the_same_key_tries_again_after_dropping_the_old_reservations(
    world: World, catalog: Catalog, gateway: TwoCardsGateway
) -> None:
    clock = FakeClock()
    shop, key, command = _with_clock(world, catalog, clock), uuid4(), order_with(two_cards_payment())
    gateway.before_charge = _offline
    with pytest.raises(PaymentUnavailableError) as failed:
        _ = await place(shop, command, key=key)
    assert failed.value.not_charged

    # Sem conseguir soltar as antigas, não reserva outra vez.
    gateway.before_release = _offline
    with pytest.raises(PaymentUnavailableError):
        _ = await place(shop, command, key=key)
    assert gateway.calls == ["reserve", "release"]
    gateway.before_charge = gateway.before_release = None
    gateway.calls.clear()

    order = await place(shop, command, key=key)
    assert order.charge_state is ChargeState.CREATED
    assert gateway.calls == ["release", "reserve"]
    # As solturas marcadas pela primeira tentativa não podem desfazer a que deu certo.
    clock.now += max(RELEASE_DELAYS)
    await shop.card_capture.process_due()
    assert gateway.calls == ["release", "reserve", "capture"]
    assert await world.orders.get_status(order.id) is OrderStatus.PAID


async def _interrupted(world: World, gateway: TwoCardsGateway, key: UUID) -> Order:
    """O processo morre com a reserva no ar: ninguém grava como ela terminou."""
    reached = asyncio.Event()

    async def hang(_order: Order) -> None:
        reached.set()
        _ = await asyncio.Event().wait()

    gateway.before_charge = hang
    task = asyncio.create_task(place(world, order_with(two_cards_payment()), key=key))
    async with asyncio.timeout(5):
        _ = await reached.wait()
    _ = task.cancel()
    _ = await asyncio.wait([task])
    gateway.before_charge = None
    gateway.calls.clear()
    return await _by_key(world, key)


async def test_a_crash_in_the_middle_can_be_retried(world: World, gateway: TwoCardsGateway) -> None:
    key = uuid4()
    interrupted = await _interrupted(world, gateway, key)
    assert (interrupted.status, interrupted.charge_state) == (OrderStatus.PENDING, ChargeState.IN_FLIGHT)
    await world.card_capture.process_due()
    assert gateway.calls == []
    order = await place(world, order_with(two_cards_payment()), key=key)
    assert (order.id, order.charge_state) == (interrupted.id, ChargeState.CREATED)
    await world.card_capture.process_due()
    assert gateway.calls == ["release", "reserve", "capture"]
    assert await world.orders.get_status(order.id) is OrderStatus.PAID


async def test_a_crash_nobody_retries_expires_without_a_charge(world: World, gateway: TwoCardsGateway) -> None:
    order = await _interrupted(world, gateway, uuid4())
    with time_machine.travel(datetime.now(UTC) + UNCONFIRMED_TTL + timedelta(minutes=1), tick=False):
        assert await OrderSweeper(checkout=world.checkout, notifier=world.signals).sweep() == 1
    assert await world.orders.get_status(order.id) is OrderStatus.EXPIRED
    assert gateway.calls == ["release"]


async def test_the_same_key_never_reserves_again(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    key = str(uuid4())
    answers = [await submit(client, key=key, payment=two_cards_payment()) for _ in range(2)]
    await world.card_capture.process_due()
    answers.append(await submit(client, key=key, payment=two_cards_payment()))
    assert [answer.status_code for answer in answers] == [201] * 3
    assert len({order_id_of(answer) for answer in answers}) == 1
    assert [as_object(answer)["status"] for answer in answers] == ["pending", "pending", "paid"]
    assert gateway.calls == ["reserve", "capture"]


@pytest.mark.parametrize(
    "changed",
    [
        two_cards_payment(second=AMEX),
        two_cards_payment(SECOND_CARD, VALID_CARD),
        two_cards_payment(amounts=("201.00", "120.00")),
        two_cards_payment(installments=(1, 2)),
        card_payment(),
        {"method": "boleto"},
    ],
)
async def test_another_card_or_split_needs_another_key(
    client: httpx.AsyncClient, gateway: TwoCardsGateway, changed: Json
) -> None:
    key = str(uuid4())
    assert (await submit(client, key=key, payment=two_cards_payment())).status_code == 201
    _ = assert_problem(await submit(client, key=key, payment=changed), 409, "idempotency-conflict")
    assert gateway.calls == ["reserve"]


# --- O que fica no banco ------------------------------------------------------------------------------------------

# Códigos, assinaturas e horas são aleatórios e poderiam conter quatro dígitos quaisquer.
_RANDOM: Final = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32,}|\d{4}-\d\d-\d\dT[0-9:.]+\+00:00"
)


def _files(folder: Path) -> list[bytes]:
    return [path.read_bytes() for path in folder.glob("nossafase.db*")]


async def test_the_database_never_holds_card_data(world: World, tmp_path: Path) -> None:
    cards = ((VALID_CARD, "9786"), (SECOND_CARD, "8697"))
    body = json.dumps(pix_payload(payment=two_cards_payment())).replace("MARIA DA SILVA", "TITULAR CANARIO")
    for _, cvv in cards:
        body = body.replace('"cvv": "123"', f'"cvv": "{cvv}"', 1)
    order = await place(world, PlaceOrder.model_validate_json(body))
    await world.card_capture.process_due()
    assert await world.orders.get_status(order.id) is OrderStatus.PAID

    raw = b"".join(_files(tmp_path))
    with closing(sqlite3.connect(tmp_path / "nossafase.db")) as connection:
        dump = _RANDOM.sub("", "\n".join(line for line in connection.iterdump() if line.startswith("INSERT")))
    assert 'INSERT INTO "order_cards"' in dump
    assert "TITULAR CANARIO" not in dump
    for number, cvv in cards:
        assert number.encode() not in raw
        assert number[-4:] not in dump
        assert cvv not in dump


async def test_the_worker_only_reads_reserved_two_card_orders(world: World, gateway: TwoCardsGateway) -> None:
    others: list[Json] = [{"method": "pix"}, {"method": "boleto"}, card_payment()]
    for payment in others:
        assert (await place(world, order_with(payment))).charge_state is ChargeState.CREATED
    gateway.before_charge = _offline
    with pytest.raises(PaymentUnavailableError):
        _ = await place(world, order_with(two_cards_payment()))
    gateway.before_charge = None
    assert await world.orders.reserved_orders(limit=10) == ()
    first, second = [await place(world, order_with(two_cards_payment())) for _ in range(2)]
    assert await world.orders.reserved_orders(limit=10) == (first, second)
    assert await world.orders.reserved_orders(limit=1) == (first,)
    await world.card_capture.process_due()
    assert await world.orders.reserved_orders(limit=10) == ()


# --- Avisos do gateway --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", PaymentEventKind)
async def test_a_notice_about_one_card_does_not_move_a_pending_order(
    client: httpx.AsyncClient, world: World, kind: PaymentEventKind
) -> None:
    order = await place(world, order_with(two_cards_payment()))
    for position, share in ((1, Decimal("200.00")), (2, Decimal("121.00"))):
        for value in (share, order.total):
            assert await _notice(world, order, kind, position, value=value) is None
    assert await _stored(world, order.id) == order
    assert (await _emails(world), await _times_in_mural(client), world.signals.notified) == ([], 0, [])
    # O aviso ignorado também não atrapalha a cobrança que vem depois.
    await world.card_capture.process_due()
    assert await world.orders.get_status(order.id) is OrderStatus.PAID


@pytest.mark.parametrize(
    "kind",
    [PaymentEventKind.PAID, PaymentEventKind.EXPIRED, PaymentEventKind.DECLINED, PaymentEventKind.IGNORED],
)
async def test_a_late_notice_about_one_card_does_not_move_a_paid_order(world: World, kind: PaymentEventKind) -> None:
    order = await _paid(world)
    for position in (1, 2):
        assert await _notice(world, order, kind, position) is None
    assert await _stored(world, order.id) == order
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_notices_during_the_charge_do_not_pay_twice(
    client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway
) -> None:
    during: list[OrderStatus | None] = []

    async def confirmed(order: Order) -> None:
        during.extend([await _notice(world, order, PaymentEventKind.PAID, position) for position in (1, 2)])
        during.append(await world.orders.get_status(order.id))

    gateway.before_capture = confirmed
    order = await _paid(world)
    assert during == [None, None, OrderStatus.PENDING]
    assert order.status is OrderStatus.PAID
    assert await _emails(world) == sorted(PAYMENT_EMAILS)
    assert await _times_in_mural(client) == 1
    assert world.signals.notified == [order.id]


@pytest.mark.parametrize("positions", [(1, 2), (2, 1)])
async def test_the_order_is_refunded_when_both_amounts_came_back(
    client: httpx.AsyncClient, world: World, caplog: pytest.LogCaptureFixture, positions: tuple[int, int]
) -> None:
    order = await _paid(world)
    first, second = positions
    # O mesmo cartão avisado duas vezes não vale pelos dois.
    for _ in range(2):
        assert await _notice(world, order, PaymentEventKind.REFUNDED, first) is None
    assert await _stored(world, order.id) == order
    assert await _times_in_mural(client) == 1
    assert caplog.text.count("one_card_returned") == 2

    assert await _notice(world, order, PaymentEventKind.REFUNDED, second) is OrderStatus.REFUNDED
    assert await _times_in_mural(client) == 0
    for position in positions:
        assert await _notice(world, order, PaymentEventKind.REFUNDED, position) is None
    assert await _emails(world) == sorted([*PAYMENT_EMAILS, EmailKind.REFUND_DONE])


async def test_disputes_on_both_cards_do_not_claim_that_the_couple_paid_back(world: World) -> None:
    order = await _paid(world)
    assert await _notice(world, order, PaymentEventKind.DISPUTED, 1) is None
    assert await _notice(world, order, PaymentEventKind.DISPUTED, 2) is OrderStatus.REFUNDED
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_refund_notice_from_an_old_reservation_is_ignored_and_installment_id_matches(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """Soltar uma reserva antiga tem a mesma externalReference, mas outro payment_id: não pode contar como estorno."""
    placed = await place(world, order_with(two_cards_payment(installments=(1, 3))))
    await world.card_capture.process_due()
    order = await _stored(world, placed.id)
    card_1, card_2 = order.cards
    assert card_1.payment_id is not None
    assert card_2.installment_id is not None

    with caplog.at_level(logging.INFO):
        assert (
            await _notice(world, order, PaymentEventKind.REFUNDED, 1, charge_ids=("pay_reserva_antiga", None)) is None
        )
        assert await _notice(world, order, PaymentEventKind.REFUNDED, 2, charge_ids=("pay_outra", "ins_antiga")) is None
    assert [r.message for r in caplog.records if r.message == "other_charge_returned"] == ["other_charge_returned"] * 2
    assert "one_card_returned" not in caplog.text

    # Cartão 2 parcelado: o webhook de outra parcela traz outro payment_id, mas o mesmo installment_id.
    caplog.clear()
    with caplog.at_level(logging.INFO):
        assert (
            await _notice(
                world,
                order,
                PaymentEventKind.REFUNDED,
                2,
                charge_ids=("pay_parcela_2", card_2.installment_id),
            )
            is None
        )
    # Se a reserva antiga do cartão 1 tivesse sido marcada como devolvida, o pedido já teria virado refunded aqui.
    assert await world.orders.get_status(order.id) is OrderStatus.PAID
    assert [r.message for r in caplog.records if r.message == "one_card_returned"] == ["one_card_returned"]
    assert "other_charge_returned" not in caplog.text

    # Agora o cartão 1 real volta pelo payment_id: os dois voltaram e o pedido vira refunded.
    assert (
        await _notice(world, order, PaymentEventKind.REFUNDED, 1, charge_ids=(card_1.payment_id, None))
        is OrderStatus.REFUNDED
    )


@pytest.mark.parametrize("position", [1, 2])
async def test_one_card_returned_log_preserves_position_through_redaction(
    world: World, capsys: pytest.CaptureFixture[str], position: int
) -> None:
    """O campo `position` não pode ser apagado pela redação de logs (ao contrário de chaves com `card`)."""
    order = await _paid(world)
    direct = redact_event(None, "warning", {"event": "one_card_returned", "position": position, "kind": "refunded"})
    assert direct["position"] == position

    with restored_logging():
        configure_logging("INFO")
        _ = await _notice(world, order, PaymentEventKind.REFUNDED, position, charge_ids=("pay_reserva_antiga", None))
        _ = await _notice(world, order, PaymentEventKind.REFUNDED, position)
    lines = [
        TypeAdapter(dict[str, object]).validate_json(line)
        for line in capsys.readouterr().out.strip().splitlines()
        if line.strip()
    ]
    by_event = {
        str(entry["event"]): entry
        for entry in lines
        if entry.get("event") in {"one_card_returned", "other_charge_returned"}
    }
    assert by_event["other_charge_returned"]["position"] == position
    assert by_event["one_card_returned"]["position"] == position
    assert by_event["one_card_returned"]["order_id"] == str(order.id)


# --- Devolução e dados pessoais -----------------------------------------------------------------------------------


async def test_the_refund_is_automatic(client: httpx.AsyncClient, world: World, gateway: TwoCardsGateway) -> None:
    order = await place(world, order_with(two_cards_payment()))
    ask: Json = {"order_id": str(order.id), "email": "maria@example.com", "reason": "wrong_amount"}
    # Reservado ainda não é pago.
    _ = assert_problem(await client.post("/api/refund-requests", json=ask), 409, "refund-unavailable")
    await world.card_capture.process_due()
    answer = await client.post("/api/refund-requests", json=ask)
    assert answer.status_code == 200, answer.text
    assert '"method":"two_cards"' in answer.text
    assert '"state":"in_progress"' in answer.text
    assert await world.refund_worker.process_due() == 1
    assert await world.refund_worker.process_due() == 0
    assert gateway.refunds == [order.id]
    for position in (1, 2):
        assert (await _stored(world, order.id)).refund_progress is RefundProgress.IN_PROGRESS
        _ = await _notice(world, order, PaymentEventKind.REFUNDED, position)
    assert (await _stored(world, order.id)).refund_progress is RefundProgress.DONE
    assert EmailKind.REFUND_DONE in await _emails(world)


async def test_the_erasure_keeps_the_amounts_and_the_charges(world: World) -> None:
    order = await _paid(world)
    erased = await world.admin.anonymize(order.id)
    assert (erased.payer_name, erased.payer_email, erased.message, erased.nickname) == (None, None, None, None)
    assert (erased.cards, erased.charge_ids) == (order.cards, order.charge_ids)
    # O dinheiro que volta depois ainda acha o pedido.
    assert await _notice(world, order, PaymentEventKind.REFUNDED, 1) is None
    assert await _notice(world, order, PaymentEventKind.REFUNDED, 2) is OrderStatus.REFUNDED
    assert await _emails(world) == []


# --- Rotina -------------------------------------------------------------------------------------------------------


async def test_an_outage_postpones_the_charge(
    world: World, gateway: TwoCardsGateway, caplog: pytest.LogCaptureFixture
) -> None:
    order = await place(world, order_with(two_cards_payment()))
    gateway.before_capture = _offline
    await world.card_capture.process_due()
    with time_machine.travel(datetime.now(UTC) + timedelta(minutes=31), tick=False):
        await world.card_capture.process_due()
    postponed = [record.levelname for record in caplog.records if record.message == "card_capture_postponed"]
    # A demora só vira erro depois de meia hora.
    assert postponed == ["WARNING", "ERROR"]
    assert await _stored(world, order.id) == order
    gateway.before_capture = None
    await world.card_capture.process_due()
    assert await world.orders.get_status(order.id) is OrderStatus.PAID
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_a_stuck_order_does_not_hold_the_others(world: World, gateway: TwoCardsGateway) -> None:
    stuck, other = [await place(world, order_with(two_cards_payment())) for _ in range(2)]
    paid = asyncio.Event()

    async def wait_for_the_other(order: Order) -> None:
        if order.id == stuck.id:
            _ = await paid.wait()
            raise PaymentUnavailableError(charge_possible=True)

    gateway.before_capture = wait_for_the_other
    working = asyncio.create_task(world.card_capture.process_due())
    async with asyncio.timeout(5):
        await _until_paid(world, other.id)
        assert not working.done()
        paid.set()
        await working
    assert await world.orders.get_status(stuck.id) is OrderStatus.PENDING


async def test_the_routine_wakes_up_by_itself(world: World, gateway: TwoCardsGateway) -> None:
    released = asyncio.Event()

    async def note(_order: Order) -> None:
        released.set()

    gateway.before_release = note
    routine = asyncio.create_task(world.card_capture.run())
    try:
        async with asyncio.timeout(5):
            order = await place(world, order_with(two_cards_payment()))
            await _until_paid(world, order.id)
            with pytest.raises(PaymentDeclinedError):
                _ = await place(world, order_with(two_cards_payment(DECLINED_CARD)))
            _ = await released.wait()
        assert not routine.done()
    finally:
        _ = routine.cancel()
        _ = await asyncio.wait([routine])


async def test_the_routine_survives_a_broken_database(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    order = await place(world, order_with(two_cards_payment()))
    monkeypatch.setattr("app.application.card_capture._POLL_SECONDS", 0.01)
    calls = asyncio.Queue[None]()

    async def broken(**_kwargs: object) -> tuple[Order, ...]:
        await calls.put(None)
        raise StorageError

    with monkeypatch.context() as patch:
        patch.setattr(world.orders, "reserved_orders", broken)
        routine = asyncio.create_task(world.card_capture.run())
        async with asyncio.timeout(5):
            for _ in range(2):
                await calls.get()
    try:
        async with asyncio.timeout(5):
            await _until_paid(world, order.id)
    finally:
        _ = routine.cancel()
        _ = await asyncio.wait([routine])
    assert "card_capture_storage_failed" in caplog.text
