"""Dois cartões no Asaas: reserva os dois ao mesmo tempo, cobra os dois ou devolve tudo."""

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Final

import httpx
import pytest
from pydantic import SecretStr

from app.domain.errors import PaymentDeclinedError, PaymentUnavailableError, RefundRefusedError
from app.domain.models import CardShare, OrderCard, PaymentMethod, TwoCardsPayment
from app.infra.config import SplitRule
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.payments.asaas_webhook import parse_webhook
from tests.factories import (
    SECOND_CARD,
    VALID_CARD,
    VALID_CPF,
    BillingFactory,
    CardFactory,
    OrderFactory,
    PlaceOrderFactory,
)
from tests.fake_http import FakeHttp, Reply, bank_refusal, body_of, errors, number_text, play, reply

if TYPE_CHECKING:
    from app.domain.models import Charge, Order, PaymentCapabilities

pytestmark = pytest.mark.anyio

IP: Final = "203.0.113.7"
SEARCH: Final = "GET /v3/payments"
# O primeiro cartão é à vista; o segundo, em 3x.
STATUS: Final = ("GET /v3/payments/pay_1", "GET /v3/payments/pay_2")
CAPTURE: Final = (
    "POST /v3/payments/pay_1/captureAuthorizedPayment",
    "POST /v3/payments/pay_2/captureAuthorizedPayment",
)
REFUND: Final = ("POST /v3/payments/pay_1/refund", "POST /v3/installments/ins_2/refund")
OK: Final = reply(200, {})
TOO_SOON: Final = "Não é possível estornar esta cobrança agora. Tente novamente em alguns instantes."


def _gateway(
    client: httpx.AsyncClient, capabilities: PaymentCapabilities, split: tuple[SplitRule, ...] = ()
) -> AsaasPaymentGateway:
    return AsaasPaymentGateway(
        client=client,
        base_url="https://api-sandbox.asaas.com",
        api_key=SecretStr("chave-de-teste-do-asaas"),
        capabilities=capabilities,
        split=split,
    )


@dataclass
class ReservationApi:
    """Só responde a um cartão depois que o pedido do outro também chegou."""

    first: Reply
    second: Reply
    requests: list[httpx.Request] = field(default_factory=list)
    both: asyncio.Barrier = field(default_factory=lambda: asyncio.Barrier(2))

    async def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/customers":
            return reply(200, {"id": "cus_1"})
        self.requests.append(request)
        async with asyncio.timeout(5):
            _ = await self.both.wait()
        is_first = str(body_of(request)["externalReference"]).endswith("/1")
        return play(self.first if is_first else self.second)


def _reserved_as(payment_id: str, installment_id: str | None = None) -> Reply:
    return reply(200, {"id": payment_id, "installment": installment_id, "status": "AUTHORIZED"})


def _new_order() -> Order:
    cards = (
        OrderCard(position=1, amount=Decimal("200.10"), installments=1),
        OrderCard(position=2, amount=Decimal("120.90"), installments=3),
    )
    return OrderFactory.build(method=PaymentMethod.TWO_CARDS, cards=cards)


async def _reserve(
    api: ReservationApi, order: Order, capabilities: PaymentCapabilities, split: tuple[SplitRule, ...] = ()
) -> Charge:
    numbers = (VALID_CARD, SECOND_CARD)
    first, second = (
        CardShare(amount=card.amount, installments=card.installments, card=CardFactory.build(number=SecretStr(number)))
        for card, number in zip(order.cards, numbers, strict=True)
    )
    payment = TwoCardsPayment(method="two_cards", cards=(first, second), billing=BillingFactory.build())
    client = httpx.AsyncClient(transport=httpx.MockTransport(api.answer))
    gateway = _gateway(client, capabilities, split)
    return await gateway.create_charge(order, PlaceOrderFactory.build(payment=payment), client_ip=IP)


async def test_both_cards_are_reserved_at_the_same_time(capabilities: PaymentCapabilities) -> None:
    api = ReservationApi(_reserved_as("pay_1"), _reserved_as("pay_2", "ins_2"))
    order = _new_order()
    charge = await _reserve(api, order, capabilities)
    assert (charge.payment_id, charge.installment_id) == ("pay_1", None)
    assert charge.cards == (
        OrderCard(position=1, amount=Decimal("200.10"), installments=1, payment_id="pay_1"),
        OrderCard(position=2, amount=Decimal("120.90"), installments=3, payment_id="pay_2", installment_id="ins_2"),
    )

    first, second = sorted(api.requests, key=lambda request: str(body_of(request)["externalReference"]))
    for request, position, number in ((first, 1, VALID_CARD), (second, 2, SECOND_CARD)):
        body = body_of(request)
        assert body["externalReference"] == f"{order.id}/{position}"
        assert body["authorizeOnly"] is True
        assert body["billingType"] == "CREDIT_CARD"
        assert body["remoteIp"] == IP
        assert body["creditCard"] == {
            "holderName": "MARIA DA SILVA",
            "number": number,
            "expiryMonth": "05",
            "expiryYear": "2090",
            "ccv": "123",
        }
    assert number_text(first, "value") == "200.10"
    assert not {"installmentCount", "totalValue"} & set(body_of(first))
    assert body_of(second)["installmentCount"] == 3
    assert number_text(second, "totalValue") == "120.90"
    assert "value" not in body_of(second)


async def test_split_goes_as_a_percentage_of_each_card(capabilities: PaymentCapabilities) -> None:
    api = ReservationApi(_reserved_as("pay_1"), _reserved_as("pay_2", "ins_2"))
    split = (SplitRule(wallet_id="carteira-a", percentual_value=Decimal("12.5")),)
    _ = await _reserve(api, _new_order(), capabilities, split)
    assert len(api.requests) == 2
    for request in api.requests:
        assert body_of(request)["split"] == [{"walletId": "carteira-a", "percentualValue": 12.5}]


@pytest.mark.parametrize(
    ("first", "second", "detail"),
    [
        pytest.param(bank_refusal(), _reserved_as("pay_2"), "O primeiro cartão", id="primeiro"),
        pytest.param(_reserved_as("pay_1"), errors("invalid_creditCard"), "O segundo cartão", id="segundo"),
        pytest.param(bank_refusal(), errors("invalid_ccv"), "Os dois cartões", id="os dois"),
        pytest.param(bank_refusal(), httpx.ReadTimeout("demorou"), "O primeiro cartão", id="o outro sem resposta"),
        pytest.param(reply(500), bank_refusal(), "O segundo cartão", id="o outro com erro"),
    ],
)
async def test_a_decline_says_which_card_and_that_nothing_was_charged(
    capabilities: PaymentCapabilities, first: Reply, second: Reply, detail: str
) -> None:
    api = ReservationApi(first, second)
    with pytest.raises(PaymentDeclinedError) as caught:
        _ = await _reserve(api, _new_order(), capabilities)
    assert caught.value.detail.startswith(detail)
    assert "ada foi cobrado" in caught.value.detail
    assert len(api.requests) == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("demorou"),
        httpx.ConnectError("sem rede"),
        reply(500),
        reply(408),
        errors("invalid_value"),
        reply(200, {"sem": "id"}),
        httpx.Response(200, text="não é JSON"),
    ],
)
@pytest.mark.parametrize("failed", [(True, False), (False, True), (True, True)], ids=["1º", "2º", "os dois"])
async def test_a_reservation_without_an_answer_is_never_ambiguous(
    capabilities: PaymentCapabilities, failure: Reply, failed: tuple[bool, bool]
) -> None:
    """Reserva não é cobrança: mesmo sem resposta é certo que nada foi cobrado."""
    first, second = (failure if is_failed else _reserved_as(f"pay_{n}") for n, is_failed in enumerate(failed, start=1))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _reserve(ReservationApi(first, second), _new_order(), capabilities)
    assert caught.value.charge_possible is False


def _reserved_order() -> Order:
    cards = (
        OrderCard(position=1, amount=Decimal("200.10"), installments=1, payment_id="pay_1"),
        OrderCard(position=2, amount=Decimal("120.90"), installments=3, payment_id="pay_2", installment_id="ins_2"),
    )
    return OrderFactory.build(method=PaymentMethod.TWO_CARDS, cards=cards)


def _api(
    first: tuple[str, ...], second: tuple[str, ...], *, capture: tuple[Reply, Reply] = (OK, OK), refund: Reply = OK
) -> FakeHttp:
    """Cada cartão recebe os estados que as consultas vão encontrar, em ordem; o último se repete."""
    api = FakeHttp({route: [refund] for route in REFUND})
    for card, statuses in enumerate((first, second)):
        api.replies[STATUS[card]] = [reply(200, {"id": f"pay_{card + 1}", "status": status}) for status in statuses]
        api.replies[CAPTURE[card]] = [capture[card]]
    return api


def _posts(api: FakeHttp) -> list[str]:
    """O que mexeu com dinheiro, na ordem."""
    return [f"POST {request.url.path}" for request in api.requests if request.method == "POST"]


async def _capture(api: FakeHttp, capabilities: PaymentCapabilities) -> bool:
    return await _gateway(api.client(), capabilities).capture_cards(_reserved_order())


async def _undo(api: FakeHttp, capabilities: PaymentCapabilities) -> None:
    await _gateway(api.client(), capabilities).undo_cards(_reserved_order())


async def test_both_cards_are_captured(capabilities: PaymentCapabilities) -> None:
    api = _api(("AUTHORIZED", "CONFIRMED"), ("AUTHORIZED", "CONFIRMED"))
    assert await _capture(api, capabilities)
    assert _posts(api) == list(CAPTURE)
    # Sem valor no corpo o Asaas cobra a reserva inteira.
    assert [body_of(request) for request in api.requests if request.method == "POST"] == [{}, {}]


@pytest.mark.parametrize("status", ["CONFIRMED", "RECEIVED"])
async def test_a_card_already_captured_is_not_captured_again(capabilities: PaymentCapabilities, status: str) -> None:
    api = _api((status,), ("AUTHORIZED", "CONFIRMED"))
    assert await _capture(api, capabilities)
    assert _posts(api) == [CAPTURE[1]]


async def test_risk_analysis_postpones_the_capture(capabilities: PaymentCapabilities) -> None:
    api = _api(("AWAITING_RISK_ANALYSIS",), ("AUTHORIZED",))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == []


async def test_risk_analysis_of_the_second_card_holds_both_until_ready(capabilities: PaymentCapabilities) -> None:
    """Os dois estados são lidos antes de cobrar qualquer um: em análise, nenhum é capturado ainda."""
    api = _api(("AUTHORIZED", "AUTHORIZED", "CONFIRMED"), ("AWAITING_RISK_ANALYSIS", "AUTHORIZED", "CONFIRMED"))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == []
    # Na ronda seguinte a análise acabou e os dois são cobrados.
    assert await _capture(api, capabilities)
    assert _posts(api) == list(CAPTURE)


async def test_risk_analysis_of_the_second_card_does_not_undo_an_already_captured_first(
    capabilities: PaymentCapabilities,
) -> None:
    api = _api(("CONFIRMED",), ("AWAITING_RISK_ANALYSIS", "AUTHORIZED", "CONFIRMED"))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == []
    assert await _capture(api, capabilities)
    assert _posts(api) == [CAPTURE[1]]


@pytest.mark.parametrize("lost", [httpx.ReadTimeout("demorou"), httpx.ConnectError("sem rede")])
async def test_a_lost_capture_answer_is_checked_in_the_next_round(
    capabilities: PaymentCapabilities, lost: Reply
) -> None:
    api = _api(("AUTHORIZED", "CONFIRMED"), ("AUTHORIZED", "AUTHORIZED", "CONFIRMED"), capture=(lost, OK))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == [CAPTURE[0]]
    assert await _capture(api, capabilities)
    assert _posts(api) == list(CAPTURE)


async def test_the_status_decides_when_the_capture_answers_an_error(capabilities: PaymentCapabilities) -> None:
    """A captura repetida devolve 400 mesmo tendo dado certo."""
    api = _api(("AUTHORIZED", "CONFIRMED"), ("AUTHORIZED", "CONFIRMED"), capture=(errors("invalid_action"), reply(500)))
    assert await _capture(api, capabilities)
    assert _posts(api) == list(CAPTURE)


@pytest.mark.parametrize("answer", [OK, reply(408), reply(429), reply(500), errors("x", status=401)])
async def test_an_unconfirmed_capture_waits(capabilities: PaymentCapabilities, answer: Reply) -> None:
    api = _api(("CONFIRMED",), ("AUTHORIZED",), capture=(OK, answer))
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == [CAPTURE[1]]


@pytest.mark.parametrize("unreadable", [reply(500), reply(200, {}), httpx.ReadTimeout("demorou")])
async def test_an_unreadable_status_never_undoes_anything(capabilities: PaymentCapabilities, unreadable: Reply) -> None:
    api = _api(("CONFIRMED",), ())
    api.replies[STATUS[1]] = [unreadable]
    with pytest.raises(PaymentUnavailableError) as caught:
        _ = await _capture(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == []


async def test_a_refused_capture_refunds_the_card_already_charged_after_releasing_held(
    capabilities: PaymentCapabilities,
) -> None:
    api = _api(("AUTHORIZED", "CONFIRMED"), ("AUTHORIZED",), capture=(OK, bank_refusal()))
    assert await _capture(api, capabilities) is False
    assert _posts(api) == list(CAPTURE)
    await _undo(api, capabilities)
    # Primeiro solta o que segue reservado (cartão 2); só depois estorna o que já foi cobrado (cartão 1).
    assert _posts(api) == [*CAPTURE, REFUND[1], REFUND[0]]
    assert [body_of(request) for request in api.sent(REFUND[0])] == [{}]


async def test_a_refused_capture_releases_the_card_still_reserved(capabilities: PaymentCapabilities) -> None:
    api = _api(("AUTHORIZED", "CAPTURE_REFUSED"), ("AUTHORIZED",), capture=(bank_refusal(), OK))
    assert await _capture(api, capabilities) is False
    assert _posts(api) == [CAPTURE[0]]
    await _undo(api, capabilities)
    assert _posts(api) == [CAPTURE[0], REFUND[1]]


async def test_a_lost_second_reservation_never_captures_the_first(capabilities: PaymentCapabilities) -> None:
    api = _api(("AUTHORIZED",), ("REFUNDED",))
    assert await _capture(api, capabilities) is False
    assert _posts(api) == []
    await _undo(api, capabilities)
    assert _posts(api) == [REFUND[0]]


@pytest.mark.parametrize("status", ["REFUNDED", "PENDING", "ESTADO_DO_FUTURO", "com 52998224725"])
async def test_a_lost_reservation_undoes_the_other(
    capabilities: PaymentCapabilities, caplog: pytest.LogCaptureFixture, status: str
) -> None:
    api = _api(("CONFIRMED",), (status,))
    assert await _capture(api, capabilities) is False
    assert _posts(api) == []
    assert VALID_CPF not in "".join(str(vars(record)) for record in caplog.records)
    await _undo(api, capabilities)
    assert _posts(api) == [REFUND[0]]


async def test_undoing_also_releases_a_card_in_risk_analysis(capabilities: PaymentCapabilities) -> None:
    """Em análise o limite também está preso, e depois da recusa ninguém mais volta a este pedido."""
    api = _api(("REFUNDED",), ("AWAITING_RISK_ANALYSIS",))
    assert await _capture(api, capabilities) is False
    assert _posts(api) == []
    await _undo(api, capabilities)
    assert _posts(api) == [REFUND[1]]


@pytest.mark.parametrize("held", ["AUTHORIZED", "AWAITING_RISK_ANALYSIS"])
@pytest.mark.parametrize("captured", ["CONFIRMED", "RECEIVED"])
async def test_undo_releases_held_cards_before_refunding_captured_cards(
    capabilities: PaymentCapabilities, held: str, captured: str
) -> None:
    # Mesmo com o cartão 1 cobrado antes na lista, o cartão 2 (reservado/em análise) é solto primeiro.
    api = _api((captured,), (held,))
    await _undo(api, capabilities)
    assert _posts(api) == [REFUND[1], REFUND[0]]

    # Se falhar ao soltar a reserva, o cartão cobrado nem é estornado ainda.
    failing = _api((captured,), (held,))
    failing.replies[REFUND[1]] = [reply(500)]
    with pytest.raises(PaymentUnavailableError):
        await _undo(failing, capabilities)
    assert _posts(failing) == [REFUND[1]]


@pytest.mark.parametrize(
    "answer",
    [
        errors("invalid_action"),
        errors("invalid_access_token", status=401),
        reply(500),
        httpx.ReadTimeout("demorou"),
        httpx.ConnectError("sem rede"),
    ],
)
async def test_a_failure_to_give_back_is_never_the_end(capabilities: PaymentCapabilities, answer: Reply) -> None:
    api = _api(("CONFIRMED",), ("CAPTURE_REFUSED",), refund=answer)
    assert await _capture(api, capabilities) is False
    assert _posts(api) == []
    with pytest.raises(PaymentUnavailableError) as caught:
        await _undo(api, capabilities)
    assert caught.value.charge_possible
    assert _posts(api) == [REFUND[0]]
    # A ronda seguinte termina a devolução.
    api.replies[REFUND[0]] = [OK]
    await _undo(api, capabilities)
    assert _posts(api) == [REFUND[0], REFUND[0]]


async def test_cards_without_a_reservation_are_not_captured_or_undone(capabilities: PaymentCapabilities) -> None:
    api = _api(("AUTHORIZED",), ("AUTHORIZED",))
    gateway = _gateway(api.client(), capabilities)
    with pytest.raises(PaymentUnavailableError):
        _ = await gateway.capture_cards(_new_order())
    with pytest.raises(PaymentUnavailableError):
        await gateway.undo_cards(_new_order())
    assert api.requests == []


def _search_api(first: list[object], second: list[object], *, refund: Reply = OK) -> FakeHttp:
    api = FakeHttp({route: [refund] for route in REFUND})
    api.replies[SEARCH] = [reply(200, {"data": payments}) for payments in (first, second)]
    return api


async def test_release_drops_only_what_is_reserved(capabilities: PaymentCapabilities) -> None:
    first: list[object] = [
        {"id": "pay_1", "status": "AUTHORIZED"},
        *({"id": f"pay_{status}", "status": status} for status in ("PENDING", "CONFIRMED", "RECEIVED", "REFUNDED")),
        {"id": "pay_apagada", "status": "AUTHORIZED", "deleted": True},
    ]
    # As três parcelas são uma reserva só.
    second: list[object] = [
        {"id": f"pay_2{n}", "installment": "ins_2", "status": "AWAITING_RISK_ANALYSIS"} for n in range(3)
    ]
    api = _search_api(first, second)
    order = _new_order()
    await _gateway(api.client(), capabilities).release_cards(order)
    assert _posts(api) == list(REFUND)
    assert [dict(request.url.params) for request in api.sent(SEARCH)] == [
        {"externalReference": f"{order.id}/{position}", "limit": "100"} for position in (1, 2)
    ]


async def test_release_without_reservations_does_nothing(capabilities: PaymentCapabilities) -> None:
    api = _search_api([], [])
    await _gateway(api.client(), capabilities).release_cards(_new_order())
    assert _posts(api) == []


@pytest.mark.parametrize("answer", [errors("invalid_action"), reply(500), httpx.ReadTimeout("demorou")])
async def test_a_failed_release_is_worth_repeating(capabilities: PaymentCapabilities, answer: Reply) -> None:
    api = _search_api([{"id": "pay_1", "status": "AUTHORIZED"}], [], refund=answer)
    with pytest.raises(PaymentUnavailableError):
        await _gateway(api.client(), capabilities).release_cards(_new_order())


@pytest.mark.parametrize("search", [reply(500), reply(200, {}), httpx.ConnectError("sem rede")])
async def test_release_does_not_take_a_failed_search_for_no_reservation(
    capabilities: PaymentCapabilities, search: Reply
) -> None:
    api = FakeHttp({SEARCH: [search]})
    with pytest.raises(PaymentUnavailableError):
        await _gateway(api.client(), capabilities).release_cards(_new_order())


async def _refund(api: FakeHttp, capabilities: PaymentCapabilities) -> None:
    await _gateway(api.client(), capabilities).refund(_reserved_order())


async def test_refund_returns_both_cards(capabilities: PaymentCapabilities) -> None:
    api = _api(("CONFIRMED",), ("RECEIVED",))
    await _refund(api, capabilities)
    assert _posts(api) == list(REFUND)
    assert [body_of(request) for request in api.requests if request.method == "POST"] == [{}, {}]


@pytest.mark.parametrize("status", ["REFUNDED", "REFUND_REQUESTED", "REFUND_IN_PROGRESS"])
async def test_refund_skips_the_card_already_returned(capabilities: PaymentCapabilities, status: str) -> None:
    for statuses, expected in (
        ((status, "CONFIRMED"), [REFUND[1]]),
        (("CONFIRMED", status), [REFUND[0]]),
        ((status, status), []),
    ):
        api = _api((statuses[0],), (statuses[1],))
        await _refund(api, capabilities)
        assert _posts(api) == expected


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (reply(400, {"errors": [{"code": "invalid_action", "description": TOO_SOON}]}), PaymentUnavailableError),
        (reply(400, {"errors": [{"code": "invalid_value", "description": TOO_SOON}]}), RefundRefusedError),
        (reply(400, {"errors": [{"code": "invalid_action", "description": None}]}), RefundRefusedError),
        (errors("invalid_action"), RefundRefusedError),
        (errors("x", status=404), RefundRefusedError),
        (reply(429), PaymentUnavailableError),
        (reply(500), PaymentUnavailableError),
        (httpx.ReadTimeout("demorou"), PaymentUnavailableError),
    ],
)
async def test_refund_failures_say_whether_to_try_again(
    capabilities: PaymentCapabilities, answer: Reply, failure: type[Exception]
) -> None:
    with pytest.raises(failure):
        await _refund(_api(("CONFIRMED",), ("CONFIRMED",), refund=answer), capabilities)


async def test_a_single_card_refund_asked_too_soon_is_repeatable(capabilities: PaymentCapabilities) -> None:
    answer = reply(400, {"errors": [{"code": "invalid_action", "description": TOO_SOON}]})
    api = _search_api([{"id": "pay_1", "status": "CONFIRMED"}], [], refund=answer)
    order = OrderFactory.build(method=PaymentMethod.CREDIT_CARD)
    with pytest.raises(PaymentUnavailableError):
        await _gateway(api.client(), capabilities).refund(order)
    assert _posts(api) == [REFUND[0]]


async def test_refund_does_not_act_without_knowing_the_status(capabilities: PaymentCapabilities) -> None:
    api = FakeHttp({STATUS[0]: [reply(500)]})
    with pytest.raises(PaymentUnavailableError):
        await _refund(api, capabilities)


def _webhook(reference: str) -> bytes:
    return (
        f'{{"id":"evt_1","event":"PAYMENT_CONFIRMED","payment":{{"id":"pay_1","value":200.10,'
        f'"externalReference":"{reference}"}}}}'
    ).encode()


@pytest.mark.parametrize("position", [1, 2])
def test_webhook_says_which_card_it_is_about(position: int) -> None:
    order = OrderFactory.build()
    event = parse_webhook(_webhook(f"{order.id}/{position}"))
    assert (event.order_id, event.card_position) == (order.id, position)
    assert event.value == Decimal("200.10")


def test_webhook_of_an_undivided_order_has_no_card() -> None:
    order = OrderFactory.build()
    event = parse_webhook(_webhook(str(order.id)))
    assert (event.order_id, event.card_position) == (order.id, None)


@pytest.mark.parametrize("suffix", ["/", "/0", "/3", "/x", "/01", "/ 1", "/-1", "/1/2", "/1/", "/²"])
def test_webhook_with_an_unknown_card_points_to_no_order(suffix: str) -> None:
    """Sem saber qual cartão é, o valor de um só passaria pelo do pedido inteiro."""
    event = parse_webhook(_webhook(f"{OrderFactory.build().id}{suffix}"))
    assert (event.order_id, event.card_position) == (None, None)


@pytest.mark.parametrize("reference", ["", "/", "/1", "lixo", "lixo/1", "123/2"])
def test_webhook_with_someone_elses_reference_points_to_no_order(reference: str) -> None:
    event = parse_webhook(_webhook(reference))
    assert (event.order_id, event.card_position) == (None, None)
