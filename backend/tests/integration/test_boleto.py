"""Boleto: a linha digitável existe só enquanto falta pagar, e o convidado a recebe por e-mail uma vez."""

import asyncio
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, override
from uuid import uuid4

import pytest
import time_machine

from app.api.schemas import OrderView
from app.domain.errors import PaymentAmbiguousError
from app.domain.models import (
    PAYMENT_EMAILS,
    Boleto,
    ChargeState,
    EmailKind,
    OrderStatus,
    PaymentEventKind,
    PaymentMethod,
    RefundProgress,
)
from app.infra.payments.dates import boleto_due_date
from tests.adversarial.support import (
    MailRecorder,
    ScriptedGateway,
    assert_problem,
    mail_worker,
    order_id_of,
    place,
    submit,
)
from tests.conftest import ADMIN_COOKIE, World, build_world
from tests.factories import VALID_PHONE, Json, PaymentEventFactory, order_with
from tests.postgres import dump

if TYPE_CHECKING:
    import httpx
    from pydantic import SecretStr

    from app.domain.models import Catalog, Charge, Order, OrderCommand, OrderId, PaymentCapabilities
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

ADMIN: Final = ADMIN_COOKIE
BOLETO: Final[Json] = {"method": "boleto"}
LINE: Final = "46191110000000000000000000000000198765000032100"
BARCODE: Final = "46191987650000321001110000000000000000000000"
DUE_DATE: Final = date(2027, 2, 8)
NICKNAME: Final = "Tia do Pavê"
PURGE: Final = Path(__file__).parents[3] / "scripts" / "lgpd_purge.py"


@dataclass
class BoletoGateway(ScriptedGateway):
    """Gateway mock com uma linha reconhecível: a do mock só tem zeros e não daria para procurar no banco."""

    @override
    async def create_charge(self, order: Order, command: OrderCommand, *, client_ip: str) -> Charge:
        charge = await super().create_charge(order, command, client_ip=client_ip)
        if order.method is not PaymentMethod.BOLETO:
            return charge
        boleto = Boleto(digitable_line=LINE, barcode=BARCODE, due_date=DUE_DATE)
        self.charges[order.id] = charge.model_copy(update={"boleto": boleto})
        return self.charges[order.id]


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> BoletoGateway:
    return BoletoGateway(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: BoletoGateway) -> World:
    return build_world(database, catalog, gateway)


async def _stored(world: World, order_id: OrderId) -> Order:
    order = await world.orders.get(order_id)
    assert order is not None
    return order


async def _deliver(world: World, order: Order, kind: PaymentEventKind) -> OrderStatus | None:
    return await world.payment_events.handle(
        PaymentEventFactory.build(order_id=order.id, kind=kind, value=order.total, type="PAYMENT_RECEIVED")
    )


async def _emails(world: World) -> list[EmailKind]:
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=50)
    return sorted(email.kind for email in due)


async def _view(client: httpx.AsyncClient, order_id: OrderId) -> OrderView:
    answer = await client.get(f"/api/orders/{order_id}")
    assert answer.status_code == 200, answer.text
    return OrderView.model_validate_json(answer.content)


def _tables_with(url: SecretStr, needle: str) -> list[str]:
    return [table for table, content in dump(url).items() if needle in content]


async def test_the_line_is_shown_only_while_the_order_waits(client: httpx.AsyncClient, world: World) -> None:
    created = await submit(client, payment=BOLETO)
    assert created.status_code == 201, created.text
    assert f'"digitable_line":"{LINE}","barcode":"{BARCODE}","due_date":"2027-02-08"' in created.text
    order_id = order_id_of(created)
    waiting = await _view(client, order_id)
    assert (waiting.method, waiting.status, waiting.pix, waiting.cards) == (
        PaymentMethod.BOLETO,
        OrderStatus.PENDING,
        None,
        (),
    )
    assert waiting.boleto is not None
    assert waiting.boleto.digitable_line == LINE

    order = await _stored(world, order_id)
    # O banco avisa do pagamento mais de uma vez.
    assert await _deliver(world, order, PaymentEventKind.PAID) is OrderStatus.PAID
    assert await _deliver(world, order, PaymentEventKind.PAID) is None
    paid = await _view(client, order_id)
    assert (paid.status, paid.boleto) == (OrderStatus.PAID, None)
    assert (await _stored(world, order_id)).boleto is None
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 1
    assert await _emails(world) == sorted([EmailKind.BOLETO_ISSUED, *PAYMENT_EMAILS])


async def test_the_guest_gets_the_line_once(client: httpx.AsyncClient, world: World) -> None:
    key = str(uuid4())
    for _ in range(3):
        assert (await submit(client, key=key, payment=BOLETO)).status_code == 201
    mail = MailRecorder()
    worker = mail_worker(world, mail)
    assert await worker.process_due() == 1
    (message,) = mail.sent
    assert (message.kind, message.to) == (EmailKind.BOLETO_ISSUED, ("maria@example.com",))
    assert "46191.11000 00000.000000 00000.000000 1 98765000032100" in message.text
    assert "08/02/2027" in message.text
    assert "R$ 321,00" in message.text

    # Uma repetição do envio ou uma nova leitura da cobrança não manda outro.
    order_id = order_id_of(await submit(client, key=key, payment=BOLETO))
    await world.orders.save_charge(order_id, world.gateway.charges[order_id])
    assert await worker.process_due() == 0


async def test_a_paid_order_no_longer_needs_the_line_by_email(world: World) -> None:
    order = await place(world, order_with(BOLETO))
    _ = await _deliver(world, order, PaymentEventKind.PAID)
    mail = MailRecorder()
    worker = mail_worker(world, mail)
    _ = await worker.process_due()
    assert sorted(message.kind for message in mail.sent) == sorted(PAYMENT_EMAILS)
    assert LINE[:5] + "." not in "".join(message.text for message in mail.sent)
    assert await worker.process_due() == 0


async def test_a_payment_before_the_answer_leaves_no_line_behind(world: World, gateway: BoletoGateway) -> None:
    async def pay_meanwhile(order: Order) -> None:
        assert await _deliver(world, order, PaymentEventKind.PAID) is OrderStatus.PAID

    gateway.before_charge = pay_meanwhile
    order = await place(world, order_with(BOLETO))
    assert (order.status, order.boleto, order.lacks_payment_code) == (OrderStatus.PAID, None, False)
    # O código da cobrança fica, para achá-la no painel do Asaas.
    assert order.charge_ids == (f"pay_mock_{order.id.hex}",)
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_the_email_waits_for_the_line(world: World, gateway: BoletoGateway) -> None:
    async def time_out(order: Order) -> None:
        gateway.charges[order.id] = await ScriptedGateway(gateway.capabilities).create_charge(
            order, order_with(BOLETO), client_ip=""
        )
        raise PaymentAmbiguousError

    gateway.before_charge = time_out
    order = await place(world, order_with(BOLETO))
    assert (order.charge_state, order.boleto, order.lacks_payment_code) == (ChargeState.AMBIGUOUS, None, True)
    assert await _emails(world) == []
    for _ in range(2):
        await world.checkout.recover_payment_code(order.id)
        assert (await _stored(world, order.id)).boleto is not None
        assert await _emails(world) == [EmailKind.BOLETO_ISSUED]
    assert len(gateway.attempts) == 1


async def test_an_expired_boleto_paid_late_still_counts(client: httpx.AsyncClient, world: World) -> None:
    """Quem paga no último dia só aparece dias depois do aviso de vencimento."""
    order_id = order_id_of(await submit(client, payment=BOLETO))
    order = await _stored(world, order_id)
    assert await _deliver(world, order, PaymentEventKind.EXPIRED) is OrderStatus.EXPIRED
    expired = await _view(client, order_id)
    assert (expired.status, expired.boleto) == (OrderStatus.EXPIRED, None)
    assert NICKNAME not in (await client.get("/api/mural")).text
    # Vencido, não há linha a buscar.
    assert (await _stored(world, order_id)).lacks_payment_code is False

    assert await _deliver(world, order, PaymentEventKind.PAID) is OrderStatus.PAID
    paid = await _view(client, order_id)
    assert (paid.status, paid.boleto) == (OrderStatus.PAID, None)
    assert NICKNAME in (await client.get("/api/mural")).text


async def test_the_couple_decides_the_refund(client: httpx.AsyncClient, world: World, gateway: BoletoGateway) -> None:
    order = await place(world, order_with(BOLETO))
    _ = await _deliver(world, order, PaymentEventKind.PAID)
    ask: Json = {"order_id": str(order.id), "email": "maria@example.com", "reason": "duplicate"}
    answer = await client.post("/api/refund-requests", json=ask)
    assert answer.status_code == 200, answer.text
    assert '"method":"boleto"' in answer.text
    assert '"state":"awaiting_couple"' in answer.text
    assert await world.refund_worker.process_due() == 0
    assert gateway.refunds == []
    board = await client.get("/api/admin/refunds", headers=ADMIN)
    assert f'"charge_ids":["pay_mock_{order.id.hex}"]' in board.text
    assert await _deliver(world, order, PaymentEventKind.REFUNDED) is OrderStatus.REFUNDED
    assert (await _stored(world, order.id)).refund_progress is RefundProgress.DONE
    assert NICKNAME not in (await client.get("/api/mural")).text
    assert EmailKind.REFUND_DONE in await _emails(world)


async def test_the_erasure_leaves_no_trace_of_the_boleto(
    client: httpx.AsyncClient, world: World, database_url: SecretStr
) -> None:
    order = await place(world, order_with(BOLETO))
    assert _tables_with(database_url, LINE) == ["orders"]
    path = f"/api/admin/orders/{order.id}/personal-data"
    _ = assert_problem(await client.delete(path, headers=ADMIN), 409, "order-pending")
    _ = await _deliver(world, order, PaymentEventKind.EXPIRED)
    assert (await client.delete(path, headers=ADMIN)).status_code == 200
    for needle in (LINE, BARCODE, "Maria da Silva"):
        assert _tables_with(database_url, needle) == []
    # Uma resposta atrasada do gateway não traz o boleto nem o e-mail de volta.
    await world.orders.save_charge(order.id, world.gateway.charges[order.id])
    assert (await _stored(world, order.id)).boleto is None
    assert await _emails(world) == []


async def test_the_purge_script_erases_an_open_boleto(world: World, database_url: SecretStr) -> None:
    """O expurgo que encerra o site alcança também o boleto que ninguém pagou."""
    order = await place(world, order_with(BOLETO))
    assert _tables_with(database_url, LINE) == ["orders"]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(PURGE),
        "--force-before-deadline",
        "--include-pending",
        # Só pelo ambiente: na linha de comando, a senha do banco apareceria no `ps`.
        env={"NOSSAFASE_DATABASE_URL": database_url.get_secret_value()},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    output, errors = await process.communicate()
    assert process.returncode == 0, errors.decode()
    assert LINE not in output.decode()
    for needle in (LINE, BARCODE, "Maria da Silva"):
        assert _tables_with(database_url, needle) == []
    erased = await _stored(world, order.id)
    assert (erased.status, erased.boleto, erased.payer_name) == (OrderStatus.PENDING, None, None)
    assert erased.total == order.total
    await world.orders.save_charge(order.id, world.gateway.charges[order.id])
    assert (await _stored(world, order.id)).boleto is None
    assert await _emails(world) == []


@pytest.mark.parametrize(
    ("now", "due"),
    [
        # Quarta e quinta mais três dias caem no fim de semana.
        ("2027-02-01T15:00:00+00:00", "2027-02-04"),
        ("2027-02-03T15:00:00+00:00", "2027-02-08"),
        ("2027-02-04T15:00:00+00:00", "2027-02-08"),
        ("2027-02-05T15:00:00+00:00", "2027-02-08"),
        # Em UTC já é terça; em São Paulo ainda é segunda à noite.
        ("2027-02-02T01:00:00+00:00", "2027-02-04"),
    ],
)
def test_the_due_date_is_a_day_when_banks_open(now: str, due: str) -> None:
    assert boleto_due_date(datetime.fromisoformat(now)) == date.fromisoformat(due)


async def test_boleto_emails_are_capped_per_address_case_insensitively(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """No máximo 3 e-mails de boleto por endereço em 24h, sem diferenciar maiúsculas de minúsculas."""
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    variants = ("Maria@Example.com", "maria@example.com", "MARIA@EXAMPLE.COM", "MaRiA@example.com")
    with time_machine.travel(start, tick=False), caplog.at_level(logging.WARNING):
        orders = [
            await place(
                world,
                order_with(
                    BOLETO,
                    payer={"full_name": "Maria da Silva", "cpf": "52998224725", "email": address, "phone": VALID_PHONE},
                ),
            )
            for address in variants
        ]
        assert all(order.boleto is not None for order in orders)
        due = await world.outbox.due_emails(now=start + timedelta(minutes=1), limit=50)
        assert [email.order_id for email in due] == [order.id for order in orders[:3]]
        capped = [record for record in caplog.records if record.message == "boleto_email_capped"]
        assert len(capped) == 1
        assert vars(capped[0])["order_id"] == str(orders[3].id)

        # Outro endereço ainda recebe o boleto normalmente.
        other = await place(
            world,
            order_with(
                BOLETO,
                payer={"full_name": "João", "cpf": "52998224725", "email": "joao@example.com", "phone": VALID_PHONE},
            ),
        )
        due_with_other = await world.outbox.due_emails(now=start + timedelta(minutes=1), limit=50)
        assert other.id in {email.order_id for email in due_with_other}

    # Passadas 24h, o mesmo endereço volta a receber o e-mail do boleto.
    after_window = start + timedelta(hours=24, minutes=1)
    with time_machine.travel(after_window, tick=False):
        fresh = await place(
            world,
            order_with(
                BOLETO,
                payer={
                    "full_name": "Maria da Silva",
                    "cpf": "52998224725",
                    "email": "maria@example.com",
                    "phone": VALID_PHONE,
                },
            ),
        )
        due_after = await world.outbox.due_emails(now=after_window + timedelta(minutes=1), limit=50)
        assert fresh.id in {email.order_id for email in due_after}


async def test_boleto_emails_respect_the_configurable_daily_cap(
    database: Database, catalog: Catalog, gateway: BoletoGateway, caplog: pytest.LogCaptureFixture
) -> None:
    """Acima do teto diário do site inteiro, o boleto sai na tela mas não entra na fila de e-mail."""
    shop = build_world(database, catalog, gateway, boleto_emails_per_day=2)
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    addresses = ("a@example.com", "b@example.com", "c@example.com")
    with time_machine.travel(start, tick=False), caplog.at_level(logging.WARNING):
        orders = [
            await place(
                shop,
                order_with(
                    BOLETO,
                    payer={"full_name": "Convidado", "cpf": "52998224725", "email": address, "phone": VALID_PHONE},
                ),
            )
            for address in addresses
        ]
        assert all(order.boleto is not None for order in orders)
        due = await shop.outbox.due_emails(now=start + timedelta(minutes=1), limit=50)
        assert [email.order_id for email in due] == [orders[0].id, orders[1].id]
        capped = [record for record in caplog.records if record.message == "boleto_email_capped"]
        assert len(capped) == 1
        assert vars(capped[0])["order_id"] == str(orders[2].id)

    after_window = start + timedelta(hours=24, minutes=1)
    with time_machine.travel(after_window, tick=False):
        next_day = await place(
            shop,
            order_with(
                BOLETO,
                payer={"full_name": "Convidado", "cpf": "52998224725", "email": "d@example.com", "phone": VALID_PHONE},
            ),
        )
        due_after = await shop.outbox.due_emails(now=after_window + timedelta(minutes=1), limit=50)
        assert next_day.id in {email.order_id for email in due_after}


async def test_due_emails_returns_non_boleto_emails_before_boleto_issued(world: World) -> None:
    """Recibos e alertas saem antes dos e-mails de boleto, mesmo entrando depois na fila."""
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False):
        _ = await place(world, order_with(BOLETO))
        _ = await place(world, order_with(BOLETO))
    later = start + timedelta(minutes=1)
    with time_machine.travel(later, tick=False):
        pix = await place(world, order_with({"method": "pix"}))
        assert await _deliver(world, pix, PaymentEventKind.PAID) is OrderStatus.PAID

    all_due = await world.outbox.due_emails(now=later + timedelta(minutes=1), limit=10)
    assert {email.kind for email in all_due[:2]} == set(PAYMENT_EMAILS)
    assert [email.kind for email in all_due[2:]] == [EmailKind.BOLETO_ISSUED, EmailKind.BOLETO_ISSUED]
    # Com limite apertado, os recibos não ficam atrás dos boletos.
    first_two = await world.outbox.due_emails(now=later + timedelta(minutes=1), limit=2)
    assert {email.kind for email in first_two} == set(PAYMENT_EMAILS)
