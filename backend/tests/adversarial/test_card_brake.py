"""Freio geral de cartões recusados: segura o teste de cartão roubado sem parar o Pix nem os pedidos já feitos."""

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import httpx
import pytest

from app.domain.errors import PaymentAmbiguousError, PaymentDeclinedError, PaymentUnavailableError
from app.infra.security.rate_limit import SlidingWindowCardBrake
from tests.adversarial.production import Production, running_production
from tests.adversarial.support import (
    QUADRO,
    SHOP,
    Door,
    ScriptedGateway,
    as_object,
    assert_problem,
    both_doors,
    order_id_of,
    submit,
)
from tests.conftest import build_world
from tests.factories import DECLINED_CARD, card_payment, two_cards_payment
from tests.fake_clock import FakeClock
from tests.fake_http import bank_refusal, errors, reply

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from pydantic import SecretStr

    from app.domain.models import Catalog, Order, PaymentCapabilities
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

LIMIT: Final = 3
WINDOW: Final = 600


@dataclass(frozen=True)
class Shop:
    client: httpx.AsyncClient
    gateway: ScriptedGateway
    clock: FakeClock

    async def decline_cards(self, times: int, *, door: Door = SHOP) -> None:
        for _ in range(times):
            refused = await door.submit(self.client, payment=card_payment(DECLINED_CARD))
            _ = assert_problem(refused, 402, "payment-declined")


@pytest.fixture
async def shop(database: Database, catalog: Catalog, capabilities: PaymentCapabilities) -> AsyncGenerator[Shop]:
    gateway, clock = ScriptedGateway(capabilities), FakeClock()
    brake = SlidingWindowCardBrake(limit=LIMIT, window_seconds=WINDOW, clock=clock)
    world = build_world(database, catalog, gateway, card_brake=brake)
    transport = httpx.ASGITransport(app=world.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield Shop(client, gateway, clock)


@both_doors
async def test_too_many_declines_pause_the_card_and_point_to_pix(
    shop: Shop, caplog: pytest.LogCaptureFixture, door: Door
) -> None:
    await shop.decline_cards(LIMIT, door=door)
    key = str(uuid4())
    for _ in range(2):
        blocked = await door.submit(shop.client, key=key, payment=card_payment())
        problem = assert_problem(blocked, 429, "rate-limited")
        assert "Pix" in str(problem["detail"])
        assert problem["not_charged"] is True
        assert blocked.headers["retry-after"] == str(WINDOW)
    assert len(shop.gateway.attempts) == LIMIT
    assert (await door.submit(shop.client)).status_code == 201
    assert [record.message for record in caplog.records].count("card_brake_tripped") == 1
    # Nada foi cobrado, então a mesma chave vale quando o cartão volta.
    shop.clock.now += WINDOW
    assert (await door.submit(shop.client, key=key, payment=card_payment())).status_code == 201


@pytest.mark.parametrize(("first", "then"), [(SHOP, QUADRO), (QUADRO, SHOP)], ids=["no quadro", "na lojinha"])
async def test_declines_at_the_shop_and_at_the_quadro_add_up(shop: Shop, first: Door, then: Door) -> None:
    await shop.decline_cards(LIMIT - 1, door=first)
    await shop.decline_cards(1, door=then)
    for door in (first, then):
        blocked = assert_problem(await door.submit(shop.client, payment=card_payment()), 429, "rate-limited")
        assert blocked["not_charged"] is True
        assert (await door.submit(shop.client)).status_code == 201
    # As recusas e os dois Pix. Os cartões barrados nem chegaram ao gateway.
    assert len(shop.gateway.attempts) == LIMIT + 2


@both_doors
async def test_cards_sent_at_the_same_time_do_not_slip_past_the_brake(shop: Shop, door: Door) -> None:
    """A recusa demora: contar só as que já voltaram deixaria passar tudo o que fosse enviado antes da primeira."""
    arrived, bank = asyncio.Event(), asyncio.Event()

    async def slow_bank(_order: Order) -> None:
        if len(shop.gateway.attempts) >= LIMIT:
            arrived.set()
        _ = await bank.wait()

    shop.gateway.before_charge = slow_bank
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        # Metade sai sempre pela lojinha: as vagas são as mesmas.
        sent = [
            group.create_task((SHOP, door)[turn % 2].submit(shop.client, payment=card_payment(DECLINED_CARD)))
            for turn in range(5 * LIMIT)
        ]
        _ = await arrived.wait()
        # O Pix não espera vaga.
        shop.gateway.before_charge = None
        assert (await submit(shop.client)).status_code == 201
        bank.set()
    codes = [task.result().status_code for task in sent]
    assert (codes.count(402), codes.count(429)) == (LIMIT, 4 * LIMIT)
    _ = assert_problem(await door.submit(shop.client, payment=card_payment()), 429, "rate-limited")


async def test_every_ending_of_a_charge_returns_its_place(shop: Shop) -> None:
    failures = [PaymentUnavailableError(), PaymentUnavailableError(charge_possible=True), PaymentAmbiguousError()]
    for turn in range(3 * LIMIT):
        failure = failures[turn % len(failures)]

        async def fail(_order: Order, failure: Exception = failure) -> None:
            raise failure

        shop.gateway.before_charge = fail
        assert (await submit(shop.client, payment=card_payment())).status_code in {201, 503}
    shop.gateway.before_charge = None
    assert (await submit(shop.client, payment=card_payment())).status_code == 201


@both_doors
async def test_the_pause_does_not_touch_orders_already_placed(shop: Shop, door: Door) -> None:
    accepted, declined = str(uuid4()), str(uuid4())
    first = await door.submit(shop.client, key=accepted, payment=card_payment())
    _ = await door.submit(shop.client, key=declined, payment=card_payment(DECLINED_CARD))
    await shop.decline_cards(LIMIT - 1)
    again = await door.submit(shop.client, key=accepted, payment=card_payment())
    assert again.status_code == 201
    assert order_id_of(again) == order_id_of(first)
    replay = await door.submit(shop.client, key=declined, payment=card_payment(DECLINED_CARD))
    _ = assert_problem(replay, 402, "payment-declined")


@both_doors
async def test_replays_of_a_declined_order_do_not_count(shop: Shop, door: Door) -> None:
    key = str(uuid4())
    for _ in range(LIMIT + 1):
        refused = await door.submit(shop.client, key=key, payment=card_payment(DECLINED_CARD))
        _ = assert_problem(refused, 402, "payment-declined")
    assert (await door.submit(shop.client, payment=card_payment())).status_code == 201


async def test_a_declined_pix_neither_counts_nor_talks_about_a_card(shop: Shop) -> None:
    async def refuse(_order: Order) -> None:
        message = "O banco não aceitou os dados do pagador."
        raise PaymentDeclinedError(message)

    shop.gateway.before_charge = refuse
    keys = [str(uuid4()) for _ in range(LIMIT)]
    for key in keys * 2:
        refused = assert_problem(await submit(shop.client, key=key), 402, "payment-declined")
        assert "cart" not in str(refused["detail"]).lower()
    shop.gateway.before_charge = None
    assert as_object(await submit(shop.client, payment=card_payment()))["status"] == "pending"


async def _pay_from(running: Production, address: str, *, door: Door = SHOP) -> int:
    answer = await running.client.post(
        door.path,
        json=door.payload(payment=card_payment()),
        headers={"Idempotency-Key": str(uuid4()), "CF-Connecting-IP": address},
    )
    return answer.status_code


@both_doors
@pytest.mark.parametrize("refusal", [errors("invalid_creditCard"), bank_refusal()], ids=["dados", "banco"])
async def test_many_addresses_share_the_same_brake(
    database_url: SecretStr, door: Door, refusal: httpx.Response
) -> None:
    async with running_production(database_url, rate_limit_card_declines=LIMIT) as running:
        running.network.answers["payments"] = refusal
        codes = [
            await _pay_from(running, f"2001:db8:{turn}::1", door=(SHOP, door)[turn % 2])
            for turn in range(1, 2 * LIMIT + 1)
        ]
        assert codes == [402] * LIMIT + [429] * LIMIT
        assert running.charges() == LIMIT


async def test_a_few_addresses_testing_many_cards_trip_the_brake(database_url: SecretStr) -> None:
    """Um teto de recusas por endereço deixaria estes três testarem cartões sem nunca acionar a pausa."""
    async with running_production(database_url, rate_limit_card_declines=12) as running:
        running.network.answers["payments"] = errors("invalid_creditCard")
        codes = [await _pay_from(running, f"198.51.100.{turn % 3 + 1}") for turn in range(15)]
        assert codes == [402] * 12 + [429] * 3
        assert running.charges() == 12


async def test_one_ipv6_customer_pauses_only_itself(database_url: SecretStr) -> None:
    """Um servidor alugado recebe 65 mil redes /64. Sozinho, ele não pode parar o cartão de todos os convidados."""
    async with running_production(database_url, rate_limit_card_declines=30, rate_limit_orders=10) as running:
        running.network.answers["payments"] = errors("invalid_creditCard")
        codes = [await _pay_from(running, f"2001:db8:1:{turn:x}::1") for turn in range(20)]
        assert codes == [402] * 10 + [429] * 10
        running.network.answers["payments"] = reply(200, {"id": "pay_ok"})
        assert await _pay_from(running, "2001:db8:2::1") == 201
        assert await _pay_from(running, "198.51.100.7") == 201


async def test_a_refused_payer_does_not_count_as_a_refused_card(database_url: SecretStr) -> None:
    async with running_production(database_url, rate_limit_card_declines=LIMIT) as running:
        running.network.answers["customers"] = errors("invalid_email")
        for turn in range(1, 2 * LIMIT + 1):
            assert await _pay_from(running, f"198.51.100.{turn}") == 402
        assert running.charges() == 0
        running.network.answers["customers"] = reply(200, {"id": "cus_1"})
        assert await _pay_from(running, "198.51.100.1") == 201


async def test_two_cards_count_as_two_in_serial_concurrent_and_releasing_flows(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities, caplog: pytest.LogCaptureFixture
) -> None:
    """Dois cartões ocupam 2 vagas em andamento e contam 2 recusas; liberar na saída devolve as 2 vagas."""
    gateway, clock = ScriptedGateway(capabilities), FakeClock()
    brake = SlidingWindowCardBrake(limit=4, window_seconds=WINDOW, clock=clock)
    world = build_world(database, catalog, gateway, card_brake=brake)
    transport = httpx.ASGITransport(app=world.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1) Sucessos e falhas de disponibilidade devolvem as 2 vagas ao terminar.
        async def unavailable(_order: Order) -> None:
            raise PaymentUnavailableError

        gateway.before_charge = unavailable
        for _ in range(4):
            _ = assert_problem(await submit(client, payment=two_cards_payment()), 503, "payment-unavailable")
        gateway.before_charge = None
        for _ in range(4):
            assert (await submit(client, payment=two_cards_payment())).status_code == 201

        # 2) Recusas em série: 2 pedidos com dois cartões (mesmo com só um recusado) somam 4 recusas e pausam.
        for _ in range(2):
            _ = assert_problem(
                await submit(client, payment=two_cards_payment(second=DECLINED_CARD)), 402, "payment-declined"
            )
        blocked = assert_problem(await submit(client, payment=card_payment()), 429, "rate-limited")
        assert blocked["not_charged"] is True
        assert [record.message for record in caplog.records].count("card_brake_tripped") == 1

        # 3) Depois da janela, uma rajada concorrente de two_cards deixa passar no máximo 4 // 2 = 2 ao gateway.
        clock.now += WINDOW
        gateway.attempts.clear()
        arrived, bank = asyncio.Event(), asyncio.Event()

        async def slow_bank(_order: Order) -> None:
            if len(gateway.attempts) >= 2:
                arrived.set()
            _ = await bank.wait()

        gateway.before_charge = slow_bank
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            sent = [
                group.create_task(submit(client, payment=two_cards_payment(second=DECLINED_CARD))) for _ in range(6)
            ]
            _ = await arrived.wait()
            bank.set()
        codes = [task.result().status_code for task in sent]
        assert (codes.count(402), codes.count(429)) == (2, 4)
        assert len(gateway.attempts) == 2
        _ = assert_problem(await submit(client, payment=two_cards_payment()), 429, "rate-limited")
