from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Final

import httpx
import pytest
import time_machine
from hypothesis import given
from hypothesis import strategies as st
from pydantic import SecretStr

from app.domain.errors import PaymentAmbiguousError, PaymentUnavailableError
from app.domain.models import Boleto, BoletoPayment, PaymentMethod
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.payments.dates import SAO_PAULO, boleto_due_date
from tests.factories import VALID_CPF, OrderFactory, PlaceOrderFactory
from tests.fake_http import FakeHttp, Reply, body_of, errors, number_text, reply

if TYPE_CHECKING:
    from app.domain.models import Charge, Order, PaymentCapabilities

pytestmark = pytest.mark.anyio

PAYMENTS: Final = "POST /v3/payments"
SEARCH: Final = "GET /v3/payments"
LINE_ROUTE: Final = "GET /v3/payments/pay_1/identificationField"
IP: Final = "203.0.113.7"
LINE: Final = "00190000090275928800021932978170187890000032100"
BARCODE: Final = "00191878900000321000000002759288002193297817"
LINE_BODY: Final = {"identificationField": LINE, "nossoNumero": "6543", "barCode": BARCODE}
CREATED: Final = {"id": "pay_1", "installment": None, "status": "PENDING", "dueDate": "2027-05-07"}


def _gateway(capabilities: PaymentCapabilities, **replies: Reply) -> tuple[FakeHttp, AsaasPaymentGateway]:
    """As respostas seguem o caminho feliz, menos as que o teste trocar."""
    api = FakeHttp(
        {
            "POST /v3/customers": [reply(200, {"id": "cus_1"})],
            PAYMENTS: [replies.get("payments", reply(200, CREATED))],
            SEARCH: [replies.get("search", reply(200, {"data": []}))],
            LINE_ROUTE: [replies.get("line", reply(200, LINE_BODY))],
        }
    )
    gateway = AsaasPaymentGateway(
        client=api.client(),
        base_url="https://api-sandbox.asaas.com",
        api_key=SecretStr("chave-de-teste-do-asaas"),
        capabilities=capabilities,
    )
    return api, gateway


def _order() -> Order:
    return OrderFactory.build(method=PaymentMethod.BOLETO)


async def _charge(gateway: AsaasPaymentGateway, order: Order) -> Charge:
    command = PlaceOrderFactory.build(payment=BoletoPayment(method="boleto"))
    return await gateway.create_charge(order, command, client_ip=IP)


# Em São Paulo ainda é terça, dia 4.
@time_machine.travel(datetime(2027, 5, 5, 2, 30, tzinfo=UTC), tick=False)
async def test_boleto_charge(capabilities: PaymentCapabilities) -> None:
    api, gateway = _gateway(capabilities)
    order = _order()
    charge = await _charge(gateway, order)
    assert (charge.payment_id, charge.installment_id) == ("pay_1", None)
    assert charge.boleto == Boleto(digitable_line=LINE, barcode=BARCODE, due_date=date(2027, 5, 7))
    assert charge.pix is None
    assert charge.cards == ()

    _, payment, line = api.requests
    assert body_of(payment) == {
        "customer": "cus_1",
        "billingType": "BOLETO",
        "dueDate": "2027-05-07",
        "daysAfterDueDateToRegistrationCancellation": 5,
        "externalReference": str(order.id),
        "description": "Presente de casamento - John & Laila",
        "value": 321,
    }
    assert number_text(payment, "value") == "321.00"
    assert line.content == b""


@time_machine.travel(datetime(2027, 5, 5, 15, 0, tzinfo=UTC), tick=False)
async def test_boleto_is_never_due_on_a_weekend(capabilities: PaymentCapabilities) -> None:
    """Quarta mais três dias cai no sábado."""
    api, gateway = _gateway(capabilities)
    _ = await _charge(gateway, _order())
    (request,) = api.sent(PAYMENTS)
    assert body_of(request)["dueDate"] == "2027-05-10"


@pytest.mark.parametrize(
    "line",
    [
        reply(404),
        reply(500),
        reply(200, {}),
        reply(200, LINE_BODY | {"identificationField": "00190.00009 02759.288000"}),
        reply(200, LINE_BODY | {"barCode": None}),
        reply(200, LINE_BODY | {"barCode": BARCODE[:-1]}),
        httpx.Response(200, text="não é JSON"),
        httpx.ReadTimeout("demorou"),
        httpx.ConnectError("sem rede"),
    ],
)
async def test_a_missing_line_does_not_lose_the_charge(capabilities: PaymentCapabilities, line: Reply) -> None:
    _, gateway = _gateway(capabilities, line=line)
    charge = await _charge(gateway, _order())
    assert charge.payment_id == "pay_1"
    assert charge.boleto is None


@pytest.mark.parametrize("due_date", [None, "", "07/05/2027", "2027-02-30"])
async def test_an_unreadable_due_date_does_not_lose_the_charge(
    capabilities: PaymentCapabilities, caplog: pytest.LogCaptureFixture, due_date: str | None
) -> None:
    _, gateway = _gateway(capabilities, payments=reply(200, CREATED | {"dueDate": due_date}))
    charge = await _charge(gateway, _order())
    assert charge.payment_id == "pay_1"
    assert charge.boleto is None
    assert [vars(record)["operation"] for record in caplog.records] == ["boleto"]


async def test_a_refused_boleto_is_not_a_card_decline(capabilities: PaymentCapabilities) -> None:
    _, gateway = _gateway(capabilities, payments=errors("invalid_cpfCnpj"))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _charge(gateway, _order())
    assert not caught.value.charge_possible


async def test_a_boleto_without_an_answer_is_ambiguous(capabilities: PaymentCapabilities) -> None:
    api, gateway = _gateway(capabilities, payments=httpx.ReadTimeout("demorou"))
    with pytest.raises(PaymentAmbiguousError):
        _ = await _charge(gateway, _order())
    assert api.sent(LINE_ROUTE) == []


async def test_find_charge_brings_the_boleto(capabilities: PaymentCapabilities) -> None:
    deleted = CREATED | {"id": "pay_0", "deleted": True}
    api, gateway = _gateway(capabilities, search=reply(200, {"data": [deleted, CREATED]}))
    order = _order()
    charge = await gateway.find_charge(order)
    assert charge is not None
    assert charge.payment_id == "pay_1"
    # O vencimento é o da cobrança encontrada, e não o que uma cobrança de hoje teria.
    assert charge.boleto == Boleto(digitable_line=LINE, barcode=BARCODE, due_date=date(2027, 5, 7))
    (request,) = api.sent(SEARCH)
    assert request.url.params["externalReference"] == str(order.id)
    assert api.sent(PAYMENTS) == []


async def test_find_charge_without_the_line_still_finds_the_boleto(capabilities: PaymentCapabilities) -> None:
    _, gateway = _gateway(capabilities, search=reply(200, {"data": [CREATED]}), line=reply(500))
    charge = await gateway.find_charge(_order())
    assert charge is not None
    assert (charge.payment_id, charge.boleto) == ("pay_1", None)


async def test_find_charge_without_a_boleto(capabilities: PaymentCapabilities) -> None:
    api, gateway = _gateway(capabilities)
    assert await gateway.find_charge(_order()) is None
    assert api.sent(LINE_ROUTE) == []


async def test_boleto_failures_are_logged_without_personal_data(
    capabilities: PaymentCapabilities, caplog: pytest.LogCaptureFixture
) -> None:
    _, gateway = _gateway(capabilities, line=errors("invalid_action"))
    _ = await _charge(gateway, _order())
    logged = "".join(str(vars(record)) for record in caplog.records)
    assert "invalid_action" in logged
    assert VALID_CPF not in logged


@pytest.mark.parametrize(
    ("now", "due"),
    [
        pytest.param(datetime(2027, 5, 3, 15, tzinfo=UTC), date(2027, 5, 6), id="segunda"),
        pytest.param(datetime(2027, 5, 4, 15, tzinfo=UTC), date(2027, 5, 7), id="terça"),
        pytest.param(datetime(2027, 5, 5, 15, tzinfo=UTC), date(2027, 5, 10), id="quarta cairia no sábado"),
        pytest.param(datetime(2027, 5, 6, 15, tzinfo=UTC), date(2027, 5, 10), id="quinta cairia no domingo"),
        pytest.param(datetime(2027, 5, 7, 15, tzinfo=UTC), date(2027, 5, 10), id="sexta"),
        pytest.param(datetime(2027, 5, 8, 15, tzinfo=UTC), date(2027, 5, 11), id="sábado"),
        # Em UTC já é quarta; em São Paulo o dia só vira às 3h.
        pytest.param(datetime(2027, 5, 5, 2, 59, 59, tzinfo=UTC), date(2027, 5, 7), id="um segundo antes da virada"),
        pytest.param(datetime(2027, 5, 5, 3, tzinfo=UTC), date(2027, 5, 10), id="na virada"),
        pytest.param(datetime(2026, 12, 30, 15, tzinfo=UTC), date(2027, 1, 4), id="virada do ano"),
    ],
)
def test_boleto_due_date(now: datetime, due: date) -> None:
    assert boleto_due_date(now) == due


@given(st.integers(min_value=0, max_value=10 * 365 * 24 * 60))
def test_boleto_always_leaves_three_days_and_ends_on_a_weekday(minutes: int) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes)
    due = boleto_due_date(now)
    assert due.weekday() < 5
    assert 3 <= (due - now.astimezone(SAO_PAULO).date()).days <= 5
