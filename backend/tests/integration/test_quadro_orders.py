"""O presente do Quadro dos Apoiadores pela API: a cobrança da lojinha, sem itens, sem recado e com o nome à parte."""

import asyncio
from decimal import Decimal
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import pytest

from app.domain.errors import PaymentUnavailableError
from app.domain.models import PRIVACY_VERSION, ChargeState, ImmortalTier, OrderOrigin, OrderStatus
from app.infra.db.rows import fetch_all
from tests.adversarial.support import ScriptedGateway, as_object, assert_problem, order_id_of, submit
from tests.conftest import World, build_world
from tests.factories import (
    DECLINED_CARD,
    WITHOUT_MESSAGE,
    Json,
    card_payment,
    pix_payload,
    quadro_payload,
    two_cards_payment,
)

if TYPE_CHECKING:
    import httpx

    from app.domain.models import Catalog, Order, PaymentCapabilities
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

SHOP: Final = "/api/orders"
QUADRO: Final = "/api/orders/quadro"
# O mesmo valor e o mesmo pagador nas duas páginas: só a página muda.
BODIES: Final[dict[str, Json]] = {
    SHOP: pix_payload(lines=[{"item_id": "sofa-soneca", "amount": "150.00"}]) | WITHOUT_MESSAGE,
    QUADRO: quadro_payload(),
}


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> ScriptedGateway:
    return ScriptedGateway(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: ScriptedGateway) -> World:
    """O mundo de sempre, com o gateway que conta as tentativas: o outro só guarda a última cobrança de cada pedido."""
    return build_world(database, catalog, gateway)


async def _give(client: httpx.AsyncClient, key: str | None = None, /, **changes: object) -> httpx.Response:
    headers = {"Idempotency-Key": key or str(uuid4())}
    return await client.post(QUADRO, json=quadro_payload(**changes), headers=headers)


async def _stored(world: World, created: httpx.Response) -> Order:
    order = await world.orders.get(order_id_of(created))
    assert order is not None
    return order


@pytest.mark.parametrize(
    ("payment", "installments"), [({"method": "pix"}, 1), (card_payment(), 1), (card_payment(installments=3), 3)]
)
async def test_a_gift_is_an_order_without_items_or_message(
    client: httpx.AsyncClient, world: World, gateway: ScriptedGateway, payment: Json, installments: int
) -> None:
    created = await _give(client, payment=payment, frame_name="  Tio Carlos\ne Tia\u200b  Ana ")
    assert created.status_code == 201, created.text
    body = as_object(created)
    assert (body["origin"], body["frame_name"], body["status"]) == ("quadro", "Tio Carlos e Tia Ana", "pending")
    assert (body["total"], body["gifts_total"], body["immortal_total"]) == ("150.00", "150.00", "0.00")
    assert (body["lines"], body["immortal_tier"]) == ([], "none")
    assert (body["method"], body["installments"]) == (payment["method"], installments)
    assert (body["pix"] is not None) is (payment["method"] == "pix")

    stored = await _stored(world, created)
    assert (stored.origin, stored.frame_name) == (OrderOrigin.QUADRO, "Tio Carlos e Tia Ana")
    assert (stored.total, stored.installments) == (Decimal("150.00"), installments)
    assert (stored.immortal_tier, stored.message, stored.nickname) == (ImmortalTier.NONE, None, None)
    assert (stored.payer_name, stored.payer_email) == ("Maria da Silva", "maria@example.com")
    assert stored.privacy_version == PRIVACY_VERSION
    assert stored.privacy_accepted_at is not None
    assert gateway.attempts == [stored.id]


@pytest.mark.parametrize("payment", [{"method": "pix"}, card_payment(installments=3)])
async def test_only_the_cookie_follows_the_gift(client: httpx.AsyncClient, payment: Json) -> None:
    created = await _give(client, payment=payment)
    path = f"{SHOP}/{order_id_of(created)}"
    attributes = created.headers["set-cookie"].split("; ")
    assert {"HttpOnly", "SameSite=strict", f"Path={path}", "Max-Age=604800"} <= set(attributes)
    followed = await client.get(path)
    assert followed.json() == created.json()
    client.cookies.clear()
    for headers in ({}, {"Cookie": "order_token=errado"}):
        _ = assert_problem(await client.get(path, headers=headers), 404, "not-found")


@pytest.mark.parametrize("name", [{}, *({"frame_name": blank} for blank in (None, "", "   ", "\n\u200b"))])
async def test_a_blank_name_stays_absent(client: httpx.AsyncClient, world: World, name: Json) -> None:
    """O nome de quem pagou nunca entra no lugar: quem decide o que escrever na parede é o casal."""
    unnamed = {field: value for field, value in quadro_payload().items() if field != "frame_name"}
    created = await client.post(QUADRO, json=unnamed | name, headers={"Idempotency-Key": str(uuid4())})
    assert created.status_code == 201, created.text
    assert as_object(created)["frame_name"] is None
    assert "Maria" not in created.text
    async with world.database.connection() as connection:
        rows = await fetch_all(connection, "SELECT origin, frame_name FROM orders", {})
    assert rows == [{"origin": "quadro", "frame_name": None}]


async def test_the_name_does_not_go_through_the_mural_filter(client: httpx.AsyncClient) -> None:
    name = "<b>Tio Carlos</b> tiocarlos.com.br 👨‍👩‍👧"
    _ = assert_problem(await submit(client, nickname=name[:40]), 422, "message-rejected")
    assert as_object(await _give(client, frame_name=name))["frame_name"] == name


@pytest.mark.parametrize("payment", [{"method": "pix"}, card_payment(installments=3)])
async def test_same_key_never_charges_twice(client: httpx.AsyncClient, gateway: ScriptedGateway, payment: Json) -> None:
    """Quem chega no meio da cobrança espera por ela: todos recebem o mesmo pedido, já com o código Pix."""

    async def linger(_order: Order) -> None:
        await asyncio.sleep(0.02)

    gateway.before_charge = linger
    key = str(uuid4())
    burst = await asyncio.gather(*(_give(client, key, payment=payment) for _ in range(8)))
    later = await _give(client, key, payment=payment)
    assert {response.status_code for response in (*burst, later)} == {201}
    assert [as_object(response) for response in burst] == [as_object(later)] * 8
    assert (as_object(later)["pix"] is not None) is (payment["method"] == "pix")
    assert gateway.attempts == [order_id_of(later)]


@pytest.mark.parametrize(
    "changes",
    [
        {"amount": "150.01"},
        {"frame_name": "Tia Ana"},
        {"frame_name": None},
        {"payment": {"method": "pix"}},
        {"payment": card_payment(installments=2)},
        {"payment": card_payment("5555555555554444")},
        {
            "payer": {
                "full_name": "Outra Pessoa",
                "cpf": "52998224725",
                "email": "maria@example.com",
                "phone": "11999999999",
            }
        },
    ],
)
async def test_same_key_for_another_gift_is_a_conflict(
    client: httpx.AsyncClient, gateway: ScriptedGateway, changes: Json
) -> None:
    key, original = str(uuid4()), {"payment": card_payment()}
    created = await _give(client, key, **original)
    _ = assert_problem(await _give(client, key, **original | changes), 409, "idempotency-conflict")
    # O primeiro presente segue de pé, e é ele que a chave devolve.
    repeated = await _give(client, key, **original)
    assert as_object(repeated) == as_object(created)
    assert gateway.attempts == [order_id_of(created)]


@pytest.mark.parametrize(("first", "second"), [(SHOP, QUADRO), (QUADRO, SHOP)])
async def test_a_key_serves_a_single_page(
    client: httpx.AsyncClient, gateway: ScriptedGateway, first: str, second: str
) -> None:
    key = {"Idempotency-Key": str(uuid4())}
    created = await client.post(first, json=BODIES[first], headers=key)
    assert as_object(created)["total"] == "150.00"
    _ = assert_problem(await client.post(second, json=BODIES[second], headers=key), 409, "idempotency-conflict")
    assert gateway.attempts == [order_id_of(created)]


async def test_a_declined_card_is_not_charged(
    client: httpx.AsyncClient, world: World, gateway: ScriptedGateway
) -> None:
    key = str(uuid4())
    for _ in range(2):
        _ = assert_problem(await _give(client, key, payment=card_payment(DECLINED_CARD)), 402, "payment-declined")
    (order_id,) = gateway.attempts
    order = await world.orders.get(order_id)
    assert order is not None
    assert (order.status, order.charge_state) == (OrderStatus.DECLINED, ChargeState.NOT_CHARGED)
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    ("failure", "charges"), [(PaymentUnavailableError(), 2), (PaymentUnavailableError(charge_possible=True), 1)]
)
async def test_an_unavailable_gateway_is_charged_again_only_when_safe(
    client: httpx.AsyncClient, gateway: ScriptedGateway, failure: PaymentUnavailableError, charges: int
) -> None:
    async def fail(_order: Order) -> None:
        raise failure

    gateway.before_charge = fail
    key = str(uuid4())
    problem = assert_problem(await _give(client, key), 503, "payment-unavailable")
    assert problem.get("not_charged") is (None if failure.charge_possible else True)
    gateway.before_charge = None
    assert (await _give(client, key)).status_code == 201
    assert len(gateway.attempts) == charges


async def test_outdated_terms_never_charge(
    client: httpx.AsyncClient, gateway: ScriptedGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = assert_problem(await _give(client, privacy_version="2020-01-01"), 422, "privacy-outdated")
    assert refused["not_charged"] is True
    assert gateway.attempts == []

    # Um presente que já pode ter sido cobrado volta mesmo assim: recusá-lo levaria a pessoa a pagar de novo.
    key = str(uuid4())
    created = await _give(client, key)
    monkeypatch.setattr("app.application.checkout.PRIVACY_VERSION", "2099-01-01")
    assert as_object(await _give(client, key)) == as_object(created)
    assert gateway.attempts == [order_id_of(created)]


@pytest.mark.parametrize(
    ("changes", "slug"),
    [
        ({"amount": "4.99"}, "below-floor"),
        ({"amount": "0.00"}, "below-floor"),
        ({"amount": "50000.01"}, "above-limit"),
        ({"amount": 150}, "validation"),
        ({"amount": "-150.00"}, "validation"),
        ({"amount": "150,00"}, "validation"),
        ({"frame_name": "a" * 61}, "validation"),
        ({"message": "Felicidades!"}, "validation"),
        ({"lines": [{"item_id": "sofa-soneca", "amount": "150.00"}]}, "validation"),
        ({"payment": {"method": "boleto"}}, "validation"),
        ({"payment": two_cards_payment(amounts=("100.00", "50.00"))}, "validation"),
        ({"payment": card_payment("378282246310005", installments=13)}, "installments-invalid"),
        ({"payment": card_payment(installments=2), "amount": "9.99"}, "installments-invalid"),
    ],
)
async def test_refused_gifts_leave_nothing_behind(
    client: httpx.AsyncClient, world: World, gateway: ScriptedGateway, changes: Json, slug: str
) -> None:
    _ = assert_problem(await _give(client, **changes), 422, slug)
    assert gateway.attempts == []
    async with world.database.connection() as connection:
        assert await fetch_all(connection, "SELECT id FROM orders", {}) == []


@pytest.mark.parametrize("amount", ["5.00", "50000.00"])
async def test_the_amount_limits_are_inclusive(client: httpx.AsyncClient, amount: str) -> None:
    created = await _give(client, amount=amount)
    assert created.status_code == 201, created.text
    assert as_object(created)["total"] == amount


@pytest.mark.parametrize(
    ("changes", "field", "message"),
    [
        ({"frame_name": "a" * 61}, "frame_name", "Use no máximo 60 caracteres."),
        ({"amount": 150}, "amount", 'Use um valor em texto com 2 casas decimais, como "50.00".'),
        ({"payment": {"method": "boleto"}}, "payment", "Opção inválida."),
    ],
)
async def test_the_refusal_points_to_the_field(
    client: httpx.AsyncClient, changes: Json, field: str, message: str
) -> None:
    problem = assert_problem(await _give(client, **changes), 422, "validation")
    assert problem["errors"] == [{"field": field, "message": message}]


async def test_the_gift_needs_a_key(client: httpx.AsyncClient, gateway: ScriptedGateway) -> None:
    for headers in ({}, {"Idempotency-Key": "nao-e-uuid"}):
        refused = await client.post(QUADRO, json=quadro_payload(), headers=headers)
        _ = assert_problem(refused, 400, "idempotency-key-missing")
    assert gateway.attempts == []


async def test_a_shop_order_does_not_belong_to_the_quadro(client: httpx.AsyncClient, world: World) -> None:
    created = await submit(client)
    body = as_object(created)
    assert (body["origin"], body["frame_name"]) == ("shop", None)
    assert as_object(await client.get(f"{SHOP}/{order_id_of(created)}")) == body
    assert (await _stored(world, created)).origin is OrderOrigin.SHOP


@pytest.mark.parametrize("payment", [{"method": "pix"}, card_payment(installments=3)])
async def test_the_simulated_payment_confirms_the_gift(client: httpx.AsyncClient, payment: Json) -> None:
    created = await _give(client, payment=payment)
    order_id = order_id_of(created)
    assert (await client.post(f"/api/dev/orders/{order_id}/confirm")).status_code == 204
    paid = as_object(await client.get(f"{SHOP}/{order_id}"))
    assert paid["paid_at"] is not None
    assert paid == as_object(created) | {"status": "paid", "paid_at": paid["paid_at"], "pix": None}
