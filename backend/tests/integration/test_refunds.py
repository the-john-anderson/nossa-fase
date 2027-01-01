"""Pedido de devolução: quem pode pedir, o estorno automático do cartão e a fila do casal."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, LiteralString, override
from uuid import uuid4, uuid7

import pytest
import time_machine
from psycopg.errors import CheckViolation

from app.api.schemas import AdminRefundsView, RefundView
from app.application.refund_worker import CONFIRMATION_TTL, MAX_AGE, RefundWorker
from app.domain.errors import InvalidInputError, PaymentUnavailableError, RefundRefusedError, StorageError
from app.domain.models import (
    PAYMENT_EMAILS,
    EmailKind,
    ImmortalTier,
    Order,
    OrderId,
    OrderStatus,
    PaymentEventKind,
    RefundProgress,
    RefundReason,
    RefundState,
)
from app.domain.moderation import clean_comment
from app.infra.payments.mock import MockPaymentGateway
from tests.adversarial.production import running_production
from tests.adversarial.support import (
    MailRecorder,
    as_object,
    assert_problem,
    mail_worker,
    order_id_of,
    order_token_of,
    place,
)
from tests.conftest import ADMIN_ASSERTION, World, build_world, post_order
from tests.factories import CardPaymentFactory, PaymentEventFactory, PlaceOrderFactory, card_payment
from tests.fake_http import body_of, errors, reply
from tests.postgres import dump, query

if TYPE_CHECKING:
    import httpx
    from pydantic import SecretStr

    from app.domain.models import Catalog, PaymentCapabilities
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

ADMIN: Final = {"Cf-Access-Jwt-Assertion": ADMIN_ASSERTION}
URL: Final = "/api/refund-requests"
COMMENT: Final = "Digitei um zero a mais, desculpa!"


@dataclass
class ScriptedRefunds(MockPaymentGateway):
    """Gateway mock que falha conforme o roteiro antes de aceitar o estorno."""

    limits: PaymentCapabilities
    script: list[Exception] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__(self.limits)

    @override
    async def refund(self, order: Order) -> None:
        await super().refund(order)
        if self.script:
            raise self.script.pop(0)


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> ScriptedRefunds:
    return ScriptedRefunds(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: ScriptedRefunds) -> World:
    return build_world(database, catalog, gateway)


async def _deliver(world: World, order_id: OrderId, kind: PaymentEventKind) -> OrderStatus | None:
    order = await _stored(world, order_id)
    return await world.payment_events.handle(PaymentEventFactory.build(order_id=order_id, kind=kind, value=order.total))


async def _paid(world: World, *, card: bool = False) -> Order:
    command = PlaceOrderFactory.build()
    if card:
        command = command.model_copy(update={"payment": CardPaymentFactory.build()})
    order = await place(world, command)
    assert await _deliver(world, order.id, PaymentEventKind.PAID) is OrderStatus.PAID
    return order


async def _stored(world: World, order_id: OrderId) -> Order:
    order = await world.orders.get(order_id)
    assert order is not None
    return order


def _body(order_id: object, **changes: object) -> dict[str, object]:
    base = {"order_id": str(order_id), "email": "maria@example.com", "reason": "wrong_amount", "comment": COMMENT}
    return base | changes


async def _ask(client: httpx.AsyncClient, order_id: object, **changes: object) -> httpx.Response:
    return await client.post(URL, json=_body(order_id, **changes))


async def _refund_emails(world: World) -> list[EmailKind]:
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(days=10), limit=50)
    return sorted(email.kind for email in due if email.kind not in PAYMENT_EMAILS)


async def _progress(world: World, order_id: OrderId) -> RefundProgress | None:
    return (await _stored(world, order_id)).refund_progress


async def _board(client: httpx.AsyncClient) -> AdminRefundsView:
    response = await client.get("/api/admin/refunds", headers=ADMIN)
    assert response.status_code == 200, response.text
    return AdminRefundsView.model_validate_json(response.content)


async def _close(client: httpx.AsyncClient, order_id: object, *, closed: bool = True) -> httpx.Response:
    return await client.patch(f"/api/admin/refunds/{order_id}", json={"closed": closed}, headers=ADMIN)


# --- Quem pode pedir ----------------------------------------------------------------------------------------------


async def test_a_pix_request_waits_for_the_couple_and_completes_with_the_webhook(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds
) -> None:
    order = await _paid(world)
    answer = await _ask(client, order.id, email="MARIA@Example.com")
    assert answer.status_code == 200, answer.text
    assert answer.json()["method"] == "pix"
    assert answer.json()["refund"]["state"] == "awaiting_couple"
    # O site não toca no dinheiro do Pix, e o recado fica no mural enquanto não há estorno.
    assert await world.refund_worker.process_due() == 0
    assert gateway.refunds == []
    assert "Tia do Pavê" in (await client.get("/api/mural")).text
    assert await _refund_emails(world) == [EmailKind.REFUND_ALERT, EmailKind.REFUND_RECEIVED]
    assert (await client.get("/api/admin/summary", headers=ADMIN)).json()["open_refunds"] == 1

    # O casal pode demorar dias para autorizar.
    with time_machine.travel(datetime.now(UTC) + timedelta(days=9), tick=False):
        assert await _deliver(world, order.id, PaymentEventKind.REFUNDED) is OrderStatus.REFUNDED
    assert await _progress(world, order.id) is RefundProgress.DONE
    assert "Tia do Pavê" not in (await client.get("/api/mural")).text
    assert (await client.get("/api/admin/summary", headers=ADMIN)).json()["open_refunds"] == 0
    assert EmailKind.REFUND_DONE in await _refund_emails(world)
    board = await _board(client)
    assert (board.open, [listed.id for listed in board.finished]) == ((), [order.id])


async def test_the_guest_follows_the_refund_on_the_order_page(client: httpx.AsyncClient, world: World) -> None:
    placed = await post_order(client, str(uuid4()))
    order_id, cookie = order_id_of(placed), {"Cookie": f"order_token={order_token_of(placed)}"}
    assert placed.json()["refund"] is None
    _ = await _deliver(world, order_id, PaymentEventKind.PAID)
    _ = await _ask(client, order_id)
    seen = await client.get(f"/api/orders/{order_id}", headers=cookie)
    # Só a situação e a data: o motivo e o comentário não voltam.
    view = RefundView.build(await _stored(world, order_id))
    assert view is not None
    assert as_object(seen)["refund"] == view.model_dump(mode="json")
    assert set(RefundView.model_fields) == {"state", "requested_at"}
    assert COMMENT not in seen.text


async def test_wrong_code_and_wrong_email_get_the_same_answer(client: httpx.AsyncClient, world: World) -> None:
    order = await _paid(world)
    wrong_email = assert_problem(await _ask(client, order.id, email="outra@example.com"), 404, "not-found")
    wrong_code = assert_problem(await _ask(client, uuid7()), 404, "not-found")
    assert wrong_email["detail"] == wrong_code["detail"]
    assert (await _stored(world, order.id)).refund is None
    assert await _refund_emails(world) == []


@pytest.mark.parametrize(
    ("kinds", "detail"),
    [
        ((), "Não recebemos o pagamento"),
        ((PaymentEventKind.EXPIRED,), "Não recebemos o pagamento"),
        ((PaymentEventKind.PAID, PaymentEventKind.REFUNDED), "já foi devolvido"),
    ],
)
async def test_only_a_paid_order_can_be_refunded(
    client: httpx.AsyncClient, world: World, kinds: tuple[PaymentEventKind, ...], detail: str
) -> None:
    order = await place(world)
    for kind in kinds:
        _ = await _deliver(world, order.id, kind)
    problem = assert_problem(await _ask(client, order.id), 409, "refund-unavailable")
    assert detail in str(problem["detail"])


async def test_a_repeated_request_changes_nothing(client: httpx.AsyncClient, world: World) -> None:
    order = await _paid(world)
    answers = await asyncio.gather(*(_ask(client, order.id, reason=reason) for reason in RefundReason))
    assert {answer.status_code for answer in answers} == {200}
    assert len({answer.text for answer in answers}) == 1
    first = (await _stored(world, order.id)).refund
    _ = await _ask(client, order.id, reason="other", comment="Mudei de ideia")
    assert (await _stored(world, order.id)).refund == first
    assert await _refund_emails(world) == [EmailKind.REFUND_ALERT, EmailKind.REFUND_RECEIVED]


async def test_the_refund_or_the_erasure_may_win_the_race(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    refunded, erased = await _paid(world), await _paid(world)
    open_request = world.refunds.open

    async def late(order_id: OrderId, request: object) -> bool:
        del request
        if order_id == refunded.id:
            _ = await _deliver(world, order_id, PaymentEventKind.REFUNDED)
        else:
            _ = await world.admin.anonymize(order_id)
        stored = await _stored(world, erased.id)
        assert stored.refund is None
        return False

    assert open_request
    monkeypatch.setattr(world.refunds, "open", late)
    _ = assert_problem(await _ask(client, refunded.id), 409, "refund-unavailable")
    _ = assert_problem(await _ask(client, erased.id), 404, "not-found")


@pytest.mark.parametrize(
    "changes",
    [
        {"reason": "porque sim"},
        {"email": "sem-arroba"},
        {"order_id": "123"},
        {"comment": "a" * 501},
        {"comment": "a" * 2001},
        {"extra": 1},
    ],
)
async def test_invalid_requests_are_refused_without_an_echo(
    client: httpx.AsyncClient, world: World, changes: dict[str, object]
) -> None:
    order = await _paid(world)
    problem = assert_problem(await client.post(URL, json=_body(order.id) | changes), 422, "validation")
    assert problem["errors"]
    assert (await _stored(world, order.id)).refund is None


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("  oi\r\n\r\n\r\n\r\ntchau\t! ", "oi\n\ntchau !"),
        ("veja https://exemplo.com", "veja https://exemplo.com"),
        ("in\u200bvi\u202esível\x00", "invisível"),
        (" \n\u200b ", None),
    ],
)
def test_comments_are_cleaned_and_may_have_links(raw: str, clean: str | None) -> None:
    assert clean_comment(raw, max_length=500) == clean


def test_the_comment_limit_counts_the_clean_text() -> None:
    assert clean_comment(f" {'a' * 500}\u200b ", max_length=500) == "a" * 500
    with pytest.raises(InvalidInputError):
        _ = clean_comment("a" * 501, max_length=500)


# --- Estorno automático do cartão ---------------------------------------------------------------------------------


async def test_a_card_refund_needs_nobody(client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds) -> None:
    order = await _paid(world, card=True)
    wakes = world.signals.wakes
    answer = await _ask(client, order.id)
    assert (answer.json()["method"], answer.json()["refund"]["state"]) == ("credit_card", "in_progress")
    assert world.signals.wakes == wakes + 2
    assert await world.refund_worker.process_due() == 1
    assert await world.refund_worker.process_due() == 0
    assert gateway.refunds == [order.id]
    # Aceito não é devolvido: o pedido só muda com o webhook.
    assert (await _stored(world, order.id)).status is OrderStatus.PAID
    assert await _progress(world, order.id) is RefundProgress.IN_PROGRESS
    assert await _deliver(world, order.id, PaymentEventKind.REFUNDED) is OrderStatus.REFUNDED
    with time_machine.travel(datetime.now(UTC) + CONFIRMATION_TTL * 2, tick=False):
        assert await world.refund_worker.process_due() == 0
    assert await _refund_emails(world) == [EmailKind.REFUND_ALERT, EmailKind.REFUND_DONE, EmailKind.REFUND_RECEIVED]


async def test_a_refused_refund_goes_to_the_couple_with_a_warning(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds
) -> None:
    order = await _paid(world, card=True)
    gateway.script.append(RefundRefusedError("400 invalid_action"))
    _ = await _ask(client, order.id)
    assert await world.refund_worker.process_due() == 1
    assert await _progress(world, order.id) is RefundProgress.AWAITING_COUPLE
    assert EmailKind.REFUND_FAILED in await _refund_emails(world)
    assert await world.refund_worker.process_due() == 0
    assert gateway.refunds == [order.id]


async def test_an_outage_is_retried_and_only_then_goes_to_the_couple(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds
) -> None:
    order = await _paid(world, card=True)
    gateway.script += [PaymentUnavailableError(charge_possible=True)] * 1000
    _ = await _ask(client, order.id)
    start = datetime.now(UTC)
    now = start + timedelta(seconds=1)
    attempts = 0
    while await _progress(world, order.id) is RefundProgress.IN_PROGRESS:
        with time_machine.travel(now, tick=False):
            attempts += await world.refund_worker.process_due()
        now += timedelta(minutes=5)
    assert start + MAX_AGE <= now <= start + MAX_AGE + timedelta(hours=2)
    # Espaça as tentativas em vez de insistir a cada rodada.
    assert 20 < attempts < 40
    assert EmailKind.REFUND_FAILED in await _refund_emails(world)


async def test_an_outage_that_ends_delivers_the_refund(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds
) -> None:
    order = await _paid(world, card=True)
    gateway.script.append(PaymentUnavailableError(charge_possible=True))
    _ = await _ask(client, order.id)
    assert await world.refund_worker.process_due() == 1
    assert await world.refund_worker.process_due() == 0
    with time_machine.travel(datetime.now(UTC) + timedelta(minutes=2), tick=False):
        assert await world.refund_worker.process_due() == 1
    refund = (await _stored(world, order.id)).refund
    assert refund is not None
    assert refund.state is RefundState.REQUESTED


async def test_a_refund_never_confirmed_goes_to_the_couple(client: httpx.AsyncClient, world: World) -> None:
    order = await _paid(world, card=True)
    _ = await _ask(client, order.id)
    _ = await world.refund_worker.process_due()
    with time_machine.travel(datetime.now(UTC) + CONFIRMATION_TTL + timedelta(minutes=1), tick=False):
        assert await world.refund_worker.process_due() == 1
    assert await _progress(world, order.id) is RefundProgress.AWAITING_COUPLE
    assert EmailKind.REFUND_FAILED in await _refund_emails(world)


async def test_a_webhook_during_the_attempt_wins(world: World, client: httpx.AsyncClient) -> None:
    """O aviso de estorno chega enquanto o gateway ainda responde com erro: o casal não é incomodado."""
    order = await _paid(world, card=True)
    _ = await _ask(client, order.id)

    class RefundedMeanwhile(MockPaymentGateway):
        @override
        async def refund(self, order: Order) -> None:
            _ = await _deliver(world, order.id, PaymentEventKind.REFUNDED)
            reason = "already_refunded"
            raise RefundRefusedError(reason)

    worker = RefundWorker(
        orders=world.orders,
        refunds=world.refunds,
        gateway=RefundedMeanwhile(world.gateway.capabilities),
        email_worker=world.signals,
    )
    assert await worker.process_due() == 1
    assert await _progress(world, order.id) is RefundProgress.DONE
    assert EmailKind.REFUND_FAILED not in await _refund_emails(world)


async def test_the_worker_skips_what_changed_after_the_reading(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = await _paid(world, card=True)
    _ = await _ask(client, order.id)
    due = await world.refunds.due(now=datetime.now(UTC), limit=5)
    _ = await _deliver(world, order.id, PaymentEventKind.REFUNDED)

    async def stale(**_kwargs: object) -> object:
        return due

    monkeypatch.setattr(world.refunds, "due", stale)
    assert await world.refund_worker.process_due() == 1
    assert gateway.refunds == []


async def test_the_worker_survives_a_broken_database(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = asyncio.Queue[None]()

    async def broken(**_kwargs: object) -> object:
        await calls.put(None)
        raise StorageError

    monkeypatch.setattr(world.refunds, "due", broken)
    task = asyncio.create_task(world.refund_worker.run())
    async with asyncio.timeout(5):
        await calls.get()
        world.refund_worker.wake()
        await calls.get()
    _ = task.cancel()
    _ = await asyncio.wait([task])


async def test_the_worker_polls_even_when_nobody_wakes_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.application.refund_worker._POLL_SECONDS", 0.01)
    calls = asyncio.Queue[None]()

    async def nothing(**_kwargs: object) -> tuple[()]:
        await calls.put(None)
        return ()

    monkeypatch.setattr(world.refunds, "due", nothing)
    task = asyncio.create_task(world.refund_worker.run())
    async with asyncio.timeout(5):
        for _ in range(3):
            await calls.get()
    _ = task.cancel()
    _ = await asyncio.wait([task])


async def test_a_dispute_does_not_claim_that_the_couple_paid_back(world: World) -> None:
    order = await _paid(world, card=True)
    assert await _deliver(world, order.id, PaymentEventKind.DISPUTED) is OrderStatus.REFUNDED
    assert await _refund_emails(world) == []


# --- Painel -------------------------------------------------------------------------------------------------------


async def test_the_board_shows_the_oldest_first_with_what_the_couple_needs(
    client: httpx.AsyncClient, world: World
) -> None:
    second, first = await _paid(world), await _paid(world)
    now = datetime.now(UTC)
    for index, order in enumerate((first, second)):
        with time_machine.travel(now + timedelta(minutes=index), tick=False):
            _ = await _ask(client, order.id)
    board = await _board(client)
    assert [listed.id for listed in board.open] == [first.id, second.id]
    shown = board.open[0]
    assert shown.charge_ids == (f"pay_mock_{first.id.hex}",)
    assert shown.refund is not None
    assert (shown.refund.reason, shown.refund.comment) == (RefundReason.WRONG_AMOUNT, COMMENT)
    assert (await client.get("/api/admin/refunds")).status_code == 401
    assert (await client.patch(f"/api/admin/refunds/{first.id}", json={"closed": True})).status_code == 401


async def test_closing_without_a_refund_can_be_undone(client: httpx.AsyncClient, world: World) -> None:
    order = await _paid(world)
    _ = await _ask(client, order.id)
    for _ in range(2):
        closed = await _close(client, order.id)
        assert closed.status_code == 200, closed.text
        assert closed.json()["refund"]["state"] == "closed"
        assert closed.json()["refund"]["closed_at"]
    assert (await _board(client)).open == ()
    assert "Tia do Pavê" in (await client.get("/api/mural")).text
    reopened = await _close(client, order.id, closed=False)
    assert (reopened.json()["refund"]["state"], reopened.json()["refund"]["closed_at"]) == ("awaiting_couple", None)
    assert (await _board(client)).finished == ()
    # Encerrado por engano e estornado depois: vale o estorno.
    _ = await _close(client, order.id)
    _ = await _deliver(world, order.id, PaymentEventKind.REFUNDED)
    assert await _progress(world, order.id) is RefundProgress.DONE


async def test_what_is_with_the_gateway_cannot_be_closed(client: httpx.AsyncClient, world: World) -> None:
    order = await _paid(world, card=True)
    _ = assert_problem(await _close(client, order.id), 404, "not-found")
    _ = assert_problem(await _close(client, uuid7()), 404, "not-found")
    _ = await _ask(client, order.id)
    _ = assert_problem(await _close(client, order.id), 409, "refund-unavailable")
    _ = await world.refund_worker.process_due()
    _ = assert_problem(await _close(client, order.id), 409, "refund-unavailable")
    _ = await _deliver(world, order.id, PaymentEventKind.REFUNDED)
    _ = assert_problem(await _close(client, order.id), 409, "refund-unavailable")


# --- Dados pessoais -----------------------------------------------------------------------------------------------


async def test_the_erasure_takes_the_reason_and_the_comment_but_not_the_refund(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds, database_url: SecretStr
) -> None:
    order = await _paid(world, card=True)
    _ = await _ask(client, order.id)
    assert COMMENT in dump(database_url)["refund_requests"]
    erased = await world.admin.anonymize(order.id)
    assert erased.refund is not None
    assert (erased.refund.reason, erased.refund.comment) == (None, None)
    assert COMMENT not in str(dump(database_url))
    _ = assert_problem(await _ask(client, order.id), 404, "not-found")
    # O dinheiro volta do mesmo jeito, sem e-mail para quem não quer mais ser encontrado.
    assert await world.refund_worker.process_due() == 1
    assert gateway.refunds == [order.id]
    _ = await _deliver(world, order.id, PaymentEventKind.REFUNDED)
    assert await _refund_emails(world) == []


async def test_a_failure_after_the_erasure_warns_the_couple_without_a_name(
    client: httpx.AsyncClient, world: World, gateway: ScriptedRefunds
) -> None:
    order = await _paid(world, card=True)
    _ = await _ask(client, order.id)
    _ = await world.admin.anonymize(order.id)
    gateway.script.append(RefundRefusedError("400 unknown"))
    _ = await world.refund_worker.process_due()
    mail = MailRecorder()
    assert await mail_worker(world, mail).process_due() == 1
    (warning,) = mail.sent
    assert warning.kind is EmailKind.REFUND_FAILED
    for absent in ("Maria", COMMENT, "None", "Motivo"):
        assert absent not in warning.text


async def test_the_database_refuses_contradictions(
    client: httpx.AsyncClient, world: World, database_url: SecretStr
) -> None:
    order = await _paid(world)
    _ = await _ask(client, order.id)
    contradictions: dict[LiteralString, str] = {
        "UPDATE refund_requests SET state = 'closed'": "refund_requests_closed_check",
        "UPDATE refund_requests SET state = 'queued'": "refund_requests_queue_check",
        "UPDATE refund_requests SET state = 'done'": "refund_requests_state_check",
        "UPDATE refund_requests SET reason = 'x'": "refund_requests_reason_check",
        "UPDATE refund_requests SET attempts = -1": "refund_requests_attempts_check",
    }
    for change, constraint in contradictions.items():
        with pytest.raises(CheckViolation) as refused:
            _ = query(database_url, change)
        assert refused.value.diag.constraint_name == constraint


# --- Montado como em produção -------------------------------------------------------------------------------------


async def test_a_card_refund_in_production(database_url: SecretStr) -> None:
    async with running_production(database_url) as shop:
        placed = await shop.order(payment=card_payment(), immortal_tier=ImmortalTier.COMMON.value)
        order_id = order_id_of(placed)
        _ = await shop.webhook("PAYMENT_CONFIRMED", order_id)
        for _ in PAYMENT_EMAILS:
            _ = await shop.next_email()
        shop.network.answers["search"] = reply(200, {"data": [{"id": "pay_1", "status": "CONFIRMED"}]})
        answer = await shop.client.post(URL, json=_body(order_id))
        assert as_object(answer)["method"] == "credit_card"
        subjects = {str(body_of(await shop.next_email())["subject"]) for _ in range(2)}
        assert subjects == {"Recebemos o seu pedido de devolução", "Pedido de devolução: R$ 321,00"}
        async with asyncio.timeout(5):
            _ = await shop.network.refund_asked.wait()
        _ = await shop.webhook("PAYMENT_REFUNDED", order_id)
        done = body_of(await shop.next_email())
        assert done["to"] == ["maria@example.com"]
        assert "R$ 321,00 foi devolvido" in str(done["text"])
        assert "fatura" in str(done["text"])
        assert len(shop.network.sent("refund")) == 1


async def test_a_refused_card_refund_in_production(database_url: SecretStr) -> None:
    async with running_production(database_url) as shop:
        order_id = order_id_of(await shop.order(payment=card_payment()))
        _ = await shop.webhook("PAYMENT_CONFIRMED", order_id)
        shop.network.answers["search"] = reply(200, {"data": [{"id": "pay_1", "status": "CONFIRMED"}]})
        shop.network.answers["refund"] = errors("invalid_action")
        _ = await shop.client.post(URL, json=_body(order_id))
        subjects = [str(body_of(await shop.next_email())["subject"]) for _ in range(5)]
        assert "O estorno precisa de vocês: R$ 321,00" in subjects


async def test_requests_have_a_strict_limit_per_ip(database_url: SecretStr) -> None:
    async with running_production(database_url, rate_limit_refunds=2) as shop:
        codes = [(await shop.client.post(URL, json=_body(uuid7()))).status_code for _ in range(3)]
        assert codes == [404, 404, 429]
        # O limite de um não gasta o do outro.
        assert (await shop.order()).status_code == 201
