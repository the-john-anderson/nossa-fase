"""Corridas contra um PostgreSQL de verdade, inclusive com dois processos simulados no mesmo banco.

O SQLite deixava escrever um por vez. Aqui as escritas correm juntas, e quem decide a partir do que leu precisa ter
travado o pedido antes.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, LiteralString
from uuid import uuid4

import httpx
import pytest

from app.domain.errors import StorageError
from app.domain.guests import (
    AgeBracket,
    CreateGuestFamily,
    CreateGuestMember,
    MemberRsvpInput,
    RsvpStatus,
    SubmitRsvp,
    UpdateGuestMember,
)
from app.domain.models import (
    PAYMENT_EMAILS,
    ChargeState,
    EmailKind,
    InstallmentStatus,
    OrderStatus,
    PaymentEventKind,
    PixAutoAuthStatus,
    RefundReason,
    RefundRequest,
    RefundState,
)
from app.infra.db.database import Database
from app.infra.db.guests import PostgresGuestRepository
from app.infra.db.order_rules import lock_order
from app.infra.db.rows import fetch_all
from tests.adversarial.support import (
    QUADRO,
    SHOP,
    Door,
    ScriptedGateway,
    as_object,
    both_doors,
    order_id_of,
    place,
    submit,
)
from tests.conftest import WEBHOOK_TOKEN, World, build_world
from tests.factories import (
    WITHOUT_MESSAGE,
    PaymentEventFactory,
    card_payment,
    order_with,
    pix_automatic_payment,
)
from tests.postgres import PostgresServer, query

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Coroutine

    from pydantic import SecretStr

    from app.domain.guests import GuestFamily
    from app.domain.models import Catalog, Order, PaymentCapabilities
    from app.infra.db.rows import Connection

pytestmark = pytest.mark.anyio

BURST = 32


@pytest.fixture
async def twins(
    database_url: SecretStr, catalog: Catalog, capabilities: PaymentCapabilities
) -> AsyncGenerator[tuple[World, World]]:
    """Dois backends com conexões próprias no mesmo banco e o mesmo gateway."""
    gateway = ScriptedGateway(capabilities)
    databases = [Database(database_url) for _ in range(2)]
    for database in databases:
        await database.open()
    first, second = (build_world(database, catalog, gateway) for database in databases)
    yield first, second
    for database in databases:
        await database.close()


async def _count(world: World, table: str) -> int:
    queries: dict[str, LiteralString] = {
        "orders": "SELECT count(*) AS n FROM orders",
        "email_outbox": "SELECT count(*) AS n FROM email_outbox",
        "mural_entries": "SELECT count(*) AS n FROM mural_entries",
        "webhook_events": "SELECT count(*) AS n FROM webhook_events",
        "order_lines": "SELECT count(*) AS n FROM order_lines",
    }
    async with world.database.connection() as connection:
        rows = await fetch_all(connection, queries[table], {})
    return int(str(rows[0]["n"]))


@both_doors
async def test_a_burst_of_the_same_webhook_pays_once(client: httpx.AsyncClient, world: World, door: Door) -> None:
    order = await door.place(world)
    body = PaymentEventFactory.build(order_id=order.id, value=order.total).model_dump_json()
    headers = {"asaas-access-token": WEBHOOK_TOKEN}
    responses = await asyncio.gather(
        *(client.post("/api/webhooks/asaas", content=body, headers=headers) for _ in range(BURST))
    )
    assert {response.status_code for response in responses} == {200}
    assert world.signals.notified == [order.id]
    assert await _count(world, "webhook_events") == 1
    assert await _count(world, "email_outbox") == len(PAYMENT_EMAILS)
    # O presente do quadro nunca vai para o mural.
    assert await _count(world, "mural_entries") == (1 if door is SHOP else 0)


@both_doors
async def test_different_events_for_one_payment_across_processes_pay_once(
    twins: tuple[World, World], door: Door
) -> None:
    order = await door.place(twins[0])
    results = await asyncio.gather(
        *(
            twins[index % 2].payment_events.handle(PaymentEventFactory.build(order_id=order.id, value=order.total))
            for index in range(BURST)
        )
    )
    assert [status for status in results if status is not None] == [OrderStatus.PAID]
    assert await _count(twins[1], "webhook_events") == BURST
    assert await _count(twins[1], "email_outbox") == len(PAYMENT_EMAILS)


async def test_payment_racing_a_refund_always_ends_refunded(twins: tuple[World, World]) -> None:
    order = await place(twins[0])
    events = [
        PaymentEventFactory.build(
            order_id=order.id, kind=PaymentEventKind.REFUNDED if index % 5 == 0 else PaymentEventKind.PAID
        )
        for index in range(BURST)
    ]
    _ = await asyncio.gather(*(twins[index % 2].payment_events.handle(event) for index, event in enumerate(events)))
    assert await twins[0].orders.get_status(order.id) is OrderStatus.REFUNDED
    assert await _count(twins[0], "mural_entries") == 0


async def _slow_bank(_order: Order) -> None:
    """Demora mais do que a rajada leva no banco de dados: quem não esperasse a cobrança sairia sem o código do Pix."""
    await asyncio.sleep(0.3)


@both_doors
async def test_a_burst_of_the_same_order_charges_once(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities, door: Door
) -> None:
    gateway = ScriptedGateway(capabilities, before_charge=_slow_bank)
    world = build_world(database, catalog, gateway)
    key = uuid4()
    orders = await asyncio.gather(*(door.place(world, key=key) for _ in range(BURST)))
    assert len({order.id for order in orders}) == 1
    assert all(order.pix is not None for order in orders)
    assert len(gateway.attempts) == 1
    assert await _count(world, "orders") == 1


@both_doors
async def test_many_taps_on_the_button_are_one_order(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities, door: Door
) -> None:
    gateway = ScriptedGateway(capabilities, before_charge=_slow_bank)
    world = build_world(database, catalog, gateway)
    key = str(uuid4())
    transport = httpx.ASGITransport(app=world.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        answers = await asyncio.gather(*(door.submit(client, key=key) for _ in range(BURST)))
    assert {answer.status_code for answer in answers} == {201}
    assert len({order_id_of(answer) for answer in answers}) == 1
    assert all(as_object(answer)["pix"] is not None for answer in answers)
    assert len(gateway.attempts) == 1
    assert await _count(world, "orders") == 1


@both_doors
async def test_the_same_order_across_processes_charges_once(twins: tuple[World, World], door: Door) -> None:
    gateway = twins[0].gateway
    assert isinstance(gateway, ScriptedGateway)
    gateway.before_charge = _slow_bank
    key = uuid4()
    orders = await asyncio.gather(*(door.place(twins[index % 2], key=key) for index in range(BURST)))
    assert len({order.id for order in orders}) == 1
    assert len(gateway.attempts) == 1
    stored = await twins[0].orders.get(orders[0].id)
    assert stored is not None
    assert stored.charge_state is ChargeState.CREATED
    assert stored.pix is not None


@pytest.mark.parametrize(
    ("door", "bodies"),
    [
        (SHOP, ({"nickname": "Convidado 0"}, {"nickname": "Convidado 1"})),
        # Preços diferentes: a cobrança sai pelo valor de um dos dois, e só uma vez.
        (SHOP, ({"immortal_tier": "gold"}, WITHOUT_MESSAGE)),
        (QUADRO, ({"frame_name": "Convidado 0"}, {"frame_name": "Convidado 1"})),
        (QUADRO, ({"amount": "50.00"}, {"amount": "900.00"})),
    ],
)
async def test_one_key_with_two_bodies_has_one_winner(
    client: httpx.AsyncClient, world: World, door: Door, bodies: tuple[dict[str, object], dict[str, object]]
) -> None:
    key = str(uuid4())
    responses = await asyncio.gather(*(door.submit(client, key=key, **bodies[index % 2]) for index in range(BURST)))
    assert sorted({response.status_code for response in responses}) == [201, 409]
    winners = [response for response in responses if response.status_code == 201]
    assert len({order_id_of(response) for response in winners}) == 1
    assert len({str(as_object(response)["total"]) for response in winners}) == 1
    assert len(world.gateway.charges) == 1


async def test_one_key_at_the_shop_and_at_the_quadro_has_one_winner(client: httpx.AsyncClient, world: World) -> None:
    key = str(uuid4())
    responses = await asyncio.gather(*((SHOP, QUADRO)[index % 2].submit(client, key=key) for index in range(BURST)))
    winners = [response for response in responses if response.status_code == 201]
    assert len(winners) == BURST // 2
    assert {response.status_code for response in responses} == {201, 409}
    assert len({(order_id_of(response), str(as_object(response)["origin"])) for response in winners}) == 1
    assert await _count(world, "orders") == 1
    assert len(world.gateway.charges) == 1


async def test_parallel_different_orders_do_not_mix(client: httpx.AsyncClient, world: World) -> None:
    responses = await asyncio.gather(
        *(
            submit(
                client,
                nickname=f"Convidado {index}",
                lines=[{"item_id": "sofa-soneca", "amount": f"{index + 10}.00"}],
                payment=card_payment(),
            )
            for index in range(BURST)
        )
    )
    for index, response in enumerate(responses):
        assert response.status_code == 201
        assert as_object(response)["total"] == f"{index + 11}.00"
        stored = await world.orders.get(order_id_of(response))
        assert stored is not None
        assert stored.nickname == f"Convidado {index}"
    assert await _count(world, "order_lines") == BURST


async def test_parallel_quadro_orders_do_not_mix(client: httpx.AsyncClient, world: World) -> None:
    """Um nome trocado aqui iria para a parede no lugar do de quem pagou."""
    responses = await asyncio.gather(
        *(
            QUADRO.submit(client, amount=f"{index + 10}.00", frame_name=f"Convidado {index}", payment=card_payment())
            for index in range(BURST)
        )
    )
    for index, response in enumerate(responses):
        assert response.status_code == 201
        shown = as_object(response)
        assert (shown["total"], shown["frame_name"]) == (f"{index + 10}.00", f"Convidado {index}")
        stored = await world.orders.get(order_id_of(response))
        assert stored is not None
        assert (stored.total, stored.frame_name) == (Decimal(index + 10), f"Convidado {index}")


@asynccontextmanager
async def _holding(world: World, order: Order) -> AsyncGenerator[Connection]:
    """Outra gravação do mesmo pedido, parada no meio: já travou e ainda não confirmou."""
    async with world.database.transaction() as connection:
        assert await lock_order(connection, order.id)
        yield connection


async def _start_and_block[T](work: Coroutine[object, object, T]) -> asyncio.Task[T]:
    """Põe a gravação para correr e confere que ela ficou na fila da trava, em vez de seguir com dados velhos."""
    task = asyncio.create_task(work)
    await asyncio.sleep(0.15)
    assert not task.done()
    return task


async def _change(connection: Connection, order: Order, statement: LiteralString) -> None:
    cursor = await connection.execute(statement, {"id": order.id, "at": datetime.now(UTC)})
    assert cursor.rowcount == 1


_PAY = "UPDATE orders SET status = 'paid', paid_at = %(at)s WHERE id = %(id)s"
_REFUND = "UPDATE orders SET status = 'refunded' WHERE id = %(id)s"
_ERASE = (
    "UPDATE orders SET anonymized_at = %(at)s, payer_name = NULL, payer_email = NULL, nickname = NULL, message = NULL, "
    "fingerprint = '', pix_qr_code = NULL, pix_copy_paste = NULL, pix_expires_at = NULL WHERE id = %(id)s"
)


async def _expired(world: World) -> Order:
    order = await place(world)
    event = PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.EXPIRED)
    assert await world.payment_events.handle(event) is OrderStatus.EXPIRED
    return order


async def _paid_in_installments(world: World) -> Order:
    order = await place(world, order_with(pix_automatic_payment(3)))
    await world.payment_events.simulate_confirmation(order.id)
    return order


async def test_the_cleanup_never_deletes_an_order_that_is_being_paid(world: World) -> None:
    """O pagamento atrasado chega no mesmo instante da faxina, que já tinha escolhido o pedido para apagar."""
    order = await _expired(world)
    later = datetime.now(UTC) + timedelta(days=31)
    async with _holding(world, order) as connection:
        await _change(connection, order, _PAY)
        assert await world.orders.delete_unpaid(created_before=later, limit=10) == 0
    assert await world.orders.get_status(order.id) is OrderStatus.PAID
    assert await world.orders.delete_unpaid(created_before=later, limit=10) == 0


async def test_an_erased_order_never_gets_a_new_credential(world: World) -> None:
    order = await _expired(world)
    async with _holding(world, order) as connection:
        await _change(connection, order, _ERASE)
        _ = await connection.execute("DELETE FROM order_tokens WHERE order_id = %(id)s", {"id": order.id})
        retrying = await _start_and_block(world.orders.add_token(order.id, "f" * 64))
    await retrying
    assert await world.orders.token_hashes(order.id) == ()


async def test_a_refund_is_not_opened_for_an_order_refunded_meanwhile(world: World) -> None:
    order = await place(world)
    assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID
    now = datetime.now(UTC)
    request = RefundRequest(state=RefundState.QUEUED, reason=RefundReason.OTHER, comment=None, requested_at=now)
    async with _holding(world, order) as connection:
        await _change(connection, order, _REFUND)
        asking = await _start_and_block(world.refunds.open(order.id, request))
    assert await asking is False
    assert await world.refunds.due(now=now, limit=10) == ()


async def test_a_refund_confirmed_meanwhile_is_not_handed_to_the_couple(world: World) -> None:
    order = await place(world)
    assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID
    now = datetime.now(UTC)
    request = RefundRequest(state=RefundState.QUEUED, reason=RefundReason.OTHER, comment=None, requested_at=now)
    assert await world.refunds.open(order.id, request)
    async with _holding(world, order) as connection:
        await _change(connection, order, _REFUND)
        giving_up = await _start_and_block(world.refunds.hand_over(order.id, at=now))
    assert await giving_up is False
    assert EmailKind.REFUND_FAILED not in {
        email.kind for email in await world.outbox.due_emails(now=now + timedelta(days=1), limit=50)
    }


async def test_a_notice_decides_with_what_the_previous_one_saved(world: World) -> None:
    """Dois avisos do mesmo pedido: o segundo só lê as parcelas depois que o primeiro confirmou a mudança dele."""
    order = await _paid_in_installments(world)
    ended = PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.PIX_AUTO_CANCELLED)
    async with _holding(world, order) as connection:
        _ = await connection.execute(
            "UPDATE pix_automatic_plans SET status = 'refused' WHERE order_id = %(id)s", {"id": order.id}
        )
        handling = await _start_and_block(world.payment_events.handle(ended))
    assert await handling is None
    stored = await world.orders.get(order.id)
    assert stored is not None
    assert stored.pix_automatic is not None
    # Com a leitura velha, o cancelamento passaria por cima da recusa.
    assert stored.pix_automatic.status is PixAutoAuthStatus.REFUSED


async def test_an_installment_cancelled_meanwhile_is_not_refused_again(world: World) -> None:
    order = await _paid_in_installments(world)
    before = len(await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(days=1), limit=50))
    async with _holding(world, order) as connection:
        _ = await connection.execute(
            "UPDATE pix_automatic_installments SET status = 'cancelled' WHERE order_id = %(id)s AND number = 2",
            {"id": order.id},
        )
        refusing = await _start_and_block(world.orders.refuse_installment(order.id, 2, at=datetime.now(UTC)))
    assert await refusing is False
    stored = await world.orders.get(order.id)
    assert stored is not None
    assert stored.pix_automatic is not None
    assert stored.pix_automatic.installments[1].status is InstallmentStatus.CANCELLED
    assert len(await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(days=1), limit=50)) == before


async def test_the_daily_cap_of_boleto_emails_holds_under_a_burst(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities
) -> None:
    world = build_world(database, catalog, ScriptedGateway(capabilities), boleto_emails_per_day=3)
    payers = [
        {"full_name": "Maria", "cpf": "52998224725", "email": f"maria{index}@example.com", "phone": "21999999999"}
        for index in range(12)
    ]
    _ = await asyncio.gather(*(place(world, order_with({"method": "boleto"}, payer=payer)) for payer in payers))
    assert await _count(world, "orders") == len(payers)
    assert await _count(world, "email_outbox") == 3


async def test_everything_at_once_on_a_few_orders_never_deadlocks(twins: tuple[World, World]) -> None:
    """Quem trava em ordens diferentes se bloqueia para sempre, e o PostgreSQL encerra um dos dois."""
    orders = [await _paid_in_installments(twins[0]) for _ in range(3)]
    now = datetime.now(UTC)

    async def stir(index: int) -> None:
        world, order = twins[index // 3 % 2], orders[index // 6 % 3]
        match index % 6:
            case 0:
                kind = PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED
                _ = await world.payment_events.handle(
                    PaymentEventFactory.build(order_id=order.id, kind=kind, installment_number=2)
                )
            case 1:
                await world.orders.mark_installment_created(order.id, 2, payment_id=f"pay_{index}")
            case 2:
                await world.orders.postpone_installment(order.id, 3, next_attempt_at=now)
            case 3:
                _ = await world.orders.cancel_pix_automatic_order(order.id, reason="TESTE", at=now)
            case 4:
                await world.orders.add_token(order.id, f"{index:064x}")
            case _:
                _ = await world.admin.anonymize(order.id)

    _ = await asyncio.gather(*(stir(index) for index in range(6 * BURST)))
    for order in orders:
        stored = await twins[1].orders.get(order.id)
        assert stored is not None
        assert stored.anonymized_at is not None
        assert stored.pix_automatic is not None
        assert stored.pix_automatic.status is PixAutoAuthStatus.CANCELLED
        assert stored.pix_automatic.customer_id is None
        assert await twins[0].orders.token_hashes(order.id) == ()


async def test_two_copies_of_the_site_starting_together_migrate_once(postgres: PostgresServer) -> None:
    with postgres.new_database(migrated=False) as url:
        databases = [Database(url) for _ in range(4)]
        _ = await asyncio.gather(*(database.open() for database in databases))
        assert [await database.is_ready() for database in databases] == [True] * 4
        assert query(url, "SELECT version FROM schema_migrations ORDER BY version") == [
            {"version": 1},
            {"version": 2},
            {"version": 3},
            {"version": 4},
            {"version": 5},
            {"version": 6},
        ]
        for database in databases:
            await database.close()


async def _abandoned_write(database: Database, started: asyncio.Event) -> None:
    async with database.transaction() as connection:
        _ = await connection.execute(
            "INSERT INTO webhook_events (event_id, type, received_at) VALUES ('a', 'b', %(at)s)",
            {"at": datetime.now(UTC)},
        )
        started.set()
        await asyncio.sleep(30)


async def test_a_long_read_sees_one_instant_and_hides_nothing_from_the_others(world: World) -> None:
    order = await place(world)
    async with world.database.connection() as reader:
        assert (await fetch_all(reader, "SELECT count(*) AS n FROM orders", {})) == [{"n": 1}]
        assert await world.payment_events.handle(PaymentEventFactory.build(order_id=order.id)) is OrderStatus.PAID
        # Esta leitura continua no instante em que começou; as novas já veem o pagamento.
        assert (await fetch_all(reader, "SELECT status FROM orders", {})) == [{"status": "pending"}]
        assert (await fetch_all(reader, "SELECT count(*) AS n FROM email_outbox", {})) == [{"n": 0}]
        assert await world.orders.get_status(order.id) is OrderStatus.PAID
        assert await _count(world, "email_outbox") == len(PAYMENT_EMAILS)


async def test_a_read_can_never_write(world: World) -> None:
    order = await place(world)
    with pytest.raises(StorageError, match="ReadOnlySqlTransaction"):
        async with world.database.connection() as reader:
            await _change(reader, order, _PAY)
    assert await world.orders.get_status(order.id) is OrderStatus.PENDING


async def test_a_cancelled_write_leaves_the_database_usable(world: World) -> None:
    started = asyncio.Event()
    task = asyncio.create_task(_abandoned_write(world.database, started))
    _ = await started.wait()
    _ = task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _count(world, "webhook_events") == 0
    order = await place(world)
    assert await world.orders.get_status(order.id) is OrderStatus.PENDING


async def _guest_family(world: World) -> GuestFamily:
    member = CreateGuestMember(full_name="Carlos", phone="21999990001", age_bracket=AgeBracket.ADULT, is_head=True)
    return await world.guests.create_family(CreateGuestFamily(label="Família Silva", members=(member,)))


def _edited(name: str, *, status: RsvpStatus = RsvpStatus.PENDING) -> UpdateGuestMember:
    return UpdateGuestMember(
        full_name=name, phone="21999990001", age_bracket=AgeBracket.ADULT, is_head=True, rsvp_status=status
    )


async def test_the_panel_locks_the_family_before_the_guest(world: World) -> None:
    """O RSVP trava a família e depois o membro. Se o painel segurasse o membro, um esperaria o outro para sempre."""
    family = await _guest_family(world)
    member_id = family.members[0].id
    async with world.database.transaction() as connection:
        _ = await connection.execute("SELECT 1 FROM guest_families WHERE id = %(id)s FOR UPDATE", {"id": family.id})
        editing = await _start_and_block(world.guests.update_member(member_id, _edited("Carlos Silva")))
        # NOWAIT falha na hora se o painel já tiver travado o membro.
        _ = await connection.execute(
            "SELECT 1 FROM guest_members WHERE id = %(id)s FOR UPDATE NOWAIT", {"id": member_id}
        )
    assert (await editing).full_name == "Carlos Silva"


async def test_editing_and_answering_together_never_deadlock(twins: tuple[World, World]) -> None:
    family = await _guest_family(twins[0])
    member_id = family.members[0].id
    active = (await twins[0].guests.list_rounds())[0]
    repository = PostgresGuestRepository(twins[1].database)
    answer = SubmitRsvp(responses=(MemberRsvpInput(member_id=member_id, rsvp_status=RsvpStatus.CONFIRMED),))
    for index in range(BURST):
        edited, outcome = await asyncio.gather(
            twins[0].guests.update_member(member_id, _edited(f"Carlos {index}", status=RsvpStatus.CONFIRMED)),
            repository.submit_rsvp(family.id, answer, active_round_id=active.id, at=datetime.now(UTC)),
        )
        assert edited.full_name == f"Carlos {index}"
        assert outcome is not None
