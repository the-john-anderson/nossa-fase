"""Anonimização em corrida com pagamentos, devoluções, e-mails e leituras, e o que sobra em cada tabela."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, override

import pytest
import time_machine

from app.domain.errors import EmailDeliveryError
from app.domain.models import (
    PAYMENT_EMAILS,
    EmailKind,
    EmailMessage,
    OrderOrigin,
    OrderStatus,
    OutboxEmail,
    PaymentEventKind,
)
from app.infra.db.mural import PostgresMuralRepository
from app.infra.db.outbox import PostgresEmailOutbox
from tests.adversarial.support import MailRecorder, ScriptedGateway, as_object, mail_worker, place, place_quadro
from tests.conftest import ADMIN_COOKIE, World, build_world
from tests.factories import (
    VALID_CPF,
    Json,
    PaymentEventFactory,
    card_payment,
    order_with,
    pix_automatic_payment,
    quadro_order_with,
    two_cards_payment,
)
from tests.postgres import dump, query

if TYPE_CHECKING:
    import httpx
    from pydantic import SecretStr

    from app.domain.models import Catalog, Order, OrderId, PaymentCapabilities
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

ADMIN: Final = ADMIN_COOKIE
BURST: Final = 16

NAME: Final = "Zenobia Quintaneiro"
EMAIL: Final = "canario@pagador-secreto.example"
PHONE: Final = "21977665544"
NICKNAME: Final = "Apelido Canario"
MESSAGE: Final = "Recado que so este convidado escreveu"
FRAME_NAME: Final = "Nome que iria para a parede"
COMMENT: Final = "Motivo que so este convidado contou"
PERSONAL: Final = (NAME, EMAIL, PHONE, NICKNAME, MESSAGE, FRAME_NAME, COMMENT)

PIX: Final[Json] = {"method": "pix"}

# Os dados de cada um são outros: a lojinha guarda apelido e recado, e o quadro, o nome para a parede.
both_origins: Final = pytest.mark.parametrize("origin", OrderOrigin)


async def _place(world: World, origin: OrderOrigin = OrderOrigin.SHOP, payment: Json = PIX) -> Order:
    payer = {"full_name": NAME, "cpf": VALID_CPF, "email": EMAIL, "phone": PHONE}
    if origin is OrderOrigin.QUADRO:
        return await place_quadro(world, quadro_order_with(payer=payer, frame_name=FRAME_NAME, payment=payment))
    return await place(world, order_with(payment, payer=payer, nickname=NICKNAME, message=MESSAGE))


async def _deliver(world: World, order: Order, kind: PaymentEventKind) -> OrderStatus | None:
    event = PaymentEventFactory.build(order_id=order.id, kind=kind, value=order.total)
    return await world.payment_events.handle(event)


async def _paid(world: World, origin: OrderOrigin = OrderOrigin.SHOP) -> Order:
    order = await _place(world, origin)
    assert await _deliver(world, order, PaymentEventKind.PAID) is OrderStatus.PAID
    return order


async def _erase(client: httpx.AsyncClient, order_id: OrderId) -> dict[str, object]:
    answer = await client.delete(f"/api/admin/orders/{order_id}/personal-data", headers=ADMIN)
    assert answer.status_code == 200, answer.text
    return as_object(answer)


async def _ask_refund(client: httpx.AsyncClient, order_id: OrderId) -> httpx.Response:
    ask = {"order_id": str(order_id), "email": EMAIL, "reason": "other", "comment": COMMENT}
    return await client.post("/api/refund-requests", json=ask)


def _leftovers(url: SecretStr) -> list[tuple[str, str]]:
    """Que dado pessoal ainda está em cada tabela, mesmo em uma coluna que nenhuma consulta do site lê."""
    return [(table, needle) for table, content in dump(url).items() for needle in PERSONAL if needle in content]


class _PausedAfterReading(PostgresEmailOutbox):
    """Segura o worker logo depois de ler a fila, antes de ele pegar a trava do pedido."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self.has_read: asyncio.Event = asyncio.Event()
        self.proceed: asyncio.Event = asyncio.Event()

    @override
    async def due_emails(self, *, now: datetime, limit: int) -> tuple[OutboxEmail, ...]:
        emails = await super().due_emails(now=now, limit=limit)
        self.has_read.set()
        _ = await self.proceed.wait()
        return emails


@both_origins
async def test_an_email_read_from_the_queue_before_the_erasure_never_leaves(
    world: World, database_url: SecretStr, origin: OrderOrigin
) -> None:
    order = await _paid(world, origin)
    mail, outbox = MailRecorder(), _PausedAfterReading(world.database)
    sending = asyncio.create_task(mail_worker(world, mail, outbox=outbox).process_due())
    _ = await outbox.has_read.wait()
    _ = await world.admin.anonymize(order.id)
    outbox.proceed.set()
    assert await sending == len(PAYMENT_EMAILS)
    assert mail.sent == []
    assert _leftovers(database_url) == []


@both_origins
@pytest.mark.parametrize("failure", [None, EmailDeliveryError("http_503", retryable=True)])
async def test_the_erasure_waits_for_the_email_that_is_already_leaving(
    world: World, origin: OrderOrigin, failure: EmailDeliveryError | None
) -> None:
    """O envio em andamento termina antes. Depois da resposta nada mais sai, nem a repetição de uma falha."""
    order = await _paid(world, origin)
    leaving, proceed = asyncio.Event(), asyncio.Event()

    async def linger(_message: EmailMessage) -> None:
        leaving.set()
        _ = await proceed.wait()
        if failure is not None:
            raise failure

    mail = MailRecorder(on_send=linger)
    worker = mail_worker(world, mail)
    sending = asyncio.create_task(worker.process_due())
    _ = await leaving.wait()
    erasing = asyncio.create_task(world.admin.anonymize(order.id))
    await asyncio.sleep(0.2)
    assert not erasing.done()
    proceed.set()
    assert (await erasing).anonymized_at is not None
    _ = await sending
    already_out = 0 if failure else 1
    assert len(mail.sent) == already_out
    with time_machine.travel(datetime.now(UTC) + timedelta(days=1), tick=False):
        assert await worker.process_due() == 0
    assert len(mail.sent) == already_out


@both_origins
@pytest.mark.parametrize("kind", [PaymentEventKind.PAID, PaymentEventKind.REFUNDED])
async def test_a_payment_event_racing_the_erasure_brings_nothing_back(
    world: World, database_url: SecretStr, origin: OrderOrigin, kind: PaymentEventKind
) -> None:
    for index in range(BURST):
        order = await _place(world, origin)
        assert await _deliver(world, order, PaymentEventKind.EXPIRED) is OrderStatus.EXPIRED
        if index % 2:
            _ = await asyncio.gather(world.admin.anonymize(order.id), _deliver(world, order, kind))
        else:
            _ = await asyncio.gather(_deliver(world, order, kind), world.admin.anonymize(order.id))
        stored = await world.orders.get(order.id)
        assert stored is not None
        assert stored.status.value == kind.value
        assert stored.anonymized_at is not None
        assert (stored.payer_name, stored.payer_email, stored.nickname, stored.message) == (None,) * 4
        assert stored.frame_name is None
        assert await world.orders.token_hashes(order.id) == ()
    assert _leftovers(database_url) == []
    assert await PostgresMuralRepository(world.database).admin_entries(before=None, limit=50) == ()
    mail = MailRecorder()
    _ = await mail_worker(world, mail).process_due()
    for message in mail.sent:
        assert message.kind is EmailKind.COUPLE_ALERT
        assert not [needle for needle in PERSONAL if needle in f"{message.subject}\n{message.text}\n{message.html}"]


async def test_a_refund_request_racing_the_erasure_leaves_no_comment(
    client: httpx.AsyncClient, world: World, database_url: SecretStr
) -> None:
    """Gravado logo depois da anonimização, o comentário ficaria para sempre: repeti-la não limpa o pedido de novo."""
    for index in range(BURST):
        order = await _paid(world)
        if index % 2:
            answer, _ = await asyncio.gather(_ask_refund(client, order.id), world.admin.anonymize(order.id))
        else:
            _, answer = await asyncio.gather(world.admin.anonymize(order.id), _ask_refund(client, order.id))
        assert answer.status_code in {200, 404}, answer.text
    assert _leftovers(database_url) == []


async def test_a_burst_of_erasures_is_a_single_one(
    client: httpx.AsyncClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    order = await _paid(world)
    with caplog.at_level(logging.INFO):
        answers = await asyncio.gather(*(_erase(client, order.id) for _ in range(BURST)))
    assert len({str(answer["anonymized_at"]) for answer in answers}) == 1
    assert [record.message for record in caplog.records].count("order_anonymized") == 1


async def test_the_site_keeps_working_during_the_erasure(
    client: httpx.AsyncClient, world: World, database_url: SecretStr
) -> None:
    """Visitas, compras e anonimizações correm juntas, e nenhuma falha por causa das outras."""
    orders = [await _paid(world, origin) for origin in OrderOrigin for _ in range(4)]
    assert {needle for _, needle in _leftovers(database_url)} == {*PERSONAL} - {COMMENT}

    async def visit() -> None:
        for _ in range(30):
            assert (await client.get("/api/mural")).status_code == 200

    async def buy() -> None:
        for _ in range(4):
            bought = await place(world)
            assert await _deliver(world, bought, PaymentEventKind.PAID) is OrderStatus.PAID

    _ = await asyncio.gather(visit(), buy(), visit(), *(_erase(client, order.id) for order in orders))
    assert _leftovers(database_url) == []
    assert (await client.get("/api/mural")).text.count("Tia do Pavê") == 4


@both_origins
async def test_a_gateway_answer_after_the_erasure_restores_nothing(
    database: Database, catalog: Catalog, capabilities: PaymentCapabilities, origin: OrderOrigin
) -> None:
    """O webhook pode chegar, e o pedido ser anonimizado, antes de o gateway responder à própria cobrança."""
    gateway = ScriptedGateway(capabilities)
    world = build_world(database, catalog, gateway)

    async def pay_and_erase(order: Order) -> None:
        assert await _deliver(world, order, PaymentEventKind.PAID) is OrderStatus.PAID
        _ = await world.admin.anonymize(order.id)

    gateway.before_charge = pay_and_erase
    order = await _place(world, origin)
    assert order.status is OrderStatus.PAID
    assert order.gateway_payment_id == gateway.charges[order.id].payment_id
    assert gateway.charges[order.id].pix is not None
    assert (order.pix, order.payer_name, order.message, order.frame_name) == (None,) * 4
    assert await world.orders.token_hashes(order.id) == ()


@pytest.mark.parametrize(
    ("origin", "payment"),
    [
        (OrderOrigin.SHOP, PIX),
        (OrderOrigin.SHOP, {"method": "boleto"}),
        (OrderOrigin.SHOP, card_payment()),
        (OrderOrigin.SHOP, two_cards_payment()),
        (OrderOrigin.SHOP, pix_automatic_payment()),
        (OrderOrigin.QUADRO, PIX),
        (OrderOrigin.QUADRO, card_payment()),
    ],
)
async def test_the_personal_data_lives_only_where_the_erasure_reaches(
    client: httpx.AsyncClient, world: World, database_url: SecretStr, origin: OrderOrigin, payment: Json
) -> None:
    """Uma cópia em qualquer outra tabela, como a dos avisos do Asaas, ficaria para trás sem ninguém ver."""
    order = await _place(world, origin, payment)
    await world.card_capture.process_due()
    await world.payment_events.simulate_confirmation(order.id)
    assert (await _ask_refund(client, order.id)).status_code == 200
    assert await mail_worker(world, MailRecorder()).process_due() > 0
    written = (FRAME_NAME,) if origin is OrderOrigin.QUADRO else (NICKNAME, MESSAGE)
    assert set(_leftovers(database_url)) == {
        *(("buyers", needle) for needle in (NAME, EMAIL, PHONE)),
        *(("orders", needle) for needle in (NAME, EMAIL, *written)),
        ("refund_requests", COMMENT),
    }
    _ = await _erase(client, order.id)
    assert _leftovers(database_url) == []


async def test_the_planner_statistics_never_hold_personal_data(
    client: httpx.AsyncClient, world: World, database_url: SecretStr
) -> None:
    """O ANALYZE do autovacuum copia amostras de cada coluna para um catálogo que a anonimização não alcança."""
    for origin, payment in [(OrderOrigin.SHOP, pix_automatic_payment()), (OrderOrigin.QUADRO, PIX)] * 3:
        order = await _place(world, origin, payment)
        await world.payment_events.simulate_confirmation(order.id)
        assert (await _ask_refund(client, order.id)).status_code == 200
    _ = query(database_url, "ANALYZE")
    samples = str(query(database_url, "SELECT to_jsonb(s) AS sample FROM pg_stats AS s WHERE schemaname = 'public'"))
    assert "pix_automatic" in samples
    assert [needle for needle in PERSONAL if needle in samples] == []
