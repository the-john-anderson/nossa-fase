"""Pix Automático na API HTTP do Asaas: autorização, recuperação de QR, parcelas, cancelamento e webhooks."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Final
from uuid import UUID

import httpx
import pytest
import time_machine
from pydantic import SecretStr

from app.domain.errors import PayerRejectedError, PaymentAmbiguousError, PaymentUnavailableError
from app.domain.models import (
    InstallmentStatus,
    Order,
    OrderInstallment,
    PaymentCapabilities,
    PaymentEventKind,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticPayment,
    PixAutomaticPlan,
)
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.payments.asaas_webhook import parse_webhook
from tests.factories import VALID_CPF, OrderFactory, PlaceOrderFactory
from tests.fake_http import FakeHttp, Reply, body_of, errors, number_text, reply

if TYPE_CHECKING:
    from app.domain.models import Charge

pytestmark = pytest.mark.anyio

CUSTOMERS: Final = "POST /v3/customers"
AUTHORIZATIONS: Final = "POST /v3/pix/automatic/authorizations"
AUTH_GET: Final = "GET /v3/pix/automatic/authorizations/auth_1"
AUTH_DELETE: Final = "DELETE /v3/pix/automatic/authorizations/auth_1"
PAYMENTS: Final = "POST /v3/payments"
SEARCH: Final = "GET /v3/payments"
CUSTOMER_SEARCH: Final = "GET /v3/customers"
AUTH_SEARCH: Final = "GET /v3/pix/automatic/authorizations"
IP: Final = "203.0.113.7"

AUTH_RESPONSE: Final = {
    "id": "auth_1",
    "status": "CREATED",
    "contractId": "0198a5b2111170008000000000000001",
    "customerId": "cus_1",
    "startDate": "2027-06-01",
    "finishDate": "2027-08-11",
    "payload": "000201010212pixauto",
    "encodedImage": "iVBORw0KGgo=",
    "immediateQrCode": {
        "conciliationIdentifier": "conc_1",
        "expirationDate": "2027-05-02 23:59:59",
    },
}


def _gateway(capabilities: PaymentCapabilities, **replies: Reply) -> tuple[FakeHttp, AsaasPaymentGateway]:
    api = FakeHttp(
        {
            CUSTOMERS: [replies.get("customers", reply(200, {"id": "cus_1"}))],
            AUTHORIZATIONS: [replies.get("authorizations", reply(200, AUTH_RESPONSE))],
            AUTH_GET: [replies.get("auth_get", reply(200, AUTH_RESPONSE))],
            AUTH_DELETE: [replies.get("auth_delete", reply(200, {"id": "auth_1", "status": "CANCELLED"}))],
            PAYMENTS: [replies.get("payments", reply(200, {"id": "pay_p2", "status": "PENDING"}))],
            SEARCH: [replies.get("search", reply(200, {"data": []}))],
            CUSTOMER_SEARCH: [replies.get("customer_search", reply(200, {"data": []}))],
            AUTH_SEARCH: [replies.get("auth_search", reply(200, {"data": []}))],
        }
    )
    gateway = AsaasPaymentGateway(
        client=api.client(),
        base_url="https://api-sandbox.asaas.com",
        api_key=SecretStr("chave-de-teste-do-asaas"),
        capabilities=capabilities,
    )
    return api, gateway


def _order(*, authorization_id: str | None = None, customer_id: str | None = None) -> Order:
    plan = PixAutomaticPlan(
        authorization_id=authorization_id,
        status=PixAutoAuthStatus.ACTIVE if authorization_id else PixAutoAuthStatus.CREATED,
        conciliation_id="conc_1" if authorization_id else None,
        customer_id=customer_id,
        start_date=date(2027, 6, 1),
        finish_date=date(2027, 8, 11),
        first_amount=Decimal("107.00"),
        installment_amount=Decimal("107.00"),
        installments=(
            OrderInstallment(
                number=1, amount=Decimal("107.00"), due_date=date(2027, 5, 1), status=InstallmentStatus.CREATED
            ),
            OrderInstallment(
                number=2, amount=Decimal("107.00"), due_date=date(2027, 6, 1), status=InstallmentStatus.SCHEDULED
            ),
            OrderInstallment(
                number=3, amount=Decimal("107.00"), due_date=date(2027, 7, 1), status=InstallmentStatus.SCHEDULED
            ),
        ),
    )
    return OrderFactory.build(method=PaymentMethod.PIX_AUTOMATIC, installments=3, pix_automatic=plan)


async def _charge(gateway: AsaasPaymentGateway, order: Order) -> Charge:
    command = PlaceOrderFactory.build(payment=PixAutomaticPayment(method="pix_automatic", installments=3))
    return await gateway.create_charge(order, command, client_ip=IP)


async def test_create_pix_automatic_authorization_sends_exact_payload(capabilities: PaymentCapabilities) -> None:
    api, gateway = _gateway(capabilities)
    order = _order()
    charge = await _charge(gateway, order)

    assert charge.payment_id == "auth_1"
    assert charge.installment_id is None
    assert charge.pix is not None
    assert charge.pix.copy_paste == "000201010212pixauto"
    assert charge.pix.qr_code_base64 == "iVBORw0KGgo="
    assert charge.pix.expires_at == datetime(2027, 5, 3, 2, 59, 59, tzinfo=UTC)
    assert charge.pix_automatic is not None
    assert (
        charge.pix_automatic.authorization_id,
        charge.pix_automatic.conciliation_id,
        charge.pix_automatic.customer_id,
        charge.pix_automatic.status,
    ) == ("auth_1", "conc_1", "cus_1", PixAutoAuthStatus.CREATED)

    _, request = api.requests
    assert body_of(request) == {
        "customerId": "cus_1",
        "frequency": "MONTHLY",
        "contractId": order.id.hex,
        "startDate": "2027-06-01",
        "finishDate": "2027-08-11",
        "value": 107,
        "description": "Presente Nossa Fase (3x)",
        "paymentCreationMode": "MANUAL",
        "retryPolicy": "NOT_ALLOWED",
        "immediateQrCode": {
            "originalValue": 107,
            "expirationSeconds": 86400,
            "description": "Parcela 1/3 - Nossa Fase",
        },
    }
    assert number_text(request, "value") == "107.00"
    assert number_text(request, "originalValue") == "107.00"


@time_machine.travel(datetime(2027, 5, 1, 12, 0, tzinfo=UTC), tick=False)
async def test_missing_qr_or_expiration_date_is_handled_and_recoverable(capabilities: PaymentCapabilities) -> None:
    # Sem expirationDate -> usa expirationSeconds.
    no_exp = AUTH_RESPONSE | {"immediateQrCode": {"conciliationIdentifier": "conc_1", "expirationSeconds": 3600}}
    _, gw_exp = _gateway(capabilities, authorizations=reply(200, no_exp))
    charge_exp = await _charge(gw_exp, _order())
    assert charge_exp.pix is not None
    assert charge_exp.pix.expires_at == datetime(2027, 5, 1, 13, 0, tzinfo=UTC)

    # Sem payload/encodedImage -> charge.pix é None, e find_charge busca em GET /authorizations/{auth_id}.
    without_qr = AUTH_RESPONSE | {"payload": None, "encodedImage": None}
    api, gw = _gateway(capabilities, authorizations=reply(200, without_qr))
    order = _order()
    created = await _charge(gw, order)
    assert created.pix is None
    assert created.pix_automatic is not None

    # Com authorization_id gravado -> recupera o QR Code!
    stored = _order(authorization_id="auth_1", customer_id="cus_1")
    recovered = await gw.find_charge(stored)
    assert recovered is not None
    assert recovered.pix is not None
    assert recovered.pix.copy_paste == "000201010212pixauto"
    assert len(api.sent(AUTH_GET)) == 1


@pytest.mark.parametrize(
    ("answer", "expected", "charge_possible"),
    [
        (errors("invalid_cpfCnpj"), PayerRejectedError, False),
        (errors("invalid_email"), PayerRejectedError, False),
        (errors("pix_automatic_not_enabled"), PaymentUnavailableError, False),
        (errors("invalid_action"), PaymentUnavailableError, False),
        (reply(403), PaymentUnavailableError, False),
        (reply(408), PaymentUnavailableError, True),
        (reply(500), PaymentUnavailableError, True),
        (httpx.ConnectError("sem rede"), PaymentUnavailableError, False),
        (httpx.ReadTimeout("demorou"), PaymentAmbiguousError, None),
        (reply(200, {"sem": "id"}), PaymentAmbiguousError, None),
    ],
)
async def test_authorization_errors_classify_safety_and_never_leak_cpf(
    capabilities: PaymentCapabilities,
    caplog: pytest.LogCaptureFixture,
    answer: Reply,
    expected: type[Exception],
    *,
    charge_possible: bool | None,
) -> None:
    _, gateway = _gateway(capabilities, authorizations=answer)
    with pytest.raises(expected) as caught:
        _ = await _charge(gateway, _order())
    if isinstance(caught.value, PaymentUnavailableError) and charge_possible is not None:
        assert caught.value.charge_possible is charge_possible
    assert VALID_CPF not in "".join(str(vars(record)) for record in caplog.records)


async def test_find_charge_unreadable_raises_unavailable(capabilities: PaymentCapabilities) -> None:
    _, gateway = _gateway(capabilities, auth_get=reply(200, {"sem": "id"}))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await gateway.find_charge(_order(authorization_id="auth_1", customer_id="cus_1"))
    assert caught.value.charge_possible


async def test_create_pix_automatic_installment_creates_or_reuses_idempotently(
    capabilities: PaymentCapabilities,
) -> None:
    order = _order(authorization_id="auth_1", customer_id="cus_1")
    assert order.pix_automatic is not None
    inst2 = order.pix_automatic.installments[1]

    # Nenhuma cobrança prévia -> cria via POST /v3/payments.
    api, gateway = _gateway(capabilities)
    payment_id = await gateway.create_pix_automatic_installment(order, inst2)
    assert payment_id == "pay_p2"
    (search_req,) = api.sent(SEARCH)
    assert search_req.url.params["externalReference"] == f"{order.id}/p2"
    (post_req,) = api.sent(PAYMENTS)
    assert body_of(post_req) == {
        "customer": "cus_1",
        "billingType": "PIX",
        "value": 107,
        "dueDate": "2027-06-01",
        "externalReference": f"{order.id}/p2",
        "description": "Presente Nossa Fase (2/3)",
        "pixAutomaticAuthorizationId": "auth_1",
    }
    assert number_text(post_req, "value") == "107.00"

    # Já existe cobrança com essa externalReference -> reutiliza sem criar outra!
    existing = reply(200, {"data": [{"id": "pay_del", "deleted": True}, {"id": "pay_existente", "deleted": False}]})
    api_reuse, gw_reuse = _gateway(capabilities, search=existing)
    assert await gw_reuse.create_pix_automatic_installment(order, inst2) == "pay_existente"
    assert api_reuse.sent(PAYMENTS) == []


@pytest.mark.parametrize(
    ("answer", "charge_possible"),
    [
        (errors("invalid_action"), False),
        (reply(429), True),
        (reply(408), True),
        (reply(500), True),
        (reply(200, {}), True),
        (httpx.ReadTimeout("demorou"), True),
    ],
)
async def test_create_pix_automatic_installment_failures_raise_unavailable(
    capabilities: PaymentCapabilities, answer: Reply, *, charge_possible: bool
) -> None:
    order = _order(authorization_id="auth_1", customer_id="cus_1")
    assert order.pix_automatic is not None
    _, gateway = _gateway(capabilities, payments=answer)
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await gateway.create_pix_automatic_installment(order, order.pix_automatic.installments[1])
    # Só a recusa certa pode encerrar a parcela: fora dela, a cobrança pode existir ou o gateway pode voltar.
    assert caught.value.charge_possible is charge_possible


# --- Autorização cuja resposta se perdeu --------------------------------------------------------------------------


def _listed(order: Order, *statuses: str) -> Reply:
    return reply(
        200,
        {"data": [AUTH_RESPONSE | {"id": f"auth_{s}", "status": s, "contractId": order.id.hex} for s in statuses]},
    )


async def test_a_lost_authorization_is_found_through_the_customer(capabilities: PaymentCapabilities) -> None:
    order = _order()
    api, gateway = _gateway(
        capabilities,
        customer_search=reply(200, {"data": [{"id": "cus_1"}]}),
        auth_search=reply(
            200,
            {
                "data": [
                    AUTH_RESPONSE | {"id": "auth_de_outro", "contractId": "f" * 32},
                    AUTH_RESPONSE | {"contractId": order.id.hex},
                ]
            },
        ),
    )
    charge = await gateway.find_charge(order)
    assert charge is not None
    assert charge.payment_id == "auth_1"
    assert charge.pix is not None
    (customers,) = api.sent(CUSTOMER_SEARCH)
    assert customers.url.params["externalReference"] == str(order.id)
    (listed,) = api.sent(AUTH_SEARCH)
    assert listed.url.params["customerId"] == "cus_1"


async def test_a_lost_authorization_prefers_the_one_still_valid(capabilities: PaymentCapabilities) -> None:
    order = _order()
    api, gateway = _gateway(
        capabilities,
        customer_search=reply(200, {"data": [{"id": "cus_1"}]}),
        auth_search=_listed(order, "REFUSED", "CREATED"),
    )
    api.replies["GET /v3/pix/automatic/authorizations/auth_CREATED"] = [reply(200, AUTH_RESPONSE)]
    assert await gateway.find_charge(order) is not None


async def test_no_lost_authorization_means_nothing_was_charged(capabilities: PaymentCapabilities) -> None:
    _, no_customer = _gateway(capabilities)
    assert await no_customer.find_charge(_order()) is None
    _, no_authorization = _gateway(capabilities, customer_search=reply(200, {"data": [{"id": "cus_1"}]}))
    assert await no_authorization.find_charge(_order()) is None


@pytest.mark.parametrize("broken", ["customer_search", "auth_search"])
async def test_an_unreadable_search_is_not_read_as_nothing_charged(
    capabilities: PaymentCapabilities, broken: str
) -> None:
    replies = {"customer_search": reply(200, {"data": [{"id": "cus_1"}]})} | {broken: reply(200, {"sem": "lista"})}
    _, gateway = _gateway(capabilities, **replies)
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await gateway.find_charge(_order())
    assert caught.value.charge_possible


async def test_blank_codes_from_the_gateway_are_not_kept(capabilities: PaymentCapabilities) -> None:
    blank = AUTH_RESPONSE | {"customerId": None, "immediateQrCode": {"conciliationIdentifier": ""}}
    _, gateway = _gateway(capabilities, auth_get=reply(200, blank))
    charge = await gateway.find_charge(_order(authorization_id="auth_1", customer_id=None))
    assert charge is not None
    assert charge.pix_automatic is not None
    assert charge.pix_automatic.conciliation_id is None
    assert charge.pix_automatic.customer_id is None


@pytest.mark.parametrize(
    "answer",
    [
        reply(200, {"id": "auth_1", "status": "CANCELLED"}),
        reply(404),
    ],
)
async def test_cancel_pix_automatic_succeeds_idempotently(capabilities: PaymentCapabilities, answer: Reply) -> None:
    api, gateway = _gateway(capabilities, auth_delete=answer)
    await gateway.cancel_pix_automatic("auth_1")
    assert len(api.sent(AUTH_DELETE)) == 1
    assert api.sent(AUTH_GET) == []


@pytest.mark.parametrize("status", ["CANCELLED", "REFUSED", "EXPIRED"])
async def test_a_refused_cancellation_counts_when_the_authorization_is_already_over(
    capabilities: PaymentCapabilities, status: str
) -> None:
    api, gateway = _gateway(
        capabilities, auth_delete=errors("invalid_action"), auth_get=reply(200, AUTH_RESPONSE | {"status": status})
    )
    await gateway.cancel_pix_automatic("auth_1")
    assert len(api.sent(AUTH_GET)) == 1


@pytest.mark.parametrize("code", ["cannot_cancel_authorization", "cancellation_failed", "already_cancelled"])
async def test_a_refused_cancellation_never_passes_for_done_while_debits_are_possible(
    capabilities: PaymentCapabilities, code: str
) -> None:
    _, gateway = _gateway(
        capabilities, auth_delete=errors(code), auth_get=reply(200, AUTH_RESPONSE | {"status": "ACTIVE"})
    )
    with pytest.raises(PaymentUnavailableError):
        await gateway.cancel_pix_automatic("auth_1")


@pytest.mark.parametrize("answer", [reply(500), reply(401), errors("invalid_action"), httpx.ConnectError("sem rede")])
async def test_cancel_pix_automatic_failures_raise_unavailable(
    capabilities: PaymentCapabilities, answer: Reply
) -> None:
    _, gateway = _gateway(capabilities, auth_delete=answer)
    with pytest.raises(PaymentUnavailableError):
        await gateway.cancel_pix_automatic("auth_1")


# --- Desfecho de uma parcela já cobrada ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payment", "expected"),
    [
        ({"status": "RECEIVED"}, PaymentEventKind.PAID),
        ({"status": "CONFIRMED"}, PaymentEventKind.PAID),
        ({"status": "OVERDUE"}, PaymentEventKind.EXPIRED),
        ({"status": "PENDING", "deleted": True}, PaymentEventKind.EXPIRED),
        ({"status": "REFUNDED"}, PaymentEventKind.REFUNDED),
        ({"status": "PENDING"}, None),
        ({"status": "REFUND_IN_PROGRESS"}, None),
        ({"status": "ALGO_NOVO"}, None),
    ],
)
async def test_the_outcome_of_an_installment(
    capabilities: PaymentCapabilities, payment: dict[str, object], expected: PaymentEventKind | None
) -> None:
    api, gateway = _gateway(capabilities)
    api.replies["GET /v3/payments/pay_p2"] = [reply(200, {"id": "pay_p2"} | payment)]
    assert await gateway.find_installment_outcome("pay_p2") is expected


@pytest.mark.parametrize("answer", [reply(401), reply(500), reply(200, {"sem": "id"}), httpx.ReadTimeout("demorou")])
async def test_an_unknown_outcome_is_not_read_as_a_missed_debit(
    capabilities: PaymentCapabilities, answer: Reply
) -> None:
    api, gateway = _gateway(capabilities)
    api.replies["GET /v3/payments/pay_p2"] = [answer]
    with pytest.raises(PaymentUnavailableError):
        _ = await gateway.find_installment_outcome("pay_p2")


# --- Webhooks do Asaas para Pix Automático ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event_name", "expected_kind"),
    [
        ("PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CREATED", PaymentEventKind.IGNORED),
        ("PIX_AUTOMATIC_RECURRING_AUTHORIZATION_ACTIVATED", PaymentEventKind.PIX_AUTO_ACTIVATED),
        ("PIX_AUTOMATIC_RECURRING_AUTHORIZATION_CANCELLED", PaymentEventKind.PIX_AUTO_CANCELLED),
        ("PIX_AUTOMATIC_RECURRING_AUTHORIZATION_EXPIRED", PaymentEventKind.PIX_AUTO_EXPIRED),
        ("PIX_AUTOMATIC_RECURRING_AUTHORIZATION_REFUSED", PaymentEventKind.PIX_AUTO_REFUSED),
    ],
)
def test_parse_pix_automatic_authorization_webhooks(event_name: str, expected_kind: PaymentEventKind) -> None:
    order_uuid = UUID("0198a5b2-1111-7000-8000-000000000001")
    body = (
        f'{{"id":"evt_1","event":"{event_name}","authorization":{{'
        f'"id":"auth_1","status":"ACTIVE","contractId":"{order_uuid.hex}","customerId":"cus_1",'
        f'"cancellationReason":"PAYER_REQUESTED","immediateQrCode":{{"conciliationIdentifier":"conc_1"}}}}}}'
    ).encode()
    parsed = parse_webhook(body)
    assert parsed.kind is expected_kind
    assert parsed.order_id == order_uuid
    assert parsed.authorization_id == "auth_1"
    assert parsed.customer_id == "cus_1"
    assert parsed.conciliation_id == "conc_1"
    assert parsed.cancellation_reason == "PAYER_REQUESTED"


@pytest.mark.parametrize(
    ("event_name", "expected_kind"),
    [
        ("PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_SCHEDULED", PaymentEventKind.PIX_AUTO_INSTRUCTION_SCHEDULED),
        ("PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_REFUSED", PaymentEventKind.PIX_AUTO_INSTRUCTION_REFUSED),
        ("PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CANCELLED", PaymentEventKind.PIX_AUTO_INSTRUCTION_CANCELLED),
        ("PIX_AUTOMATIC_RECURRING_PAYMENT_INSTRUCTION_CREATED", PaymentEventKind.IGNORED),
    ],
)
def test_parse_pix_automatic_instruction_webhooks(event_name: str, expected_kind: PaymentEventKind) -> None:
    order_uuid = UUID("0198a5b2-1111-7000-8000-000000000001")
    nested_obj = (
        f'{{"id":"evt_1","event":"{event_name}","paymentInstruction":{{'
        f'"id":"inst_1","status":"SCHEDULED","paymentId":"pay_p2",'
        f'"authorization":{{"id":"auth_1","contractId":"{order_uuid.hex}"}}}}}}'
    ).encode()
    parsed = parse_webhook(nested_obj)
    assert (parsed.kind, parsed.instruction_id, parsed.payment_id, parsed.authorization_id, parsed.order_id) == (
        expected_kind,
        "inst_1",
        "pay_p2",
        "auth_1",
        order_uuid,
    )

    nested_str = (
        f'{{"id":"evt_2","event":"{event_name}","paymentInstruction":{{'
        f'"id":"inst_2","paymentId":"pay_p3","authorization":"auth_2"}}}}'
    ).encode()
    parsed_str = parse_webhook(nested_str)
    assert (parsed_str.instruction_id, parsed_str.payment_id, parsed_str.authorization_id) == (
        "inst_2",
        "pay_p3",
        "auth_2",
    )


def test_parse_payment_webhooks_with_installment_reference_and_customer() -> None:
    order_uuid = UUID("0198a5b2-1111-7000-8000-000000000001")
    for number in (1, 2, 12):
        body = (
            f'{{"id":"evt_{number}","event":"PAYMENT_RECEIVED","payment":{{'
            f'"id":"pay_p{number}","customer":"cus_1","value":107.00,"externalReference":"{order_uuid}/p{number}"}}}}'
        ).encode()
        parsed = parse_webhook(body)
        assert (parsed.order_id, parsed.installment_number, parsed.card_position, parsed.customer_id) == (
            order_uuid,
            number,
            None,
            "cus_1",
        )

    for bad_suffix in ("/p0", "/p01", "/p13", "/p", "/px", "/p-1"):
        bad = (
            f'{{"id":"evt_bad","event":"PAYMENT_RECEIVED","payment":{{'
            f'"id":"pay_1","value":107.00,"externalReference":"{order_uuid}{bad_suffix}"}}}}'
        ).encode()
        parsed_bad = parse_webhook(bad)
        assert (parsed_bad.order_id, parsed_bad.installment_number, parsed_bad.card_position) == (None, None, None)

    immediate = (
        b'{"id":"evt_imm","event":"PAYMENT_RECEIVED","payment":'
        b'{"id":"pay_imm","customer":"cus_1","value":107.00,"externalReference":null}}'
    )
    parsed_imm = parse_webhook(immediate)
    assert (parsed_imm.order_id, parsed_imm.payment_id, parsed_imm.customer_id, parsed_imm.value) == (
        None,
        "pay_imm",
        "cus_1",
        Decimal("107.00"),
    )
