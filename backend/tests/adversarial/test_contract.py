"""O contrato publicado (OpenAPI) contra o servidor de verdade: requisições válidas e inválidas geradas pelo esquema."""

from typing import TYPE_CHECKING, Final, Protocol, cast
from uuid import uuid4

import pytest
import schemathesis
from hypothesis import given
from hypothesis import strategies as st
from pydantic import SecretStr
from schemathesis import GenerationMode

from app.api.application import create_app
from app.composition import build_services
from app.domain.models import ImmortalTier
from app.infra.config import Settings
from tests.factories import WITHOUT_MESSAGE, card_payment, pix_payload, quadro_payload
from tests.live_server import live_server

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping

    from fastapi import FastAPI
    from hypothesis.strategies import SearchStrategy

    from tests.postgres import PostgresServer

WEBHOOK_TOKEN: Final = "token-do-contrato-com-mais-de-32-caracteres"
PLACE_ORDER: Final = "POST /api/orders"
PLACE_QUADRO_ORDER: Final = "POST /api/orders/quadro"
WITHOUT_INPUT: Final = (
    "GET /api/health",
    "GET /api/ready",
    "GET /api/catalog",
    "POST /api/invite/logout",
    "GET /api/invite/session",
    "GET /api/invite/qr.png",
    "GET /api/invite/qr.svg",
    "GET /api/admin/auth/me",
    "POST /api/admin/auth/logout",
    "GET /api/admin/summary",
    "GET /api/admin/refunds",
    "GET /api/admin/event-settings",
    "GET /api/admin/rsvp-rounds",
    "GET /api/admin/guests/summary",
    "GET /api/admin/guests/template.xlsx",
    "GET /api/admin/checkin/pins",
    "GET /api/admin/checkin/summary",
    "POST /api/checkin/logout",
    "GET /api/checkin/snapshot",
)
WITH_INPUT: Final = (
    "GET /api/mural",
    "GET /api/orders/{order_id}",
    "GET /api/orders/{order_id}/events",
    "POST /api/invite/enter",
    "PUT /api/invite/rsvp",
    "POST /api/admin/auth/request-code",
    "POST /api/admin/auth/verify-code",
    "GET /api/admin/orders",
    "DELETE /api/admin/orders/{order_id}/personal-data",
    "DELETE /api/admin/orders/{order_id}/pix-automatic",
    "GET /api/admin/mural",
    "GET /api/admin/buyers",
    "PATCH /api/admin/buyers/{buyer_id}",
    "DELETE /api/admin/buyers/{buyer_id}",
    "POST /api/admin/buyers/{buyer_id}/promote",
    "PATCH /api/admin/event-settings",
    "POST /api/admin/rsvp-rounds",
    "POST /api/admin/rsvp-rounds/{round_id}/activate",
    "GET /api/admin/guests/families",
    "POST /api/admin/guests/families",
    "PATCH /api/admin/guests/families/{family_id}",
    "POST /api/admin/guests/families/{family_id}/promote",
    "DELETE /api/admin/guests/families/{family_id}",
    "POST /api/admin/guests/families/{family_id}/members",
    "PATCH /api/admin/guests/members/{member_id}",
    "DELETE /api/admin/guests/members/{member_id}",
    "POST /api/admin/guests/import/preview",
    "POST /api/admin/guests/import/commit",
    "GET /api/admin/guests/export",
    "POST /api/admin/whatsapp/dispatch",
    "GET /api/admin/whatsapp/messages",
    "POST /api/admin/checkin/pins",
    "DELETE /api/admin/checkin/pins/{pin_id}",
    "POST /api/checkin/auth",
    "POST /api/checkin/sync",
    "POST /api/refund-requests",
    "PATCH /api/admin/refunds/{order_id}",
    "PATCH /api/admin/mural/{entry_id}",
    PLACE_ORDER,
    PLACE_QUADRO_ORDER,
    "POST /api/webhooks/asaas",
    "GET /api/webhooks/whatsapp",
    "POST /api/webhooks/whatsapp",
    "POST /api/dev/orders/{order_id}/confirm",
)
PAYMENTS: Final[tuple[object, ...]] = (
    {"method": "pix"},
    {"method": "pix_automatic", "installments": 3},
    card_payment(),
    card_payment(installments=2),
)
AMOUNTS: Final = st.decimals(min_value=50, max_value=3200, places=2, allow_nan=False).map(str)


# Só o que usamos do Schemathesis, que publica estes tipos como genéricos sem parâmetro.
class Answer(Protocol):
    status_code: int
    headers: Mapping[str, list[str]]


class Case(Protocol):
    path: str

    def call_and_validate(self, *, headers: dict[str, str], timeout: int) -> Answer: ...


class CaseMaker(Protocol):
    def __call__(self, *, headers: dict[str, str], body: object, media_type: str) -> Case: ...


type GeneratedCase = Case


class Operation(Protocol):
    label: str
    Case: CaseMaker

    def as_strategy(self, generation_mode: GenerationMode) -> SearchStrategy[GeneratedCase]: ...


class Loaded(Protocol):
    def ok(self) -> Operation: ...


class Contract(Protocol):
    def get_all_operations(self) -> Iterable[Loaded]: ...


def _app(database_url: SecretStr) -> FastAPI:
    settings = Settings(
        database_url=database_url,
        # Pool fixo: abrir conexão nova na thread do servidor chama random() e dispara o aviso do Hypothesis.
        db_pool_min_size=4,
        db_pool_max_size=4,
        asaas_webhook_token=SecretStr(WEBHOOK_TOKEN),
        rate_limit_orders=10**6,
        rate_limit_refunds=10**6,
        rate_limit_login=10**6,
        rate_limit_invite=10**6,
        rate_limit_requests=10**6,
        sse_max_seconds=0.05,
    )
    return create_app(build_services(settings))


@pytest.fixture(scope="module")
def operations(postgres: PostgresServer) -> Generator[dict[str, Operation]]:
    with postgres.new_database() as database_url, live_server(_app(database_url)) as (host, port):
        schema = schemathesis.openapi.from_url(f"http://{host}:{port}/api/openapi.json")
        # As credenciais vão por fora: aqui se ataca o que vem depois delas, e o login de desenvolvimento aceita todos.
        # Os tokens falsos ficam em test_admin_tokens. O que cada rota aceita é conferido em test_valid_requests.
        schema.config.generation.update(with_security_parameters=False)
        schema.config.checks.update(excluded_check_names=["ignored_auth", "positive_data_acceptance"])
        loaded = [result.ok() for result in cast("Contract", cast("object", schema)).get_all_operations()]
        yield {operation.label: operation for operation in loaded}


def _send(case: Case) -> int:
    """Confere status, tipo, cabeçalhos e corpo com o contrato, e que nada inválido foi aceito."""
    headers = {"asaas-access-token": WEBHOOK_TOKEN} if case.path == "/api/webhooks/asaas" else {}
    response = case.call_and_validate(headers=headers, timeout=10)
    if response.status_code >= 400:
        assert response.headers["content-type"] == ["application/problem+json"]
    return response.status_code


def test_every_operation_is_attacked(operations: dict[str, Operation]) -> None:
    assert set(operations) == {*WITHOUT_INPUT, *WITH_INPUT}


@pytest.mark.parametrize("label", [*WITHOUT_INPUT, *WITH_INPUT])
def test_valid_requests(operations: dict[str, Operation], label: str) -> None:
    # Um CPF, telefone ou código sorteado segue o esquema e ainda assim é recusado; os aceitos têm teste próprio.
    refusals_by_label = {
        PLACE_ORDER: {422},
        PLACE_QUADRO_ORDER: {422},
        "POST /api/invite/enter": {404, 422},
        "GET /api/invite/session": {401},
        "PUT /api/invite/rsvp": {401, 422},
        "GET /api/invite/qr.png": {401},
        "GET /api/invite/qr.svg": {401},
        "POST /api/admin/auth/verify-code": {401, 422},
        "POST /api/admin/auth/request-code": {422},
        "PATCH /api/admin/buyers/{buyer_id}": {404, 422},
        "POST /api/admin/buyers/{buyer_id}/promote": {404, 409, 422},
        "PATCH /api/admin/event-settings": {422},
        "POST /api/admin/rsvp-rounds": {422},
        "POST /api/admin/guests/families": {422},
        "PATCH /api/admin/guests/families/{family_id}": {404, 409, 422},
        "POST /api/admin/guests/families/{family_id}/members": {404, 409, 422},
        "PATCH /api/admin/guests/members/{member_id}": {404, 422},
        "POST /api/admin/guests/import/preview": {413, 422},
        "POST /api/admin/guests/import/commit": {413, 422},
        "POST /api/admin/whatsapp/dispatch": {422},
        "GET /api/admin/whatsapp/messages": {422},
        "POST /api/admin/checkin/pins": {422},
        "POST /api/checkin/auth": {401, 422},
        "GET /api/checkin/snapshot": {401},
        "POST /api/checkin/sync": {401, 422},
        "GET /api/webhooks/whatsapp": {401, 422},
        "POST /api/webhooks/whatsapp": {401, 422},
    }
    refusals = refusals_by_label.get(label, {404})

    @given(case=operations[label].as_strategy(generation_mode=GenerationMode.POSITIVE))
    def attack(case: Case) -> None:
        status = _send(case)
        assert status < 400 or status in refusals

    attack()


def test_accepted_orders_answer_as_published(operations: dict[str, Operation]) -> None:
    make_case = operations[PLACE_ORDER].Case

    @given(
        amount=AMOUNTS,
        payment=st.sampled_from(PAYMENTS),
        tier=st.sampled_from(ImmortalTier),
        nickname=st.sampled_from(["Tia do Pavê", None]),
    )
    def buy(amount: str, payment: object, tier: ImmortalTier, nickname: str | None) -> None:
        lines = [{"item_id": "sofa-soneca", "amount": amount}]
        mural = WITHOUT_MESSAGE if tier is ImmortalTier.NONE else {"immortal_tier": tier, "nickname": nickname}
        body = pix_payload(lines=lines, payment=payment, **mural)
        headers = {"Idempotency-Key": str(uuid4())}
        assert _send(make_case(headers=headers, body=body, media_type="application/json")) == 201

    buy()


def test_accepted_quadro_orders_answer_as_published(operations: dict[str, Operation]) -> None:
    make_case = operations[PLACE_QUADRO_ORDER].Case

    @given(
        amount=AMOUNTS,
        payment=st.sampled_from(({"method": "pix"}, card_payment(), card_payment(installments=2))),
        frame_name=st.sampled_from(["Tio Carlos e Tia Ana", "", None]),
    )
    def give(amount: str, payment: object, frame_name: str | None) -> None:
        body = quadro_payload(amount=amount, payment=payment, frame_name=frame_name)
        headers = {"Idempotency-Key": str(uuid4())}
        assert _send(make_case(headers=headers, body=body, media_type="application/json")) == 201

    give()


@pytest.mark.parametrize("label", WITH_INPUT)
def test_invalid_requests(operations: dict[str, Operation], label: str) -> None:
    @given(case=operations[label].as_strategy(generation_mode=GenerationMode.NEGATIVE))
    def attack(case: Case) -> None:
        assert _send(case) < 500

    attack()
