"""Pix Automático quando algo sai do roteiro: aviso perdido, fora de ordem ou repetido, recusa e devolução.

Em todos estes casos, o erro silencioso custa dinheiro: ou o casal deixa de receber, ou o convidado é debitado à toa.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final, override
from uuid import uuid7

import pytest
import time_machine

from app.domain.errors import PaymentUnavailableError
from app.domain.models import (
    Charge,
    ChargeState,
    EmailKind,
    InstallmentStatus,
    Order,
    OrderId,
    OrderInstallment,
    OrderStatus,
    OutboxEmail,
    OutboxId,
    PaymentCapabilities,
    PaymentEvent,
    PaymentEventKind,
    PixAutoAuthStatus,
    PixAutomaticPlan,
)
from app.infra.email.composer import ThemedEmailComposer
from app.infra.payments.asaas_webhook import parse_webhook
from tests.adversarial.support import ScriptedGateway, place
from tests.conftest import World, build_world
from tests.factories import PaymentEventFactory, order_with, pix_automatic_payment

if TYPE_CHECKING:
    from app.domain.models import Catalog
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

NOON: Final = datetime(2027, 5, 1, 15, 0, tzinfo=UTC)
WINDOW: Final = datetime(2027, 5, 25, 15, 0, tzinfo=UTC)
COMPOSER: Final = ThemedEmailComposer(couple_emails=("casal@example.com",))

ACTIVATED: Final = PaymentEventKind.PIX_AUTO_ACTIVATED
REFUSED: Final = PaymentEventKind.PIX_AUTO_REFUSED
CANCELLED: Final = PaymentEventKind.PIX_AUTO_CANCELLED


@dataclass
class ShakyGateway(ScriptedGateway):
    """`installment_error` diz se a criação falha: `False` é recusa certa, `True` é falta de resposta."""

    installment_error: bool | None = None
    cancel_fails: bool = False
    status: PixAutoAuthStatus = PixAutoAuthStatus.CREATED
    outcome_fails: bool = False
    created: list[tuple[OrderId, int]] = field(default_factory=list)

    @override
    async def create_pix_automatic_installment(self, order: Order, installment: OrderInstallment) -> str:
        if self.installment_error is not None:
            raise PaymentUnavailableError(charge_possible=self.installment_error)
        self.created.append((order.id, installment.number))
        return await super().create_pix_automatic_installment(order, installment)

    @override
    async def cancel_pix_automatic(self, authorization_id: str) -> None:
        if self.cancel_fails:
            raise PaymentUnavailableError(charge_possible=True)
        await super().cancel_pix_automatic(authorization_id)

    @override
    async def find_installment_outcome(self, payment_id: str) -> PaymentEventKind | None:
        if self.outcome_fails:
            raise PaymentUnavailableError(charge_possible=True)
        return await super().find_installment_outcome(payment_id)

    @override
    async def find_charge(self, order: Order) -> Charge | None:
        charge = await super().find_charge(order)
        if charge is None or charge.pix_automatic is None:
            return charge
        found = charge.pix_automatic.model_copy(update={"status": self.status})
        return charge.model_copy(update={"pix_automatic": found})


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> ShakyGateway:
    return ShakyGateway(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: ShakyGateway) -> World:
    return build_world(database, catalog, gateway)


async def _order(world: World, order_id: OrderId) -> tuple[Order, PixAutomaticPlan]:
    order = await world.orders.get(order_id)
    assert order is not None
    assert order.pix_automatic is not None
    return order, order.pix_automatic


def _statuses(plan: PixAutomaticPlan) -> list[str]:
    return [inst.status.value for inst in plan.installments]


async def _emails(world: World, order_id: OrderId) -> list[EmailKind]:
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=50)
    return sorted(email.kind for email in due if email.order_id == order_id)


async def _send_all(world: World) -> None:
    now = datetime.now(UTC)
    for email in await world.outbox.due_emails(now=now + timedelta(minutes=1), limit=50):
        await world.outbox.mark_sent(email.id, at=now)


async def _tell(world: World, order: Order, kind: PaymentEventKind, **fields: object) -> OrderStatus | None:
    event = PaymentEventFactory.build(order_id=order.id, kind=kind, value=None)
    return await world.payment_events.handle(event.model_copy(update=fields))


async def _pay(world: World, order: Order, number: int) -> OrderStatus | None:
    plan = order.pix_automatic
    assert plan is not None
    return await _tell(
        world,
        order,
        PaymentEventKind.PAID,
        payment_id=f"pay_{number}",
        installment_number=None if number == 1 else number,
        value=plan.installments[number - 1].amount,
    )


async def _active(world: World, installments: int = 3) -> Order:
    order = await place(world, order_with(pix_automatic_payment(installments)))
    assert await _pay(world, order, 1) is OrderStatus.PAID
    assert await _tell(world, order, ACTIVATED) is None
    await _send_all(world)
    return order


# --- Criação das parcelas -----------------------------------------------------------------------------------------


async def test_a_refused_installment_leaves_the_queue_and_does_not_hold_the_others(
    world: World, gateway: ShakyGateway
) -> None:
    with time_machine.travel(NOON, tick=False):
        broken = [await _active(world) for _ in range(21)]
        healthy = await _active(world)
    gateway.installment_error = False
    gateway.status = PixAutoAuthStatus.ACTIVE
    with time_machine.travel(WINDOW, tick=False):
        assert await world.pix_auto_worker.process_due() == 20
        gateway.installment_error = None
        assert await world.pix_auto_worker.process_due() == 2
    assert healthy.id in {order_id for order_id, _ in gateway.created}
    assert len(broken) == 21


async def test_retries_space_out_up_to_six_hours(world: World, gateway: ShakyGateway) -> None:
    with time_machine.travel(NOON, tick=False):
        order = await _active(world)
    gateway.installment_error = True
    now = WINDOW
    waits: list[int] = []
    for _ in range(9):
        with time_machine.travel(now, tick=False):
            assert await world.pix_auto_worker.process_due() == 1
        for minutes in (5, 10, 20, 40, 80, 160, 320, 360):
            with time_machine.travel(now + timedelta(minutes=minutes), tick=False):
                due = await world.orders.due_pix_automatic_installments(
                    due_on_or_before=NOON.date() + timedelta(days=60), now=datetime.now(UTC), limit=5
                )
            if due:
                waits.append(minutes)
                now += timedelta(minutes=minutes)
                break
    assert waits == [5, 10, 20, 40, 80, 160, 320, 360, 360]
    _, plan = await _order(world, order.id)
    assert plan.installments[1].attempts == 9


@pytest.mark.parametrize(
    ("days_before", "no_answer", "lost"),
    [(2, False, False), (1, False, True), (-3, False, True), (1, True, False)],
)
async def test_an_installment_is_only_given_up_when_refused_and_too_late(
    world: World,
    gateway: ShakyGateway,
    caplog: pytest.LogCaptureFixture,
    days_before: int,
    *,
    no_answer: bool,
    lost: bool,
) -> None:
    with time_machine.travel(NOON, tick=False):
        order = await _active(world)
    gateway.installment_error = no_answer
    gateway.status = PixAutoAuthStatus.ACTIVE
    late = datetime(2027, 6, 1, 15, 0, tzinfo=UTC) - timedelta(days=days_before)
    with time_machine.travel(late, tick=False):
        assert await world.pix_auto_worker.process_due() == 1
        stored, plan = await _order(world, order.id)
        emails = await _emails(world, order.id)
    assert stored.status is OrderStatus.PAID
    assert plan.status is PixAutoAuthStatus.ACTIVE
    assert _statuses(plan) == ["paid", "refused" if lost else "scheduled", "scheduled"]
    # Sem resposta e já tarde, o casal também sabe: pode ser a chave do gateway.
    assert emails == ([EmailKind.PIX_AUTO_ALERT] if lost or no_answer else [])
    assert ("pix_auto_installment_lost" in caplog.text) is lost


async def test_giving_up_loses_to_a_cancellation_that_came_first(world: World) -> None:
    order = await _active(world)
    _ = await world.admin.cancel_pix_automatic(order.id)
    assert not await world.orders.refuse_installment(order.id, 2, at=datetime.now(UTC))
    await world.orders.postpone_installment(order.id, 2, next_attempt_at=datetime.now(UTC))
    _, plan = await _order(world, order.id)
    assert _statuses(plan) == ["paid", "cancelled", "cancelled"]
    assert plan.installments[1].attempts == 0


@pytest.mark.parametrize("status", [PixAutoAuthStatus.CANCELLED, PixAutoAuthStatus.REFUSED, PixAutoAuthStatus.EXPIRED])
async def test_a_refusal_reveals_a_cancellation_whose_notice_was_lost(
    world: World, gateway: ShakyGateway, status: PixAutoAuthStatus
) -> None:
    with time_machine.travel(NOON, tick=False):
        order = await _active(world)
    gateway.installment_error = False
    gateway.status = status
    with time_machine.travel(WINDOW, tick=False):
        assert await world.pix_auto_worker.process_due() == 1
        assert await world.pix_auto_worker.process_due() == 0
        emails = await _emails(world, order.id)
    _, plan = await _order(world, order.id)
    assert plan.status is status
    assert _statuses(plan) == ["paid", "cancelled", "cancelled"]
    assert emails == [EmailKind.PIX_AUTO_ALERT, EmailKind.PIX_AUTO_STOPPED]


# --- Avisos que não chegaram --------------------------------------------------------------------------------------


async def test_a_paid_order_learns_that_it_was_activated_even_without_the_notice(
    world: World, gateway: ShakyGateway
) -> None:
    """O painel do gateway sem os eventos do Pix Automático marcados: só o do pagamento chega."""
    with time_machine.travel(NOON, tick=False):
        order = await place(world, order_with(pix_automatic_payment(3)))
        assert await _pay(world, order, 1) is OrderStatus.PAID
    gateway.status = PixAutoAuthStatus.ACTIVE
    with time_machine.travel(NOON + timedelta(minutes=29), tick=False):
        _ = await world.pix_auto_worker.process_due()
        assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.CREATED
    with time_machine.travel(NOON + timedelta(minutes=31), tick=False):
        _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.ACTIVE
    with time_machine.travel(WINDOW, tick=False):
        assert await world.pix_auto_worker.process_due() == 1
    assert gateway.created == [(order.id, 2)]


async def test_an_expired_code_closes_the_order_even_without_the_notice(world: World, gateway: ShakyGateway) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert order.pix is not None
    gateway.status = PixAutoAuthStatus.REFUSED
    with time_machine.travel(order.pix.expires_at + timedelta(minutes=29), tick=False):
        _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[0].status is OrderStatus.PENDING
    with time_machine.travel(order.pix.expires_at + timedelta(minutes=31), tick=False):
        _ = await world.pix_auto_worker.process_due()
    stored, plan = await _order(world, order.id)
    assert (stored.status, plan.status) == (OrderStatus.EXPIRED, PixAutoAuthStatus.REFUSED)


async def test_a_question_without_answer_changes_nothing(world: World, gateway: ShakyGateway) -> None:
    with time_machine.travel(NOON, tick=False):
        order = await place(world, order_with(pix_automatic_payment(3)))
        assert await _pay(world, order, 1) is OrderStatus.PAID

    async def offline(_order_asked: Order) -> None:
        raise PaymentUnavailableError(charge_possible=True)

    with time_machine.travel(NOON + timedelta(hours=1), tick=False):
        gateway.before_find = offline
        _ = await world.pix_auto_worker.process_due()
        gateway.before_find = None
        # Respondeu, mas o banco ainda não decidiu.
        _ = await world.pix_auto_worker.process_due()
        gateway.charges.clear()
        _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.CREATED


async def test_the_activation_brings_the_codes_of_a_lost_answer(world: World, database: Database) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    async with database.transaction() as connection:
        _ = await connection.execute("UPDATE orders SET charge_state = 'ambiguous', gateway_payment_id = NULL")
        _ = await connection.execute(
            "UPDATE pix_automatic_plans SET authorization_id = NULL, conciliation_id = NULL, customer_id = NULL"
        )
    codes = {"authorization_id": "auth_9", "conciliation_id": "conc_9", "customer_id": "cus_9"}
    assert await _tell(world, order, ACTIVATED, **codes) is OrderStatus.PAID
    stored, plan = await _order(world, order.id)
    assert stored.charge_state is ChargeState.CREATED
    assert stored.gateway_payment_id == "auth_9"
    assert (plan.authorization_id, plan.conciliation_id, plan.customer_id) == ("auth_9", "conc_9", "cus_9")
    due = await world.orders.due_pix_automatic_installments(
        due_on_or_before=plan.finish_date, now=datetime.now(UTC), limit=10
    )
    assert [installment.number for _, installment in due] == [2, 3]


async def test_a_saved_charge_does_not_settle_the_authorization_behind_the_notices(
    world: World, gateway: ShakyGateway
) -> None:
    """Gravar "recusada" ao guardar a cobrança faria o aviso, ao chegar, achar que não há nada a fazer."""
    order = await place(world, order_with(pix_automatic_payment(3)))
    gateway.status = PixAutoAuthStatus.REFUSED
    charge = await gateway.find_charge(order)
    assert charge is not None
    await world.orders.save_charge(order.id, charge)
    assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.CREATED
    assert await _tell(world, order, REFUSED) is OrderStatus.EXPIRED


# --- Avisos fora de ordem -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("ending", [REFUSED, CANCELLED])
@pytest.mark.parametrize("late", ["pagamento", "ativação"])
async def test_an_ending_before_the_payment_still_tells_both_sides(
    world: World, ending: PaymentEventKind, late: str
) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert await _tell(world, order, ending) is OrderStatus.EXPIRED
    paid = await _pay(world, order, 1) if late == "pagamento" else await _tell(world, order, ACTIVATED)
    assert paid is OrderStatus.PAID
    _, plan = await _order(world, order.id)
    assert _statuses(plan) == ["paid", "cancelled", "cancelled"]
    assert plan.status in {PixAutoAuthStatus.REFUSED, PixAutoAuthStatus.CANCELLED}
    assert await _emails(world, order.id) == sorted(
        [EmailKind.COUPLE_ALERT, EmailKind.GUEST_RECEIPT, EmailKind.PIX_AUTO_ALERT, EmailKind.PIX_AUTO_STOPPED]
    )


async def test_an_order_given_up_too_early_recovers_its_installments(world: World, database: Database) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    async with database.transaction() as connection:
        _ = await connection.execute("UPDATE orders SET charge_state = 'ambiguous'")
    assert await world.orders.expire_unconfirmed(order.id, attempted_before=datetime.now(UTC) + timedelta(hours=1))
    stored, plan = await _order(world, order.id)
    assert (stored.status, plan.status) == (OrderStatus.EXPIRED, PixAutoAuthStatus.EXPIRED)
    assert _statuses(plan) == ["created", "cancelled", "cancelled"]

    assert await _tell(world, order, ACTIVATED) is OrderStatus.PAID
    _, plan = await _order(world, order.id)
    assert plan.status is PixAutoAuthStatus.ACTIVE
    assert _statuses(plan) == ["paid", "scheduled", "scheduled"]
    assert EmailKind.PIX_AUTO_STOPPED not in await _emails(world, order.id)


async def test_the_end_of_a_leftover_authorization_does_not_stop_the_valid_one(world: World) -> None:
    order = await _active(world)
    for kind in (REFUSED, CANCELLED, PaymentEventKind.PIX_AUTO_EXPIRED, ACTIVATED):
        assert await _tell(world, order, kind, authorization_id="auth_sobra", customer_id="cus_sobra") is None
    _, plan = await _order(world, order.id)
    assert plan.status is PixAutoAuthStatus.ACTIVE
    assert plan.authorization_id == f"auth_mock_{order.id.hex}"
    assert _statuses(plan) == ["paid", "scheduled", "scheduled"]


async def test_the_authorization_that_the_guest_activated_is_the_one_that_counts(world: World) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert await _tell(world, order, ACTIVATED, authorization_id="auth_2", customer_id="cus_2") is OrderStatus.PAID
    _, plan = await _order(world, order.id)
    assert (plan.authorization_id, plan.customer_id) == ("auth_2", "cus_2")
    assert plan.status is PixAutoAuthStatus.ACTIVE


# --- Débitos no banco do convidado --------------------------------------------------------------------------------


def _instruction(order: Order, event: str, **fields: str) -> PaymentEvent:
    details = "".join(f',"{name}":"{value}"' for name, value in fields.items())
    return parse_webhook(
        f'{{"id":"evt_{event}_{fields.get("dueDate")}","event":"PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_{event}",'
        f'"paymentInstruction":{{"id":"ins_9","authorization":{{"id":"auth_mock_{order.id.hex}"}}{details}}}}}'.encode()
    )


async def test_an_instruction_that_beats_our_own_record_is_not_lost(world: World) -> None:
    """O aviso não traz a nossa referência, e o código da cobrança ainda não foi gravado: resta o vencimento."""
    order = await _active(world)
    _, plan = await _order(world, order.id)
    second = plan.installments[1]
    scheduled = _instruction(order, "SCHEDULED", paymentId="pay_novo", dueDate=second.due_date.isoformat())
    assert await world.payment_events.handle(scheduled) is None
    refused = _instruction(order, "REFUSED", paymentId="pay_novo", dueDate=second.due_date.isoformat())
    _, plan = await _order(world, order.id)
    assert plan.installments[1].status is InstallmentStatus.CREATED
    assert (plan.installments[1].payment_id, plan.installments[1].instruction_id) == ("pay_novo", "ins_9")
    assert await world.payment_events.handle(refused) is None
    # A gravação que perdeu a corrida não ressuscita a parcela.
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_novo")
    _, plan = await _order(world, order.id)
    assert _statuses(plan) == ["paid", "refused", "scheduled"]
    assert await _emails(world, order.id) == [EmailKind.PIX_AUTO_ALERT]


async def test_an_instruction_of_an_unknown_day_or_without_day_is_ignored(world: World) -> None:
    order = await _active(world)
    for event in (
        _instruction(order, "REFUSED", paymentId="pay_x", dueDate="2030-01-01"),
        _instruction(order, "REFUSED", paymentId="pay_x", dueDate="amanhã"),
        _instruction(order, "CANCELLED", paymentId="pay_x"),
    ):
        assert await world.payment_events.handle(event) is None
    assert _statuses((await _order(world, order.id))[1]) == ["paid", "scheduled", "scheduled"]


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        (PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED, "cancelled"),
        (PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED, "refused"),
        (PaymentEventKind.EXPIRED, "refused"),
    ],
)
async def test_every_missed_debit_warns_the_couple_once_per_installment(
    world: World, kind: PaymentEventKind, status: str
) -> None:
    order = await _active(world)
    for number in (2, 3):
        await world.orders.mark_installment_created(order.id, number, payment_id=f"pay_{number}")
        for _ in range(2):
            assert await _tell(world, order, kind, payment_id=f"pay_{number}") is None
        # O segundo aviso sai mesmo com o primeiro já enviado, e a repetição do mesmo problema não gera outro.
        assert await _emails(world, order.id) == [EmailKind.PIX_AUTO_ALERT]
        await _send_all(world)
        assert await _emails(world, order.id) == []
    assert _statuses((await _order(world, order.id))[1]) == ["paid", status, status]


async def test_a_debit_that_dies_with_the_authorization_needs_no_second_warning(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert await _tell(world, order, CANCELLED) is None
    await _send_all(world)
    assert await _tell(world, order, PaymentEventKind.EXPIRED, payment_id="pay_2") is None
    assert _statuses((await _order(world, order.id))[1]) == ["paid", "cancelled", "cancelled"]
    assert await _emails(world, order.id) == []


async def test_a_late_debit_still_counts_after_being_given_up(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert await _tell(world, order, PaymentEventKind.EXPIRED, payment_id="pay_2") is None
    assert await _pay(world, order, 2) is None
    assert _statuses((await _order(world, order.id))[1]) == ["paid", "paid", "scheduled"]


# --- Devolução ----------------------------------------------------------------------------------------------------


async def test_a_replayed_refund_does_not_take_another_installment_with_it(world: World) -> None:
    """A ativação chegou primeiro, então o código do pagamento da 1ª parcela nunca foi gravado."""
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert await _tell(world, order, ACTIVATED) is OrderStatus.PAID
    assert await _pay(world, order, 2) is None
    amount = order.pix_automatic.installments[0].amount if order.pix_automatic else Decimal(0)
    for _ in range(2):
        refund = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_qr", value=amount)
        assert refund is None
    assert await _tell(world, order, PaymentEventKind.DISPUTED, payment_id="pay_outro", value=amount) is None
    assert await _tell(world, order, PaymentEventKind.REFUNDED, installment_number=9, value=amount) is None
    stored, plan = await _order(world, order.id)
    assert stored.status is OrderStatus.PAID
    assert _statuses(plan) == ["refunded", "paid", "scheduled"]
    assert plan.installments[0].payment_id == "pay_qr"


async def test_after_the_refund_the_site_ends_the_authorization_by_itself(world: World, gateway: ShakyGateway) -> None:
    order = await _active(world)
    amount = (await _order(world, order.id))[1].installments[0].amount
    refunded = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_1", value=amount)
    assert refunded is OrderStatus.REFUNDED
    gateway.cancel_fails = True
    _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.ACTIVE
    gateway.cancel_fails = False
    _ = await world.pix_auto_worker.process_due()
    _ = await world.pix_auto_worker.process_due()
    stored, plan = await _order(world, order.id)
    assert (stored.status, plan.status) == (OrderStatus.REFUNDED, PixAutoAuthStatus.CANCELLED)
    assert plan.cancellation_reason == "ORDER_REFUNDED"
    assert gateway.cancelled_authorizations == [f"auth_mock_{order.id.hex}"]
    assert EmailKind.PIX_AUTO_STOPPED not in await _emails(world, order.id)


async def test_a_debit_after_the_refund_is_recorded_and_reported(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    amount = (await _order(world, order.id))[1].installments[0].amount
    refund = PaymentEventKind.REFUNDED
    assert await _tell(world, order, refund, payment_id="pay_1", value=amount) is OrderStatus.REFUNDED
    await _send_all(world)

    assert await _pay(world, order, 2) is None
    stored, plan = await _order(world, order.id)
    assert stored.status is OrderStatus.REFUNDED
    assert _statuses(plan) == ["refunded", "paid", "cancelled"]
    assert await _emails(world, order.id) == [EmailKind.PIX_AUTO_ALERT]
    assert (await world.admin.summary()).received_total == plan.installments[1].amount

    # O casal devolve também essa.
    assert await _tell(world, order, refund, payment_id="pay_2", value=amount) is None
    assert (await world.admin.summary()).received_total == Decimal("0.00")
    assert _statuses((await _order(world, order.id))[1]) == ["refunded", "refunded", "cancelled"]


async def test_the_refund_email_states_only_what_was_really_returned(world: World) -> None:
    order = await _active(world)
    amount = (await _order(world, order.id))[1].installments[0].amount
    _ = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_1", value=amount)
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=5)
    stored, _ = await _order(world, order.id)
    message = COMPOSER.compose(due[0], stored)
    assert message is not None
    returned = f"R$ {amount}".replace(".", ",")
    assert f"O valor de {returned} foi devolvido." in message.text
    assert f"Valor devolvido: {returned}" in message.text


# --- Privacidade --------------------------------------------------------------------------------------------------


async def test_the_customer_code_outlives_the_personal_data_only_while_it_charges(world: World) -> None:
    order = await _active(world)
    _ = await world.admin.anonymize(order.id)
    assert (await _order(world, order.id))[1].customer_id is not None
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert (await _order(world, order.id))[1].customer_id is not None
    await world.orders.mark_installment_created(order.id, 3, payment_id="pay_3")
    assert (await _order(world, order.id))[1].customer_id is None


async def test_the_customer_code_goes_when_the_plan_ends_first(world: World) -> None:
    for ending in ("aviso", "painel", "devolução", "desistência"):
        order = await _active(world, 2)
        _ = await world.admin.anonymize(order.id)
        match ending:
            case "aviso":
                _ = await _tell(world, order, CANCELLED)
            case "painel":
                _ = await world.admin.cancel_pix_automatic(order.id)
            case "devolução":
                _ = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_1")
            case _:
                assert await world.orders.refuse_installment(order.id, 2, at=datetime.now(UTC))
        assert (await _order(world, order.id))[1].customer_id is None, ending


async def test_a_late_activation_gives_back_the_code_an_erased_order_needs(world: World) -> None:
    order = await place(world, order_with(pix_automatic_payment(2)))
    assert await _pay(world, order, 1) is OrderStatus.PAID
    _ = await world.admin.anonymize(order.id)
    assert (await _order(world, order.id))[1].customer_id is None
    assert (
        await _tell(world, order, ACTIVATED, authorization_id=f"auth_mock_{order.id.hex}", customer_id="cus_1") is None
    )
    stored, plan = await _order(world, order.id)
    assert stored.anonymized_at is not None
    assert plan.customer_id == "cus_1"


async def test_blank_reconciliation_codes_never_match_someone_elses_order(world: World, database: Database) -> None:
    order = await place(world, order_with(pix_automatic_payment(2)))
    async with database.transaction() as connection:
        _ = await connection.execute("UPDATE pix_automatic_plans SET conciliation_id = ''")
    event = parse_webhook(
        b'{"id":"evt_vazio","event":"PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED",'
        b'"authorization":{"id":"auth_x","immediateQrCode":{"conciliationIdentifier":""}}}'
    )
    assert event.conciliation_id is None
    assert await world.payment_events.handle(event) is None
    assert (await _order(world, order.id))[0].status is OrderStatus.PENDING


async def test_an_unknown_payment_of_a_known_order_is_logged(world: World, caplog: pytest.LogCaptureFixture) -> None:
    order = await _active(world)
    with caplog.at_level(logging.ERROR):
        assert await _tell(world, order, PaymentEventKind.PAID, payment_id="pay_outro", value=Decimal(1)) is None
    assert "pix_auto_payment_unmatched" in caplog.text


async def test_the_failure_of_a_later_installment_does_not_close_an_order_still_waiting(world: World) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert await _tell(world, order, PaymentEventKind.EXPIRED, installment_number=2) is None
    assert (await _order(world, order.id))[0].status is OrderStatus.PENDING


async def test_the_end_of_the_term_does_not_rewrite_a_cancellation(world: World) -> None:
    order = await _active(world)
    assert await _tell(world, order, CANCELLED) is None
    assert await _tell(world, order, PaymentEventKind.PIX_AUTO_EXPIRED) is None
    assert (await _order(world, order.id))[1].status is PixAutoAuthStatus.CANCELLED


# --- Dinheiro e avisos que se perderiam calados -------------------------------------------------------------------


@pytest.mark.parametrize("code", ["pay_qr", None])
async def test_a_refund_before_the_payment_notice_ends_the_order_for_good(
    world: World, gateway: ShakyGateway, code: str | None
) -> None:
    """Sem isto, o pagamento que chega depois dá o presente por pago, e o convidado volta a ser debitado."""
    order = await place(world, order_with(pix_automatic_payment(3)))
    amount = (await _order(world, order.id))[1].installments[0].amount
    refunded = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id=code, value=amount)
    assert refunded is OrderStatus.REFUNDED
    assert await _pay(world, order, 1) is None
    assert await _tell(world, order, ACTIVATED) is None
    _ = await world.pix_auto_worker.process_due()
    stored, plan = await _order(world, order.id)
    assert (stored.status, plan.status) == (OrderStatus.REFUNDED, PixAutoAuthStatus.CANCELLED)
    assert _statuses(plan) == ["refunded", "cancelled", "cancelled"]
    assert gateway.cancelled_authorizations == [f"auth_mock_{order.id.hex}"]
    assert (await world.admin.summary()).received_total == Decimal("0.00")
    assert await _emails(world, order.id) == [EmailKind.REFUND_DONE]


async def test_a_refund_before_the_notice_of_a_later_installment_is_final_too(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    amount = (await _order(world, order.id))[1].installments[1].amount
    assert await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_2", value=Decimal(1)) is None
    assert _statuses((await _order(world, order.id))[1]) == ["paid", "created", "scheduled"]
    assert await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_2", value=amount) is None
    assert await _pay(world, order, 2) is None
    assert _statuses((await _order(world, order.id))[1]) == ["paid", "refunded", "scheduled"]
    refunded = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_1", value=amount)
    assert refunded is OrderStatus.REFUNDED


@pytest.mark.parametrize("was_created", [True, False])
async def test_a_term_that_ends_with_open_installments_is_told_to_both_sides(
    world: World, *, was_created: bool
) -> None:
    order = await _active(world, 2)
    if was_created:
        await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert await _tell(world, order, PaymentEventKind.PIX_AUTO_EXPIRED) is None
    assert await _emails(world, order.id) == [EmailKind.PIX_AUTO_ALERT, EmailKind.PIX_AUTO_STOPPED]
    stored, _ = await _order(world, order.id)
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=5)
    texts = [message.text for email in due if (message := COMPOSER.compose(email, stored)) is not None]
    assert len(texts) == 2
    assert all("O prazo do Pix Automático terminou" in text for text in texts)


async def test_a_term_that_ends_with_all_paid_bothers_nobody(world: World) -> None:
    order = await _active(world, 2)
    assert await _pay(world, order, 2) is None
    assert await _tell(world, order, PaymentEventKind.PIX_AUTO_EXPIRED) is None
    assert await _emails(world, order.id) == []


async def test_a_gateway_that_never_answers_is_told_to_the_couple_once(world: World, gateway: ShakyGateway) -> None:
    """Chave revogada: depois do casamento ninguém compra, e ninguém perceberia."""
    with time_machine.travel(NOON, tick=False):
        order = await _active(world)
    gateway.installment_error = True
    with time_machine.travel(WINDOW, tick=False):
        assert await world.pix_auto_worker.process_due() == 1
        assert await _emails(world, order.id) == []
    for days in (6, 7, 20):
        with time_machine.travel(WINDOW + timedelta(days=days), tick=False):
            assert await world.pix_auto_worker.process_due() == 1
            assert await _emails(world, order.id) == ([EmailKind.PIX_AUTO_ALERT] if days == 6 else [])
            stored, plan = await _order(world, order.id)
            alert = OutboxEmail(
                id=OutboxId(uuid7()),
                order_id=order.id,
                kind=EmailKind.PIX_AUTO_ALERT,
                attempts=0,
                created_at=datetime.now(UTC),
            )
            message = COMPOSER.compose(alert, stored)
            await _send_all(world)
    assert _statuses(plan) == ["paid", "scheduled", "scheduled"]
    assert message is not None
    assert "não conseguiu criá-la no Asaas" in message.text
    assert "2ª parcela: não foi criada (01/06/2027)" in message.text
    assert "3ª parcela" not in message.text


@pytest.mark.parametrize(
    ("outcome", "status", "emails"),
    [
        (PaymentEventKind.PAID, "paid", []),
        (PaymentEventKind.EXPIRED, "refused", [EmailKind.PIX_AUTO_ALERT]),
        (PaymentEventKind.REFUNDED, "refunded", []),
        (None, "created", []),
    ],
)
async def test_the_outcome_of_a_debit_is_found_even_without_the_notice(
    world: World, gateway: ShakyGateway, outcome: PaymentEventKind | None, status: str, emails: list[EmailKind]
) -> None:
    with time_machine.travel(NOON, tick=False):
        order = await _active(world, 2)
    with time_machine.travel(WINDOW, tick=False):
        assert await world.pix_auto_worker.process_due() == 1
    if outcome is not None:
        gateway.installment_outcomes[f"pay_mock_{order.id.hex}_p2"] = outcome
    due_day = datetime(2027, 6, 1, 15, 0, tzinfo=UTC)
    with time_machine.travel(due_day + timedelta(days=1), tick=False):
        _ = await world.pix_auto_worker.process_due()
        # O aviso do gateway ainda tem um dia para chegar.
        assert _statuses((await _order(world, order.id))[1]) == ["paid", "created"]
    with time_machine.travel(due_day + timedelta(days=2), tick=False):
        gateway.outcome_fails = True
        _ = await world.pix_auto_worker.process_due()
        gateway.outcome_fails = False
        _ = await world.pix_auto_worker.process_due()
        assert _statuses((await _order(world, order.id))[1]) == ["paid", "created"]
    with time_machine.travel(due_day + timedelta(days=2, minutes=5), tick=False):
        _ = await world.pix_auto_worker.process_due()
        plan = (await _order(world, order.id))[1]
        assert await _emails(world, order.id) == emails
    assert _statuses(plan) == ["paid", status]


async def test_the_same_loss_told_in_two_ways_warns_only_once(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert await _tell(world, order, PaymentEventKind.EXPIRED, payment_id="pay_2") is None
    await _send_all(world)
    for kind in (PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED, PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED):
        assert await _tell(world, order, kind, payment_id="pay_2") is None
        assert await _emails(world, order.id) == []


async def test_a_warning_overtaken_by_the_refund_is_dropped(world: World) -> None:
    order = await _active(world)
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_2")
    assert await _tell(world, order, PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED, payment_id="pay_2") is None
    amount = (await _order(world, order.id))[1].installments[0].amount
    refunded = await _tell(world, order, PaymentEventKind.REFUNDED, payment_id="pay_1", value=amount)
    assert refunded is OrderStatus.REFUNDED
    stored, _ = await _order(world, order.id)
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=5)
    composed = {email.kind: COMPOSER.compose(email, stored) for email in due}
    assert composed[EmailKind.PIX_AUTO_ALERT] is None
    assert composed[EmailKind.REFUND_DONE] is not None


async def test_an_order_whose_code_never_came_is_not_left_pending(
    world: World, database: Database, gateway: ShakyGateway
) -> None:
    """Pendente, o pedido guardaria para sempre o nome e o e-mail de quem não pagou."""
    with time_machine.travel(NOON, tick=False):
        order = await place(world, order_with(pix_automatic_payment(3)))
    async with database.transaction() as connection:
        _ = await connection.execute(
            "UPDATE orders SET pix_qr_code = NULL, pix_copy_paste = NULL, pix_expires_at = NULL"
        )
    gateway.status = PixAutoAuthStatus.REFUSED
    with time_machine.travel(NOON + timedelta(days=1, minutes=29), tick=False):
        _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[0].status is OrderStatus.PENDING
    with time_machine.travel(NOON + timedelta(days=1, minutes=31), tick=False):
        _ = await world.pix_auto_worker.process_due()
    assert (await _order(world, order.id))[0].status is OrderStatus.EXPIRED
