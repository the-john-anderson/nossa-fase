"""Pix Automático ("Parcelar o presente"): domínio, checkout, webhooks, agendador, painel e privacidade."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final, override
from uuid import uuid4

import pytest
import time_machine
from hypothesis import given
from hypothesis import strategies as st
from pydantic import SecretStr

from app import composition
from app.api.schemas import AdminOrdersView, AdminOrderView, OrderView
from app.domain.errors import InstallmentsInvalidError, PaymentUnavailableError, StorageError
from app.domain.models import (
    MAX_PIX_AUTOMATIC_INSTALLMENTS,
    PAYMENT_EMAILS,
    EmailKind,
    InstallmentStatus,
    Order,
    OrderId,
    OrderInstallment,
    OrderStatus,
    PaymentCapabilities,
    PaymentEventKind,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticPayment,
)
from app.domain.money import CENT, from_cents
from app.domain.pricing import check_payment, pix_automatic_amounts
from app.domain.schedule import (
    PIX_AUTO_SCHEDULE_LEAD_DAYS,
    add_months,
    pix_automatic_finish_date,
    pix_automatic_schedule,
)
from app.infra.config import Settings, SplitRule
from tests.adversarial.support import ScriptedGateway, as_object, assert_problem, order_id_of, place, submit
from tests.conftest import ADMIN_ASSERTION, World, build_world
from tests.factories import PaymentEventFactory, order_with, pix_automatic_payment

if TYPE_CHECKING:
    from pathlib import Path

    import httpx

    from app.domain.models import Catalog
    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

ADMIN: Final = {"Cf-Access-Jwt-Assertion": ADMIN_ASSERTION}
NICKNAME: Final = "Tia do Pavê"


@dataclass
class PixAutoGateway(ScriptedGateway):
    fail_installment: bool = False
    fail_cancel: bool = False
    created_log: list[tuple[OrderId, int]] = field(default_factory=list)

    @override
    async def create_pix_automatic_installment(self, order: Order, installment: OrderInstallment) -> str:
        if self.fail_installment:
            raise PaymentUnavailableError(charge_possible=True)
        self.created_log.append((order.id, installment.number))
        return await super().create_pix_automatic_installment(order, installment)

    @override
    async def cancel_pix_automatic(self, authorization_id: str) -> None:
        if self.fail_cancel:
            raise PaymentUnavailableError(charge_possible=True)
        await super().cancel_pix_automatic(authorization_id)


@pytest.fixture
def gateway(capabilities: PaymentCapabilities) -> PixAutoGateway:
    return PixAutoGateway(capabilities)


@pytest.fixture
def world(database: Database, catalog: Catalog, gateway: PixAutoGateway) -> World:
    return build_world(database, catalog, gateway)


async def _stored(world: World, order_id: OrderId) -> Order:
    order = await world.orders.get(order_id)
    assert order is not None
    return order


async def _emails(world: World) -> list[EmailKind]:
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=50)
    return sorted(email.kind for email in due)


async def _pay_and_activate(world: World, order: Order) -> Order:
    plan = order.pix_automatic
    assert plan is not None
    assert plan.customer_id is not None
    assert plan.authorization_id is not None
    paid = await world.payment_events.handle(
        PaymentEventFactory.build(
            order_id=None,
            payment_id=f"pay_imm_{order.id.hex}",
            customer_id=plan.customer_id,
            value=plan.first_amount,
            kind=PaymentEventKind.PAID,
        )
    )
    assert paid is OrderStatus.PAID
    activated = await world.payment_events.handle(
        PaymentEventFactory.build(
            order_id=order.id,
            authorization_id=plan.authorization_id,
            kind=PaymentEventKind.PIX_AUTO_ACTIVATED,
            value=None,
        )
    )
    assert activated is None
    return await _stored(world, order.id)


# --- Regras de valor e calendário ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "count", "first", "base"),
    [
        ("300.00", 3, "100.00", "100.00"),
        ("100.00", 3, "33.34", "33.33"),
        ("10.01", 2, "5.01", "5.00"),
        ("100.00", 7, "14.32", "14.28"),
        ("14.99", 3, "5.01", "4.99"),
    ],
)
def test_pix_automatic_amounts_places_cent_remainder_on_first(total: str, count: int, first: str, base: str) -> None:
    got_first, got_base = pix_automatic_amounts(Decimal(total), count)
    assert (got_first, got_base) == (Decimal(first), Decimal(base))
    assert got_first + got_base * (count - 1) == Decimal(total)


@given(
    total_cents=st.integers(min_value=1000, max_value=5_000_000),
    count=st.integers(min_value=2, max_value=MAX_PIX_AUTOMATIC_INSTALLMENTS),
)
def test_pix_automatic_amounts_always_sum_exactly_to_total(total_cents: int, count: int) -> None:
    total = from_cents(total_cents)
    first, base = pix_automatic_amounts(total, count)
    assert first + base * (count - 1) == total
    assert Decimal(0) <= first - base < CENT * count


@pytest.mark.parametrize(
    ("anchor", "months", "expected"),
    [
        (date(2027, 1, 31), 0, date(2027, 1, 31)),
        (date(2027, 1, 31), 1, date(2027, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2027, 1, 31), 2, date(2027, 3, 31)),
        (date(2027, 1, 31), 3, date(2027, 4, 30)),
        (date(2027, 11, 30), 2, date(2028, 1, 30)),
        (date(2027, 12, 31), 2, date(2028, 2, 29)),
    ],
)
def test_add_months_clamps_to_end_of_shorter_months(anchor: date, months: int, expected: date) -> None:
    assert add_months(anchor, months) == expected


def test_pix_automatic_schedule_uses_sao_paulo_date_and_finish_grace() -> None:
    # 02:30 UTC em 2 de maio ainda é 1º de maio em São Paulo.
    now = datetime(2027, 5, 2, 2, 30, tzinfo=UTC)
    dates = pix_automatic_schedule(now, 3)
    assert dates == (date(2027, 5, 1), date(2027, 6, 1), date(2027, 7, 1))
    assert pix_automatic_finish_date(dates[-1]) == date(2027, 7, 11)


def test_pix_automatic_validation_enforces_floor_and_cap(capabilities: PaymentCapabilities) -> None:
    # R$ 14,99 em 3x dá 5,01 + 4,99 + 4,99: a parcela recorrente fica abaixo do piso de R$ 5,00.
    with pytest.raises(InstallmentsInvalidError) as floor_error:
        check_payment(
            Decimal("14.99"), PixAutomaticPayment(method="pix_automatic", installments=3), capabilities=capabilities
        )
    assert floor_error.value.errors == (("payment.installments", "Cada parcela precisa ter pelo menos R$ 5,00."),)

    check_payment(
        Decimal("15.00"), PixAutomaticPayment(method="pix_automatic", installments=3), capabilities=capabilities
    )

    capped = capabilities.model_copy(update={"pix_automatic_max_installments": 6})
    check_payment(Decimal("100.00"), PixAutomaticPayment(method="pix_automatic", installments=6), capabilities=capped)
    with pytest.raises(InstallmentsInvalidError) as cap_error:
        check_payment(
            Decimal("100.00"), PixAutomaticPayment(method="pix_automatic", installments=7), capabilities=capped
        )
    assert cap_error.value.errors == (("payment.installments", "O parcelamento vai até 6x."),)


# --- Checkout, contrato da API e feature flags --------------------------------------------------------------------


@time_machine.travel(datetime(2027, 1, 31, 15, 0, tzinfo=UTC), tick=False)
async def test_checkout_creates_plan_installments_and_api_views(client: httpx.AsyncClient, world: World) -> None:
    # R$ 100,00 em 3x -> 33,34 + 33,33 + 33,33 (sem recado).
    created = await submit(
        client,
        immortal_tier="none",
        message=None,
        nickname=None,
        lines=[{"item_id": "sofa-soneca", "amount": "100.00"}],
        payment=pix_automatic_payment(3),
    )
    assert created.status_code == 201, created.text
    view = OrderView.model_validate_json(created.content)
    assert (view.method, view.installments, view.status) == (PaymentMethod.PIX_AUTOMATIC, 3, OrderStatus.PENDING)
    assert view.pix is not None
    assert view.pix_automatic is not None
    assert view.pix_automatic.status is PixAutoAuthStatus.CREATED
    assert (view.pix_automatic.first_amount, view.pix_automatic.installment_amount) == (
        Decimal("33.34"),
        Decimal("33.33"),
    )
    assert (view.pix_automatic.installments_paid, view.pix_automatic.paid_amount) == (0, Decimal("0.00"))
    assert view.pix_automatic.next_due_date is None
    assert (view.pix_automatic.start_date, view.pix_automatic.finish_date) == (date(2027, 2, 28), date(2027, 4, 10))
    assert [(i.number, i.amount, i.due_date, i.status) for i in view.pix_automatic.installments] == [
        (1, Decimal("33.34"), date(2027, 1, 31), InstallmentStatus.CREATED),
        (2, Decimal("33.33"), date(2027, 2, 28), InstallmentStatus.SCHEDULED),
        (3, Decimal("33.33"), date(2027, 3, 31), InstallmentStatus.SCHEDULED),
    ]

    # Confirmação via rota dev paga a 1ª parcela e ativa a autorização.
    assert (await client.post(f"/api/dev/orders/{view.id}/confirm")).status_code == 204
    followed = OrderView.model_validate_json((await client.get(f"/api/orders/{view.id}")).content)
    assert (followed.status, followed.pix) == (OrderStatus.PAID, None)
    assert followed.pix_automatic is not None
    assert followed.pix_automatic.status is PixAutoAuthStatus.ACTIVE
    assert (followed.pix_automatic.installments_paid, followed.pix_automatic.paid_amount) == (1, Decimal("33.34"))
    assert followed.pix_automatic.next_due_date == date(2027, 2, 28)

    listed = await client.get("/api/admin/orders", headers=ADMIN)
    (admin_order,) = AdminOrdersView.model_validate_json(listed.content).orders
    assert admin_order.pix_automatic == followed.pix_automatic
    assert admin_order.charge_ids == (f"auth_mock_{view.id.hex}", f"pay_mock_{view.id.hex}_p1")
    assert await _stored(world, OrderId(view.id)) is not None


async def test_checkout_rejects_invalid_installment_counts_and_floor(client: httpx.AsyncClient) -> None:
    for bad in ({"method": "pix_automatic", "installments": 1}, {"method": "pix_automatic", "installments": 13}):
        _ = assert_problem(await submit(client, payment=bad), 422, "validation")
    low = await submit(
        client,
        immortal_tier="none",
        message=None,
        nickname=None,
        lines=[{"item_id": "sofa-soneca", "amount": "14.99"}],
        payment=pix_automatic_payment(3),
    )
    _ = assert_problem(low, 422, "installments-invalid")


async def test_idempotency_detects_changed_pix_automatic_installments(client: httpx.AsyncClient) -> None:
    key = str(uuid4())
    first = await submit(client, key=key, payment=pix_automatic_payment(3))
    assert first.status_code == 201
    same = await submit(client, key=key, payment=pix_automatic_payment(3))
    assert same.status_code == 201
    assert order_id_of(same) == order_id_of(first)
    changed = await submit(client, key=key, payment=pix_automatic_payment(6))
    _ = assert_problem(changed, 409, "idempotency-conflict")


def test_feature_flag_and_split_control_pix_automatic_availability(tmp_path: Path) -> None:
    base: dict[str, object] = {"database_path": tmp_path / "nossafase.db"}
    split = (SplitRule(wallet_id="w1", percentual_value=Decimal(10)),)

    # Mock liga por padrão, mas desliga se explicitamente false ou com split.
    assert PaymentMethod.PIX_AUTOMATIC in composition.build_services(Settings.model_validate(base)).capabilities.methods
    assert (
        PaymentMethod.PIX_AUTOMATIC
        not in composition.build_services(
            Settings.model_validate(base | {"pix_automatic_enabled": False})
        ).capabilities.methods
    )
    assert (
        PaymentMethod.PIX_AUTOMATIC
        not in composition.build_services(Settings.model_validate(base | {"asaas_split": split})).capabilities.methods
    )

    # Asaas vem desligado por padrão até ser habilitado explicitamente, e sempre desliga com split.
    asaas_base = base | {"payment_provider": "asaas", "asaas_api_key": SecretStr("x" * 40)}
    assert (
        PaymentMethod.PIX_AUTOMATIC
        not in composition.build_services(Settings.model_validate(asaas_base)).capabilities.methods
    )
    assert (
        PaymentMethod.PIX_AUTOMATIC
        in composition.build_services(
            Settings.model_validate(asaas_base | {"pix_automatic_enabled": True})
        ).capabilities.methods
    )
    assert (
        PaymentMethod.PIX_AUTOMATIC
        not in composition.build_services(
            Settings.model_validate(asaas_base | {"pix_automatic_enabled": True, "asaas_split": split})
        ).capabilities.methods
    )


# --- Webhooks: ordem normal, fora de ordem, recusa, cancelamento, instruções e estornos ---------------------------


async def test_payment_received_then_activated_and_subsequent_installments(
    client: httpx.AsyncClient, world: World
) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    plan = order.pix_automatic
    assert plan is not None
    assert plan.customer_id is not None
    assert plan.authorization_id is not None

    # 1ª parcela chega só com customer_id (sem externalReference), como no Asaas real.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=None,
                payment_id="pay_imm_1",
                customer_id=plan.customer_id,
                value=plan.first_amount,
                kind=PaymentEventKind.PAID,
            )
        )
        is OrderStatus.PAID
    )
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 1
    assert await _emails(world) == sorted(PAYMENT_EMAILS)

    # Ativação chega depois: passa status para active e acorda o worker, sem duplicar e-mail nem mural.
    wakes_before = world.signals.wakes
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=None,
                authorization_id=plan.authorization_id,
                kind=PaymentEventKind.PIX_AUTO_ACTIVATED,
                value=None,
            )
        )
        is None
    )
    assert world.signals.wakes == wakes_before + 1
    active = await _stored(world, order.id)
    assert active.pix_automatic is not None
    assert active.pix_automatic.status is PixAutoAuthStatus.ACTIVE
    assert active.pix_automatic.paid_count == 1
    assert active.pix_automatic.installments[0].payment_id == "pay_imm_1"

    # Valor errado na parcela 2 é ignorado.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                payment_id="pay_p2",
                installment_number=2,
                value=plan.installment_amount - CENT,
                kind=PaymentEventKind.PAID,
            )
        )
        is None
    )
    # Parcelas 2 e 3 pagas normalmente.
    for number in (2, 3):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(
                    order_id=order.id,
                    payment_id=f"pay_p{number}",
                    installment_number=number,
                    value=plan.installment_amount,
                    kind=PaymentEventKind.PAID,
                )
            )
            is None
        )
    done = await _stored(world, order.id)
    assert done.pix_automatic is not None
    assert (done.pix_automatic.paid_count, done.pix_automatic.paid_amount, done.pix_automatic.next_due_date) == (
        3,
        order.total,
        None,
    )
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_activated_before_payment_received_pays_once_and_backfills_payment_id(
    client: httpx.AsyncClient, world: World
) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    plan = order.pix_automatic
    assert plan is not None
    assert plan.authorization_id is not None
    assert plan.customer_id is not None

    # ACTIVATED chega antes do PAYMENT_RECEIVED.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                authorization_id=plan.authorization_id,
                kind=PaymentEventKind.PIX_AUTO_ACTIVATED,
                value=None,
            )
        )
        is OrderStatus.PAID
    )
    mid = await _stored(world, order.id)
    assert mid.status is OrderStatus.PAID
    assert mid.pix_automatic is not None
    assert mid.pix_automatic.status is PixAutoAuthStatus.ACTIVE
    assert mid.pix_automatic.installments[0].status is InstallmentStatus.PAID
    assert mid.pix_automatic.installments[0].payment_id is None
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 1
    assert await _emails(world) == sorted(PAYMENT_EMAILS)

    # Depois chega o PAYMENT_RECEIVED com customer_id e payment_id: preenche payment_id sem duplicar nada.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=None,
                payment_id="pay_imm_tardio",
                customer_id=plan.customer_id,
                value=plan.first_amount,
                kind=PaymentEventKind.PAID,
            )
        )
        is None
    )
    after = await _stored(world, order.id)
    assert after.pix_automatic is not None
    assert after.pix_automatic.installments[0].payment_id == "pay_imm_tardio"
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 1
    assert await _emails(world) == sorted(PAYMENT_EMAILS)


async def test_refused_while_pending_expires_order_without_stopped_emails(world: World) -> None:
    order = await place(world, order_with(pix_automatic_payment(3)))
    plan = order.pix_automatic
    assert plan is not None
    status = await world.payment_events.handle(
        PaymentEventFactory.build(
            order_id=order.id,
            authorization_id=plan.authorization_id,
            kind=PaymentEventKind.PIX_AUTO_REFUSED,
            cancellation_reason="DENIED_BY_BANK",
            value=None,
        )
    )
    assert status is OrderStatus.EXPIRED
    stored = await _stored(world, order.id)
    assert stored.pix_automatic is not None
    assert (stored.pix_automatic.status, stored.pix_automatic.cancellation_reason) == (
        PixAutoAuthStatus.REFUSED,
        "DENIED_BY_BANK",
    )
    assert [i.status for i in stored.pix_automatic.installments[1:]] == [InstallmentStatus.CANCELLED] * 2
    assert await _emails(world) == []


async def test_refused_after_first_payment_keeps_paid_and_notifies_guest_and_couple(world: World) -> None:
    """FAQ #11 do Asaas: a 1ª parcela caiu, mas o banco recusou a recorrência."""
    order = await place(world, order_with(pix_automatic_payment(3)))
    plan = order.pix_automatic
    assert plan is not None
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                payment_id="pay_imm_1",
                installment_number=1,
                value=plan.first_amount,
                kind=PaymentEventKind.PAID,
            )
        )
        is OrderStatus.PAID
    )
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                authorization_id=plan.authorization_id,
                kind=PaymentEventKind.PIX_AUTO_REFUSED,
                cancellation_reason="BANK_REFUSED",
                value=None,
            )
        )
        is None
    )
    stored = await _stored(world, order.id)
    assert stored.status is OrderStatus.PAID
    assert stored.pix_automatic is not None
    assert stored.pix_automatic.status is PixAutoAuthStatus.REFUSED
    assert [i.status for i in stored.pix_automatic.installments] == [
        InstallmentStatus.PAID,
        InstallmentStatus.CANCELLED,
        InstallmentStatus.CANCELLED,
    ]
    assert await _emails(world) == sorted([*PAYMENT_EMAILS, EmailKind.PIX_AUTO_STOPPED, EmailKind.PIX_AUTO_ALERT])


async def test_cancelled_midway_and_expired_webhooks(world: World) -> None:
    # Cancelado no meio (pago com parcelas restantes): avisa convidado e casal.
    mid = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
    assert mid.pix_automatic is not None
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=mid.id,
                authorization_id=mid.pix_automatic.authorization_id,
                kind=PaymentEventKind.PIX_AUTO_CANCELLED,
                cancellation_reason="PAYER_REQUESTED",
                value=None,
            )
        )
        is None
    )
    mid_after = await _stored(world, mid.id)
    assert mid_after.status is OrderStatus.PAID
    assert mid_after.pix_automatic is not None
    assert mid_after.pix_automatic.status is PixAutoAuthStatus.CANCELLED
    assert mid_after.pix_automatic.cancellation_reason == "PAYER_REQUESTED"
    assert [i.status for i in mid_after.pix_automatic.installments] == [
        InstallmentStatus.PAID,
        InstallmentStatus.CANCELLED,
        InstallmentStatus.CANCELLED,
    ]
    assert EmailKind.PIX_AUTO_STOPPED in await _emails(world)
    assert EmailKind.PIX_AUTO_ALERT in await _emails(world)

    # Cancelado enquanto pendente -> expira pedido.
    pending_cancel = await place(world, order_with(pix_automatic_payment(2)))
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=pending_cancel.id, kind=PaymentEventKind.PIX_AUTO_CANCELLED, value=None)
        )
        is OrderStatus.EXPIRED
    )

    # Expirado enquanto pendente -> expira pedido.
    pending_exp = await place(world, order_with(pix_automatic_payment(2)))
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=pending_exp.id, kind=PaymentEventKind.PIX_AUTO_EXPIRED, value=None)
        )
        is OrderStatus.EXPIRED
    )

    # Expirado após fim do plano (já pago) -> permanece pago, autorização vira expired.
    finished = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(2))))
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=finished.id, kind=PaymentEventKind.PIX_AUTO_EXPIRED, value=None)
        )
        is None
    )
    finished_after = await _stored(world, finished.id)
    assert finished_after.status is OrderStatus.PAID
    assert finished_after.pix_automatic is not None
    assert finished_after.pix_automatic.status is PixAutoAuthStatus.EXPIRED


async def test_instruction_webhooks_scheduled_refused_and_cancelled(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
    await world.orders.mark_installment_created(order.id, 2, payment_id="pay_p2")
    await world.orders.mark_installment_created(order.id, 3, payment_id="pay_p3")

    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=None,
                payment_id="pay_p2",
                instruction_id="inst_2",
                kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED,
                value=None,
            )
        )
        is None
    )
    with caplog.at_level(logging.WARNING):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(
                    order_id=None,
                    payment_id="pay_p2",
                    instruction_id="inst_2",
                    kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED,
                    value=None,
                )
            )
            is None
        )
    assert "pix_auto_installment_missed" in caplog.text
    assert EmailKind.PIX_AUTO_ALERT in await _emails(world)

    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=None,
                payment_id="pay_p3",
                instruction_id="inst_3",
                kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED,
                value=None,
            )
        )
        is None
    )
    stored = await _stored(world, order.id)
    assert stored.pix_automatic is not None
    p2, p3 = stored.pix_automatic.installments[1], stored.pix_automatic.installments[2]
    assert (p2.status, p2.instruction_id) == (InstallmentStatus.REFUSED, "inst_2")
    assert (p3.status, p3.instruction_id) == (InstallmentStatus.CANCELLED, "inst_3")

    # Instrução cancelada atrasada não desfaz parcela 1 já paga.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                installment_number=1,
                kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED,
                value=None,
            )
        )
        is None
    )
    assert (await _stored(world, order.id)).pix_automatic is not None
    reloaded = await _stored(world, order.id)
    assert reloaded.pix_automatic is not None
    assert reloaded.pix_automatic.installments[0].status is InstallmentStatus.PAID


async def test_partial_and_full_refunds_on_pix_automatic(
    client: httpx.AsyncClient, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
    plan = order.pix_automatic
    assert plan is not None
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                payment_id="pay_p2",
                installment_number=2,
                value=plan.installment_amount,
                kind=PaymentEventKind.PAID,
            )
        )
        is None
    )

    # Estorno só da parcela 1: pedido continua pago, mural continua no ar.
    with caplog.at_level(logging.WARNING):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(
                    order_id=order.id,
                    payment_id=f"pay_imm_{order.id.hex}",
                    installment_number=1,
                    value=plan.first_amount,
                    kind=PaymentEventKind.REFUNDED,
                )
            )
            is None
        )
    assert "pix_auto_partial_refund" in caplog.text
    mid = await _stored(world, order.id)
    assert mid.status is OrderStatus.PAID
    assert mid.pix_automatic is not None
    assert mid.pix_automatic.installments[0].status is InstallmentStatus.REFUNDED
    assert mid.pix_automatic.installments[0].returned_at is not None
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 1
    assert EmailKind.REFUND_DONE not in await _emails(world)

    # Estorno da parcela 2 (última paga): pedido inteiro vira refunded, mural sai, parcela 3 é cancelada.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id,
                payment_id="pay_p2",
                installment_number=2,
                value=plan.installment_amount,
                kind=PaymentEventKind.REFUNDED,
            )
        )
        is OrderStatus.REFUNDED
    )
    final = await _stored(world, order.id)
    assert final.status is OrderStatus.REFUNDED
    assert final.pix_automatic is not None
    assert [i.status for i in final.pix_automatic.installments] == [
        InstallmentStatus.REFUNDED,
        InstallmentStatus.REFUNDED,
        InstallmentStatus.CANCELLED,
    ]
    assert (await client.get("/api/mural")).text.count(NICKNAME) == 0
    assert EmailKind.REFUND_DONE in await _emails(world)


async def test_save_charge_does_not_downgrade_active_status(world: World, gateway: PixAutoGateway) -> None:
    async def activate_meanwhile(order: Order) -> None:
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.PIX_AUTO_ACTIVATED, value=None)
            )
            is OrderStatus.PAID
        )

    gateway.before_charge = activate_meanwhile
    order = await place(world, order_with(pix_automatic_payment(3)))
    assert order.status is OrderStatus.PAID
    assert order.pix is None
    assert order.pix_automatic is not None
    assert order.pix_automatic.status is PixAutoAuthStatus.ACTIVE
    assert order.pix_automatic.authorization_id == f"auth_mock_{order.id.hex}"


# --- Worker de agendamento das parcelas recorrentes ---------------------------------------------------------------


async def test_worker_schedules_installments_only_within_lead_window_and_retries_outages(
    world: World, gateway: PixAutoGateway, caplog: pytest.LogCaptureFixture
) -> None:
    start = datetime(2027, 5, 1, 15, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False):
        paid_order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
        pending_order = await place(world, order_with(pix_automatic_payment(3)))
        cancelled_order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
        _ = await world.admin.cancel_pix_automatic(cancelled_order.id)

    # Parcela 2 vence em 2027-06-01; janela de 7 dias abre em 2027-05-25.
    too_early = datetime(2027, 5, 24, 15, 0, tzinfo=UTC)
    with time_machine.travel(too_early, tick=False):
        assert await world.pix_auto_worker.process_due() == 0
        assert gateway.created_log == []

    # Na abertura da janela, se o gateway falhar, fica scheduled e sai da vez por alguns minutos.
    window_open = datetime(2027, 5, 25, 15, 0, tzinfo=UTC)
    gateway.fail_installment = True
    with time_machine.travel(window_open, tick=False), caplog.at_level(logging.WARNING):
        assert await world.pix_auto_worker.process_due() == 1
    assert "pix_auto_installment_postponed" in caplog.text
    still_scheduled = await _stored(world, paid_order.id)
    assert still_scheduled.pix_automatic is not None
    assert still_scheduled.pix_automatic.installments[1].status is InstallmentStatus.SCHEDULED

    gateway.fail_installment = False
    with time_machine.travel(window_open + timedelta(minutes=4), tick=False):
        assert await world.pix_auto_worker.process_due() == 0
    with time_machine.travel(window_open + timedelta(minutes=5), tick=False):
        assert await world.pix_auto_worker.process_due() == 1
        assert await world.pix_auto_worker.process_due() == 0
    assert gateway.created_log == [(paid_order.id, 2)]
    updated = await _stored(world, paid_order.id)
    assert updated.pix_automatic is not None
    assert updated.pix_automatic.installments[1].status is InstallmentStatus.CREATED
    assert updated.pix_automatic.installments[1].payment_id == f"pay_mock_{paid_order.id.hex}_p2"
    # Pendente e cancelado nunca são cobrados.
    assert pending_order.id not in {oid for oid, _ in gateway.created_log}
    assert cancelled_order.id not in {oid for oid, _ in gateway.created_log}
    assert PIX_AUTO_SCHEDULE_LEAD_DAYS == 7


async def test_worker_run_survives_storage_error_and_wakes(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: asyncio.Queue[None] = asyncio.Queue()

    async def broken(**_kwargs: object) -> tuple[()]:
        await calls.put(None)
        raise StorageError

    monkeypatch.setattr(world.orders, "due_pix_automatic_installments", broken)
    task = asyncio.create_task(world.pix_auto_worker.run())
    async with asyncio.timeout(5):
        await calls.get()
        world.pix_auto_signal.wake()
        await calls.get()
    _ = task.cancel()
    _ = await asyncio.wait([task])


# --- Painel admin: cancelamento, resumo financeiro (received_total) e anonimização -------------------------------


async def test_admin_cancel_pix_automatic_and_error_cases(
    client: httpx.AsyncClient, world: World, gateway: PixAutoGateway
) -> None:
    # Pedido inexistente -> 404.
    _ = assert_problem(
        await client.delete(f"/api/admin/orders/{uuid4()}/pix-automatic", headers=ADMIN), 404, "not-found"
    )

    # Pedido Pix comum -> 409 pix-automatic-unavailable.
    regular = await place(world)
    _ = assert_problem(
        await client.delete(f"/api/admin/orders/{regular.id}/pix-automatic", headers=ADMIN),
        409,
        "pix-automatic-unavailable",
    )

    # Gateway fora do ar -> 503 sem alterar o banco.
    order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
    gateway.fail_cancel = True
    _ = assert_problem(
        await client.delete(f"/api/admin/orders/{order.id}/pix-automatic", headers=ADMIN),
        503,
        "payment-unavailable",
    )
    still_active = await _stored(world, order.id)
    assert still_active.pix_automatic is not None
    assert still_active.pix_automatic.status is PixAutoAuthStatus.ACTIVE

    # Cancelamento com sucesso em pedido pago: chama gateway, cancela agendadas e avisa o convidado.
    gateway.fail_cancel = False
    cancelled = await client.delete(f"/api/admin/orders/{order.id}/pix-automatic", headers=ADMIN)
    assert cancelled.status_code == 200, cancelled.text
    view = AdminOrderView.model_validate_json(cancelled.content)
    assert view.pix_automatic is not None
    assert view.pix_automatic.status is PixAutoAuthStatus.CANCELLED
    assert view.pix_automatic.next_due_date is None
    assert [i.status for i in view.pix_automatic.installments] == [
        InstallmentStatus.PAID,
        InstallmentStatus.CANCELLED,
        InstallmentStatus.CANCELLED,
    ]
    assert gateway.cancelled_authorizations == [f"auth_mock_{order.id.hex}"]
    assert EmailKind.PIX_AUTO_STOPPED in await _emails(world)
    assert EmailKind.PIX_AUTO_ALERT not in await _emails(world)

    # Repetir quando já cancelado -> 409.
    _ = assert_problem(
        await client.delete(f"/api/admin/orders/{order.id}/pix-automatic", headers=ADMIN),
        409,
        "pix-automatic-unavailable",
    )

    # Webhook de cancelamento que chega depois do admin não gera alerta repetido.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.PIX_AUTO_CANCELLED, value=None)
        )
        is None
    )
    assert EmailKind.PIX_AUTO_ALERT not in await _emails(world)

    # Cancelar pedido pendente -> expira o pedido e não manda PIX_AUTO_STOPPED.
    pending = await place(world, order_with(pix_automatic_payment(2)))
    pending_cancel = await client.delete(f"/api/admin/orders/{pending.id}/pix-automatic", headers=ADMIN)
    assert pending_cancel.status_code == 200
    pending_after = await _stored(world, pending.id)
    assert (pending_after.status, pending_after.pix) == (OrderStatus.EXPIRED, None)


async def test_summary_received_total_tracks_actual_cash_received(client: httpx.AsyncClient, world: World) -> None:
    # 1 pedido Pix comum pago (R$ 321,00) + 1 Pix Automático em 3x de R$ 300,00 (sem recado -> 3x R$ 100,00).
    regular = await place(world)
    assert (
        await world.payment_events.handle(PaymentEventFactory.build(order_id=regular.id, value=regular.total))
        is OrderStatus.PAID
    )

    cmd = order_with(
        pix_automatic_payment(3),
        immortal_tier="none",
        message=None,
        nickname=None,
        lines=[{"item_id": "sofa-soneca", "amount": "300.00"}],
    )
    auto = await _pay_and_activate(world, await place(world, cmd))

    summary_1 = as_object(await client.get("/api/admin/summary", headers=ADMIN))
    assert (summary_1["paid_total"], summary_1["received_total"]) == ("621.00", "421.00")

    # Parcela 2 paga -> received_total sobe R$ 100,00.
    _ = await world.payment_events.handle(
        PaymentEventFactory.build(order_id=auto.id, payment_id="pay_p2", installment_number=2, value=Decimal("100.00"))
    )
    summary_2 = as_object(await client.get("/api/admin/summary", headers=ADMIN))
    assert (summary_2["paid_total"], summary_2["received_total"]) == ("621.00", "521.00")

    # Parcela 1 estornada (parcial) -> paid_total segue 621,00, received_total cai para 421,00.
    _ = await world.payment_events.handle(
        PaymentEventFactory.build(
            order_id=auto.id,
            payment_id=f"pay_imm_{auto.id.hex}",
            installment_number=1,
            value=Decimal("100.00"),
            kind=PaymentEventKind.REFUNDED,
        )
    )
    summary_3 = as_object(await client.get("/api/admin/summary", headers=ADMIN))
    assert (summary_3["paid_total"], summary_3["received_total"]) == ("621.00", "421.00")

    # Parcela 2 estornada -> pedido inteiro estornado -> volta a contar só o Pix comum (321,00).
    _ = await world.payment_events.handle(
        PaymentEventFactory.build(
            order_id=auto.id,
            payment_id="pay_p2",
            installment_number=2,
            value=Decimal("100.00"),
            kind=PaymentEventKind.REFUNDED,
        )
    )
    summary_4 = as_object(await client.get("/api/admin/summary", headers=ADMIN))
    assert (summary_4["paid_total"], summary_4["received_total"], summary_4["refunded_orders"]) == (
        "321.00",
        "321.00",
        1,
    )


async def test_anonymizing_pix_automatic_keeps_installments_and_clears_customer_when_inactive(
    client: httpx.AsyncClient, world: World
) -> None:
    active = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(3))))
    erased_active = await world.admin.anonymize(active.id)
    assert erased_active.pix_automatic is not None
    # Enquanto ativo, customer_id permanece para o worker criar as próximas parcelas.
    assert erased_active.pix_automatic.customer_id is not None
    assert len(erased_active.pix_automatic.installments) == 3

    # Ao cancelar depois de anonimizado, customer_id é limpo também.
    cancelled = await client.delete(f"/api/admin/orders/{active.id}/pix-automatic", headers=ADMIN)
    assert cancelled.status_code == 200
    after_cancel = await _stored(world, active.id)
    assert after_cancel.pix_automatic is not None
    assert after_cancel.pix_automatic.customer_id is None

    # Já inativo antes da anonimização: customer_id sai na hora.
    inactive = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(2))))
    _ = await world.admin.cancel_pix_automatic(inactive.id)
    erased_inactive = await world.admin.anonymize(inactive.id)
    assert erased_inactive.pix_automatic is not None
    assert erased_inactive.pix_automatic.customer_id is None


async def test_webhook_edge_cases_and_idempotency(world: World, caplog: pytest.LogCaptureFixture) -> None:
    order = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(2))))
    plan = order.pix_automatic
    assert plan is not None

    # Duplicatas e parcelas desconhecidas não mudam nada.
    for event in (
        PaymentEventFactory.build(order_id=order.id, payment_id="pay_desconhecido", value=plan.first_amount),
        PaymentEventFactory.build(order_id=order.id, installment_number=9, value=plan.installment_amount),
        PaymentEventFactory.build(
            order_id=order.id, payment_id="pay_imm_x", installment_number=1, value=plan.first_amount
        ),
        PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.IGNORED, value=None),
        PaymentEventFactory.build(
            order_id=order.id,
            payment_id="pay_inexistente",
            kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED,
            value=None,
        ),
        PaymentEventFactory.build(
            order_id=order.id,
            installment_number=2,
            instruction_id=None,
            kind=PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED,
            value=None,
        ),
        PaymentEventFactory.build(order_id=order.id, installment_number=2, kind=PaymentEventKind.REFUNDED, value=None),
        PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.EXPIRED, value=None),
    ):
        assert await world.payment_events.handle(event) is None

    # Pagar parcela 2 duas vezes: a segunda é ignorada.
    for _ in range(2):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(
                    order_id=order.id, payment_id="pay_p2", installment_number=2, value=plan.installment_amount
                )
            )
            is None
        )

    # Cancelar autorização quando todas as parcelas já foram pagas não dispara e-mails de interrupção.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.PIX_AUTO_CANCELLED, value=None)
        )
        is None
    )
    assert EmailKind.PIX_AUTO_STOPPED not in await _emails(world)
    assert EmailKind.PIX_AUTO_ALERT not in await _emails(world)

    # Estorno sem código nem número, com duas parcelas pagas do mesmo valor: não dá para saber qual voltou.
    nameless = PaymentEventFactory.build(
        order_id=order.id, payment_id=None, value=plan.first_amount, kind=PaymentEventKind.REFUNDED
    )
    assert await world.payment_events.handle(nameless) is None
    stored = await _stored(world, order.id)
    assert stored.pix_automatic is not None
    assert stored.pix_automatic.paid_count == 2
    second_back = PaymentEventFactory.build(order_id=order.id, payment_id="pay_p2", kind=PaymentEventKind.REFUNDED)
    assert await world.payment_events.handle(second_back) is None
    # Restou uma só parcela paga: aí não há dúvida.
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(
                order_id=order.id, payment_id=None, installment_number=None, value=None, kind=PaymentEventKind.DISPUTED
            )
        )
        is OrderStatus.REFUNDED
    )
    assert EmailKind.REFUND_DONE not in await _emails(world)

    # Eventos de pagamento e ativação depois do estorno são ignorados (e avisam no log).
    with caplog.at_level(logging.WARNING):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(order_id=order.id, installment_number=1, value=plan.first_amount)
            )
            is None
        )
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(order_id=order.id, kind=PaymentEventKind.PIX_AUTO_ACTIVATED, value=None)
            )
            is None
        )
    assert "paid_event_after_refund" in caplog.text


async def test_pending_failures_duplicate_refusal_and_anonymized_refusal(world: World) -> None:
    # Pedido pendente recebe PAYMENT_OVERDUE (EXPIRED) e estorno ignorado.
    exp = await place(world, order_with(pix_automatic_payment(2)))
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=exp.id, kind=PaymentEventKind.REFUNDED, value=None)
        )
        is None
    )
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=exp.id, kind=PaymentEventKind.EXPIRED, value=None)
        )
        is OrderStatus.EXPIRED
    )
    # PIX_AUTO_REFUSED sobre pedido já expirado apenas marca autorização como refused (e repetir é no-op).
    for _ in range(2):
        assert (
            await world.payment_events.handle(
                PaymentEventFactory.build(order_id=exp.id, kind=PaymentEventKind.PIX_AUTO_REFUSED, value=None)
            )
            is None
        )

    # Pedido pendente recebe DECLINED.
    dec = await place(world, order_with(pix_automatic_payment(2)))
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=dec.id, kind=PaymentEventKind.DECLINED, value=None)
        )
        is OrderStatus.DECLINED
    )

    # Pedido pago e anonimizado que tem autorização recusada: só o casal recebe PIX_AUTO_ALERT.
    anon = await _pay_and_activate(world, await place(world, order_with(pix_automatic_payment(2))))
    _ = await world.admin.anonymize(anon.id)
    assert (
        await world.payment_events.handle(
            PaymentEventFactory.build(order_id=anon.id, kind=PaymentEventKind.PIX_AUTO_REFUSED, value=None)
        )
        is None
    )
    due = await world.outbox.due_emails(now=datetime.now(UTC) + timedelta(minutes=1), limit=50)
    assert [email.kind for email in due if email.order_id == anon.id] == [EmailKind.PIX_AUTO_ALERT]
