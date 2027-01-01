"""Base de compradores: criação em toda tentativa, acompanhamento de status, busca, edição, exclusão e anonimização."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import pytest
import time_machine

from app.api.schemas import AdminBuyersView, BuyerView
from app.domain.models import OrderStatus, PaymentEventKind
from tests.adversarial.support import assert_problem, order_id_of, place, submit
from tests.conftest import ADMIN_COOKIE, PLANNER_COOKIE, World
from tests.factories import VALID_CPF, VALID_PHONE, PaymentEventFactory, order_with

if TYPE_CHECKING:
    import httpx

pytestmark = pytest.mark.anyio

ADMIN: Final = ADMIN_COOKIE


def _payer(name: str, email: str, phone: str = VALID_PHONE) -> dict[str, str]:
    return {"full_name": name, "cpf": VALID_CPF, "email": email, "phone": phone}


async def _list(client: httpx.AsyncClient, **params: str | int) -> AdminBuyersView:
    response = await client.get("/api/admin/buyers", params=params, headers=ADMIN)
    assert response.status_code == 200, response.text
    return AdminBuyersView.model_validate_json(response.content)


async def test_checkout_records_buyer_and_idempotent_replay_does_not_double_count(
    client: httpx.AsyncClient, world: World
) -> None:
    key = str(uuid4())
    payer = _payer("João da Silva", "Joao@Example.com", "21988887777")
    first = await submit(client, key=key, payer=payer)
    assert first.status_code == 201
    replay = await submit(client, key=key, payer=payer)
    assert replay.status_code == 201

    page = await _list(client)
    (buyer,) = page.buyers
    assert (buyer.email, buyer.full_name, buyer.phone) == ("joao@example.com", "João da Silva", "21988887777")
    assert (buyer.has_paid_order, buyer.orders_count, buyer.last_order_status) == (False, 1, OrderStatus.PENDING)
    assert page.next_before is None

    # Confirmação marca como pago e um segundo pedido pendente mantém `has_paid_order = True`.
    order_id = order_id_of(first)
    assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order_id)) is OrderStatus.PAID
    after_pay = (await _list(client)).buyers[0]
    assert (after_pay.has_paid_order, after_pay.last_order_status) == (True, OrderStatus.PAID)

    second = await submit(client, payer=_payer("João Silva Atualizado", "joao@example.com", "11977776666"))
    assert second.status_code == 201
    updated = (await _list(client)).buyers[0]
    assert (updated.full_name, updated.phone) == ("João Silva Atualizado", "11977776666")
    assert (updated.has_paid_order, updated.orders_count, updated.last_order_status) == (
        True,
        2,
        OrderStatus.PENDING,
    )
    # Evento tardio no pedido anterior não derruba o status do pedido mais recente.
    _ = await world.payment_events.handle(PaymentEventFactory.build(order_id=order_id, kind=PaymentEventKind.REFUNDED))
    still_latest = (await _list(client)).buyers[0]
    assert (still_latest.has_paid_order, still_latest.last_order_status) == (True, OrderStatus.PENDING)


async def test_search_status_filter_and_keyset_pagination(client: httpx.AsyncClient, world: World) -> None:
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    entries = (
        ("João Ávila", "joao@example.com", "21911112222", True),
        ("Maria Conceição", "maria@example.com", "11933334444", False),
        ("Pedro Nunes", "pedro@example.com", "31955556666", True),
    )
    for index, (name, email, phone, pay) in enumerate(entries):
        with time_machine.travel(start + timedelta(minutes=index), tick=False):
            order = await place(world, order_with({"method": "pix"}, payer=_payer(name, email, phone)))
            if pay:
                assert (
                    await world.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID
                )

    # Ordem do mais recente para o mais antigo, paginando com cursor.
    page_1 = await _list(client, limit=2)
    assert [buyer.email for buyer in page_1.buyers] == ["pedro@example.com", "maria@example.com"]
    assert page_1.next_before is not None
    page_2 = await _list(client, limit=2, before=page_1.next_before)
    assert [buyer.email for buyer in page_2.buyers] == ["joao@example.com"]
    assert page_2.next_before is None

    # Filtros por status de pagamento.
    paid = await _list(client, status="paid")
    unpaid = await _list(client, status="unpaid")
    assert [buyer.email for buyer in paid.buyers] == ["pedro@example.com", "joao@example.com"]
    assert [buyer.email for buyer in unpaid.buyers] == ["maria@example.com"]

    # Busca sem acento, por e-mail e por telefone formatado.
    assert [buyer.email for buyer in (await _list(client, q="joao avila")).buyers] == ["joao@example.com"]
    assert [buyer.email for buyer in (await _list(client, q="conceicao")).buyers] == ["maria@example.com"]
    assert [buyer.email for buyer in (await _list(client, q="(11) 93333-4444")).buyers] == ["maria@example.com"]
    assert [buyer.email for buyer in (await _list(client, q="pedro@")).buyers] == ["pedro@example.com"]
    assert [buyer.email for buyer in (await _list(client, q="   ")).buyers] == [
        "pedro@example.com",
        "maria@example.com",
        "joao@example.com",
    ]


async def test_search_by_email_or_name_with_digits_does_not_match_phones(
    client: httpx.AsyncClient, world: World
) -> None:
    for name, email, phone in (
        ("João Segundo", "joao2@example.com", "31955556666"),
        ("Maria Conceição", "maria@example.com", "21922222222"),
    ):
        _ = await place(world, order_with({"method": "pix"}, payer=_payer(name, email, phone)))

    assert [buyer.email for buyer in (await _list(client, q="joao2@example.com")).buyers] == ["joao2@example.com"]
    assert [buyer.email for buyer in (await _list(client, q="joao2")).buyers] == ["joao2@example.com"]
    # Só com cara de telefone, inteiro ou em parte, é que a busca olha o número.
    for query in ("(21) 92222-2222", "21 92222.2222", "9222"):
        assert [buyer.email for buyer in (await _list(client, q=query)).buyers] == ["maria@example.com"]


async def test_update_delete_and_rbac(client: httpx.AsyncClient, world: World) -> None:
    _ = await place(world)
    (buyer,) = (await _list(client)).buyers

    edited = await client.patch(
        f"/api/admin/buyers/{buyer.id}",
        json={"full_name": "Maria Clara da Silva", "phone": "11987654321"},
        headers=ADMIN,
    )
    assert edited.status_code == 200, edited.text
    view = BuyerView.model_validate_json(edited.content)
    assert (view.full_name, view.phone) == ("Maria Clara da Silva", "11987654321")

    _ = assert_problem(
        await client.patch(f"/api/admin/buyers/{buyer.id}", json={"full_name": "Maria", "phone": "123"}, headers=ADMIN),
        422,
        "validation",
    )
    _ = assert_problem(
        await client.patch(
            f"/api/admin/buyers/{uuid4()}", json={"full_name": "Maria", "phone": VALID_PHONE}, headers=ADMIN
        ),
        404,
        "not-found",
    )
    _ = assert_problem(await client.get("/api/admin/buyers", headers=PLANNER_COOKIE), 403, "forbidden")

    assert (await client.delete(f"/api/admin/buyers/{buyer.id}", headers=ADMIN)).status_code == 204
    _ = assert_problem(await client.delete(f"/api/admin/buyers/{buyer.id}", headers=ADMIN), 404, "not-found")
    assert (await _list(client)).buyers == ()


async def test_anonymizing_keeps_buyer_while_another_order_remains_identified(
    client: httpx.AsyncClient, world: World
) -> None:
    first = await place(world)
    second = await place(world)
    for order in (first, second):
        assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID

    assert (await client.delete(f"/api/admin/orders/{first.id}/personal-data", headers=ADMIN)).status_code == 200
    assert len((await _list(client)).buyers) == 1

    assert (await client.delete(f"/api/admin/orders/{second.id}/personal-data", headers=ADMIN)).status_code == 200
    assert (await _list(client)).buyers == ()


async def test_concurrent_orders_from_the_same_email_update_buyer_without_deadlock(
    client: httpx.AsyncClient, world: World
) -> None:
    payer = _payer("Convidado Concorrente", "concorrente@example.com")
    orders = await asyncio.gather(*(place(world, order_with({"method": "pix"}, payer=payer)) for _ in range(12)))
    assert len(orders) == 12
    (buyer,) = (await _list(client)).buyers
    assert buyer.orders_count == 12
