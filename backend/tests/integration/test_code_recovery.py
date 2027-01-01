"""O código para pagar que faltou volta sozinho: sem segunda cobrança, sem martelar o gateway e sem prender a página."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, override
from uuid import uuid4

import httpx
import pytest

from app.application.code_recovery import RETRY_SECONDS, CodeRecovery
from app.domain.errors import PaymentAmbiguousError, PaymentUnavailableError, StorageError
from app.domain.models import ChargeState, EmailKind, OrderStatus
from tests.adversarial.support import ScriptedGateway, as_object, order_id_of, place, submit
from tests.conftest import World, build_world
from tests.factories import (
    CardPaymentFactory,
    OrderFactory,
    PaymentEventFactory,
    PlaceOrderFactory,
    order_with,
    pix_payload,
    quadro_payload,
    two_cards_payment,
)
from tests.fake_clock import FakeClock

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from app.domain.models import Catalog, Charge, Order, OrderCommand, OrderId, PaymentCapabilities
    from app.infra.db.database import Database
    from tests.factories import Json

pytestmark = pytest.mark.anyio


@dataclass
class CodelessGateway(ScriptedGateway):
    """Cria a cobrança, mas a leitura do QR Code ou da linha do boleto falha; as consultas seguintes já o encontram."""

    finds: list[OrderId] = field(default_factory=list)

    @override
    async def create_charge(self, order: Order, command: OrderCommand, *, client_ip: str) -> Charge:
        charge = await super().create_charge(order, command, client_ip=client_ip)
        return charge.model_copy(update={"pix": None, "boleto": None})

    @override
    async def find_charge(self, order: Order) -> Charge | None:
        self.finds.append(order.id)
        return await super().find_charge(order)


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> CodelessGateway:
    return CodelessGateway(capabilities)


@pytest.fixture
def shop(database: Database, catalog: Catalog, gateway: CodelessGateway) -> World:
    return build_world(database, catalog, gateway)


@pytest.fixture
async def guest(shop: World) -> AsyncGenerator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=shop.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as opened:
        yield opened


@asynccontextmanager
async def _running(recovery: CodeRecovery) -> AsyncGenerator[None]:
    task = asyncio.create_task(recovery.run())
    try:
        yield
        assert not task.done()
    finally:
        _ = task.cancel()
        _ = await asyncio.wait([task])


async def _until_code(shop: World, order_id: OrderId) -> Order:
    async with asyncio.timeout(5):
        while True:
            order = await shop.orders.get(order_id)
            if order is not None and (order.pix or order.boleto) is not None:
                return order
            await asyncio.sleep(0.005)


@pytest.mark.parametrize(("page", "body"), [("/api/orders", pix_payload()), ("/api/orders/quadro", quadro_payload())])
async def test_following_the_order_finds_the_code_without_a_second_charge(
    guest: httpx.AsyncClient, shop: World, gateway: CodelessGateway, page: str, body: Json
) -> None:
    created = await guest.post(page, json=body, headers={"Idempotency-Key": str(uuid4())})
    path = f"/api/orders/{order_id_of(created)}"
    async with _running(shop.code_recovery):
        for response in (created, await guest.get(path)):
            assert as_object(response)["pix"] is None
        stored = await _until_code(shop, order_id_of(created))
    assert stored.pix is not None
    assert stored.pix.copy_paste in (await guest.get(path)).text
    assert stored.charge_state is ChargeState.CREATED
    assert len(gateway.attempts) == len(gateway.finds) == 1


async def test_following_the_order_finds_the_boleto_and_sends_it_once(
    guest: httpx.AsyncClient, shop: World, gateway: CodelessGateway
) -> None:
    created = await submit(guest, payment={"method": "boleto"})
    order_id = order_id_of(created)
    path = f"/api/orders/{order_id}"
    later = datetime.now(UTC) + timedelta(minutes=1)
    assert as_object(created)["boleto"] is None
    assert await shop.outbox.due_emails(now=later, limit=10) == ()
    async with _running(shop.code_recovery):
        assert as_object(await guest.get(path))["boleto"] is None
        stored = await _until_code(shop, order_id)
    assert stored.boleto is not None
    assert stored.boleto.digitable_line in (await guest.get(path)).text
    assert len(gateway.attempts) == len(gateway.finds) == 1
    assert [email.kind for email in await shop.outbox.due_emails(now=later, limit=10)] == [EmailKind.BOLETO_ISSUED]


async def test_a_slow_gateway_holds_neither_the_page_nor_other_orders(
    guest: httpx.AsyncClient, shop: World, gateway: CodelessGateway
) -> None:
    slow, other = await submit(guest), await submit(guest, nickname="Outra pessoa")
    asked, answered = asyncio.Event(), asyncio.Event()

    async def stall(order: Order) -> None:
        if order.id == order_id_of(slow):
            asked.set()
            _ = await answered.wait()

    gateway.before_find = stall
    async with _running(shop.code_recovery), asyncio.timeout(5):
        for created in (slow, other):
            assert (await guest.get(f"/api/orders/{order_id_of(created)}")).status_code == 200
        _ = await asked.wait()
        _ = await _until_code(shop, order_id_of(other))
        waiting = await guest.get(f"/api/orders/{order_id_of(slow)}")
        assert waiting.status_code == 200
        assert as_object(waiting)["pix"] is None
        # Uma nova rodada durante a consulta lenta desiste em vez de entrar na fila.
        await shop.checkout.recover_payment_code(order_id_of(slow))
        assert gateway.finds.count(order_id_of(slow)) == 1
        answered.set()
        _ = await _until_code(shop, order_id_of(slow))
    assert len(gateway.attempts) == 2


async def test_each_order_is_looked_up_once_per_interval(shop: World, gateway: CodelessGateway) -> None:
    lookups: asyncio.Queue[OrderId] = asyncio.Queue()

    async def unavailable(order: Order) -> None:
        lookups.put_nowait(order.id)
        raise PaymentUnavailableError

    gateway.before_find = unavailable
    clock = FakeClock()
    recovery = CodeRecovery(shop.checkout, clock=clock)
    first, second = await place(shop), await place(shop)

    async def follow(order: Order, *, looked_up: bool) -> None:
        for _ in range(5):
            recovery.request(order)
        if looked_up:
            async with asyncio.timeout(5):
                assert await lookups.get() == order.id
        await asyncio.sleep(0.02)
        assert lookups.empty()

    async with _running(recovery):
        await follow(first, looked_up=True)
        await follow(second, looked_up=True)
        clock.now += RETRY_SECONDS - 1
        await follow(first, looked_up=False)
        clock.now += 1
        await follow(first, looked_up=True)


@pytest.mark.parametrize("error", [PaymentUnavailableError(), StorageError()])
async def test_a_failed_lookup_leaves_room_for_the_next(
    shop: World,
    gateway: CodelessGateway,
    error: PaymentUnavailableError | StorageError,
    caplog: pytest.LogCaptureFixture,
) -> None:
    failed = asyncio.Event()

    async def fail(_order: Order) -> None:
        failed.set()
        raise error

    gateway.before_find = fail
    clock = FakeClock()
    recovery = CodeRecovery(shop.checkout, clock=clock)
    order = await place(shop)
    async with _running(recovery):
        recovery.request(order)
        async with asyncio.timeout(5):
            _ = await failed.wait()
        gateway.before_find = None
        clock.now += RETRY_SECONDS
        recovery.request(order)
        _ = await _until_code(shop, order.id)
    assert "code_recovery_postponed" in caplog.text
    assert len(gateway.attempts) == 1


async def test_an_ambiguous_charge_unknown_to_the_gateway_stays_as_it_is(shop: World, gateway: CodelessGateway) -> None:
    async def time_out(_order: Order) -> None:
        raise PaymentAmbiguousError

    gateway.before_charge = time_out
    order = await place(shop)
    await shop.checkout.recover_payment_code(order.id)
    assert gateway.finds == [order.id]
    assert await shop.orders.get(order.id) == order
    assert order.charge_state is ChargeState.AMBIGUOUS
    assert len(gateway.attempts) == 1


@pytest.mark.parametrize("method", ["pix", "boleto"])
async def test_payment_during_the_lookup_is_kept(shop: World, gateway: CodelessGateway, method: str) -> None:
    async def pay_meanwhile(order: Order) -> None:
        assert await shop.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID

    gateway.before_find = pay_meanwhile
    order = await place(shop, order_with({"method": method}))
    await shop.checkout.recover_payment_code(order.id)
    stored = await shop.orders.get(order.id)
    assert stored is not None
    assert (stored.status, stored.pix, stored.boleto) == (OrderStatus.PAID, None, None)
    # Pago antes da vez dele na fila: nem consulta.
    await shop.checkout.recover_payment_code(order.id)
    assert gateway.finds == [order.id]


async def test_a_stranger_cannot_trigger_a_lookup(
    guest: httpx.AsyncClient, shop: World, gateway: CodelessGateway
) -> None:
    created = await submit(guest)
    guest.cookies.clear()
    async with _running(shop.code_recovery):
        assert (await guest.get(f"/api/orders/{order_id_of(created)}")).status_code == 404
        await asyncio.sleep(0.02)
    await shop.checkout.recover_payment_code(OrderFactory.build().id)
    assert gateway.finds == []


async def test_orders_that_need_no_code_are_left_alone(shop: World, gateway: CodelessGateway) -> None:
    card = await place(shop, PlaceOrderFactory.build(payment=CardPaymentFactory.build()), key=uuid4())
    two_cards = await place(shop, order_with(two_cards_payment()))
    pix, boleto = await place(shop), await place(shop, order_with({"method": "boleto"}))
    settled = [
        card,
        two_cards,
        boleto.model_copy(update={"status": OrderStatus.EXPIRED}),
        boleto.model_copy(update={"boleto": shop.gateway.charges[boleto.id].boleto}),
        pix.model_copy(update={"status": OrderStatus.PAID}),
        pix.model_copy(update={"charge_state": ChargeState.NOT_CHARGED}),
        pix.model_copy(update={"pix": shop.gateway.charges[pix.id].pix}),
    ]
    async with _running(shop.code_recovery):
        for order in settled:
            shop.code_recovery.request(order)
        await asyncio.sleep(0.02)
    assert gateway.finds == []
