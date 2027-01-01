"""O backend montado como em produção, a partir da configuração."""

import asyncio
import re
import runpy
import signal
import traceback
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from psycopg.conninfo import conninfo_to_dict
from psycopg.sql import SQL, Identifier
from pydantic import SecretStr

from app import composition
from app.api.application import create_app
from app.api.guest_schemas import AdminGuestFamilyView, InviteSessionView
from app.domain.errors import StorageError
from app.domain.models import PAYMENT_EMAILS, EmailKind, EmailMessage, OrderId
from app.domain.whatsapp import WhatsAppSendRequest, WhatsAppSendResult
from app.infra.config import Settings
from app.infra.email.services import MockEmailService
from app.infra.whatsapp.mock import MockWhatsAppGateway
from tests.adversarial.production import production_settings
from tests.conftest import post_order
from tests.factories import pix_payload
from tests.log_state import restored_logging
from tests.postgres import SERVER_URL, query

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

pytestmark = pytest.mark.anyio

WEBHOOK_TOKEN = "token-de-teste-com-mais-de-32-caracteres"
# Espera cada conexão terminar: uma que morresse no meio da requisição seguinte faria o teste falhar de vez em quando.
DROP_CONNECTIONS: Final = (
    "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity "
    "WHERE datname = %(database)s AND backend_type = 'client backend'"
)


@pytest.fixture(autouse=True)
def keep_logging() -> Generator[None]:
    """Importar o app.main configura o logging do processo inteiro."""
    with restored_logging():
        yield


def _settings(**changes: object) -> Settings:
    values: dict[str, object] = {
        "asaas_webhook_token": SecretStr(WEBHOOK_TOKEN),
        "couple_emails": "john@example.com",
    }
    return Settings.model_validate(values | changes)


@asynccontextmanager
async def _running(settings: Settings) -> AsyncGenerator[httpx.AsyncClient]:
    app: FastAPI = create_app(composition.build_services(settings))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False, client=("10.0.0.2", 1234))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        yield client


def _database_name(url: SecretStr) -> str:
    return str(conninfo_to_dict(url.get_secret_value())["dbname"])


def _drop_connections(url: SecretStr) -> None:
    dropped = query(SecretStr(SERVER_URL), DROP_CONNECTIONS, {"database": _database_name(url)})
    assert dropped


@contextmanager
def _out_of_service(url: SecretStr) -> Generator[None]:
    """O banco derruba as conexões e recusa as novas, como durante uma manutenção."""
    server, database = SecretStr(SERVER_URL), Identifier(_database_name(url))
    _ = query(server, SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS false").format(database))
    _drop_connections(url)
    yield
    _ = query(server, SQL("ALTER DATABASE {} WITH ALLOW_CONNECTIONS true").format(database))


def _order_id(response: httpx.Response) -> str:
    match = re.search(r'"id":"([0-9a-f-]{36})"', response.text)
    assert match, response.text
    return match[1]


async def test_a_pix_order_is_paid_by_the_real_webhook_format(
    database_url: SecretStr, monkeypatch: pytest.MonkeyPatch
) -> None:
    outbox: asyncio.Queue[EmailKind] = asyncio.Queue()

    async def send(_self: MockEmailService, message: EmailMessage) -> None:
        await outbox.put(message.kind)

    monkeypatch.setattr(MockEmailService, "send", send)
    async with _running(_settings(database_url=database_url)) as client:
        order_id = _order_id(await post_order(client, str(uuid4())))
        body = {
            "id": "evt_1",
            "event": "PAYMENT_RECEIVED",
            "payment": {"id": "pay_1", "value": 321.0, "externalReference": order_id},
        }
        headers = {"asaas-access-token": WEBHOOK_TOKEN}
        answer = await client.post("/api/webhooks/asaas", json=body, headers=headers)
        assert answer.json() == {"received": True}
        events = await client.get(f"/api/orders/{order_id}/events")
        assert events.text == 'event: status\ndata: {"status":"paid"}\n\n'
        async with asyncio.timeout(5):
            assert {await outbox.get(), await outbox.get()} == set(PAYMENT_EMAILS)
        assert (await client.get("/api/admin/summary")).json()["paid_total"] == "321.00"
        unreadable = await client.post("/api/webhooks/asaas", content=b"{}", headers=headers)
        assert unreadable.status_code == 422


async def test_decline_alert_goes_out_after_the_guest_gets_the_answer(
    database_url: SecretStr, monkeypatch: pytest.MonkeyPatch
) -> None:
    answered = asyncio.Event()
    sent: list[str] = []

    async def send(_self: MockWhatsAppGateway, request: WhatsAppSendRequest) -> WhatsAppSendResult:
        _ = await answered.wait()
        sent.append(request.phone)
        return WhatsAppSendResult(meta_message_id="wamid.teste")

    monkeypatch.setattr(MockWhatsAppGateway, "send_template", send)
    async with _running(_settings(database_url=database_url)) as client:
        head = {"full_name": "Chefe", "phone": "21955551111", "age_bracket": "adult", "is_head": True}
        created = await client.post(
            "/api/admin/guests/families", json={"label": "Família", "max_slots": 2, "members": [head]}
        )
        family = AdminGuestFamilyView.model_validate_json(created.content)
        entered = await client.post("/api/invite/enter", json={"invite_code": family.invite_code})
        cookie = {"Cookie": entered.headers["set-cookie"].partition(";")[0]}
        companion = {"full_name": "Acompanhante", "age_bracket": "adult", "phone": "21955552222"}
        added = await client.put(
            "/api/invite/rsvp",
            headers=cookie,
            json={"actor_member_id": str(family.members[0].id), "responses": [], "new_companions": [companion]},
        )
        members = InviteSessionView.model_validate_json(added.content).family.members
        guest = next(str(member.id) for member in members if not member.is_head)
        async with asyncio.timeout(5):
            declined = await client.put(
                "/api/invite/rsvp",
                headers=cookie,
                json={"actor_member_id": guest, "responses": [{"member_id": guest, "rsvp_status": "declined"}]},
            )
        assert declined.status_code == 200
        assert sent == []
        answered.set()
    # O desligamento espera o alerta que já estava agendado.
    assert sent == ["21955551111"]


async def test_orders_have_a_strict_limit_per_ip(database_url: SecretStr) -> None:
    settings = _settings(
        database_url=database_url, trusted_proxies="10.0.0.0/8", rate_limit_orders=2, rate_limit_requests=6
    )
    async with _running(settings) as client:
        guest, other = {"X-Forwarded-For": "198.51.100.1"}, {"CF-Connecting-IP": "198.51.100.2"}
        codes = [(await client.post("/api/orders", json=pix_payload(), headers=guest)).status_code for _ in range(3)]
        # Tentativas inválidas também contam: é assim que se testa cartão roubado.
        assert codes == [400, 400, 429]
        blocked = await post_order(client, str(uuid4()))
        assert blocked.status_code == 201
        assert (await client.post("/api/orders", json=pix_payload(), headers=other)).status_code == 400
        assert [(await client.get("/api/catalog", headers=guest)).status_code for _ in range(4)] == [200] * 3 + [429]
        refused = await client.get("/api/catalog", headers=guest)
        assert int(refused.headers["retry-after"]) >= 1
        assert refused.headers["content-type"] == "application/problem+json"
        assert refused.headers["x-request-id"]
        assert refused.headers["x-content-type-options"] == "nosniff"
        for _ in range(8):
            assert (await client.get("/api/health", headers=guest)).status_code == 200
            # O /api/ready consulta o banco: aberto e sem limite, ocuparia a leitura de todo mundo.
            assert (await client.get("/api/ready", headers=guest)).status_code == 429
            assert (await client.post("/api/webhooks/asaas", headers=guest)).status_code == 401


@pytest.mark.parametrize(("configured", "other_brands"), [(21, 12), (12, 12), (6, 6)])
async def test_other_brands_never_get_more_installments(configured: int, other_brands: int) -> None:
    capabilities = composition.build_services(_settings(payment_max_installments=configured)).capabilities
    assert capabilities.max_installments == configured
    assert capabilities.max_installments_other_brands == other_brands


async def test_production_has_no_development_shortcuts(database_url: SecretStr) -> None:
    async with _running(production_settings(database_url)) as client:
        assert '"sandbox":false' in (await client.get("/api/catalog")).text
        for path in ("/api/docs", "/api/openapi.json"):
            assert (await client.get(path)).status_code == 404
        assert (await client.post(f"/api/dev/orders/{uuid4()}/confirm")).status_code == 404
        assert (await client.get("/api/admin/summary")).status_code == 401


async def test_a_database_out_of_reach_stops_the_startup_and_says_where_it_tried() -> None:
    """Quem opera o site só tem o log: ele precisa dizer que endereço não respondeu, e a senha não pode ir junto."""
    unreachable = SecretStr("postgresql://nossafase:senha-do-banco@127.0.0.1:1/nossafase")
    with pytest.raises(StorageError, match=r'connection to server at "127\.0\.0\.1", port 1 failed') as caught:
        async with _running(_settings(database_url=unreachable)):
            pass
    assert "senha-do-banco" not in "".join(traceback.format_exception(caught.value))


async def test_a_database_restart_costs_no_request(database_url: SecretStr) -> None:
    """O Azure derruba as conexões na manutenção. Mesmo com o pool cheio delas, o próximo pedido precisa passar."""
    async with _running(_settings(database_url=database_url, db_pool_min_size=10)) as client:
        assert (await client.get("/api/ready")).status_code == 200
        _drop_connections(database_url)
        assert (await post_order(client, str(uuid4()))).status_code == 201


async def test_ready_follows_the_database_down_and_back_up(
    database_url: SecretStr, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Em produção são 5 segundos, que aqui só esperariam por uma conexão que não vem.
    monkeypatch.setattr("app.infra.db.database._CHECKOUT_SECONDS", 0.2)
    async with _running(_settings(database_url=database_url)) as client:
        assert (await client.get("/api/ready")).status_code == 200
        with _out_of_service(database_url):
            assert (await client.get("/api/ready")).status_code == 503
        async with asyncio.timeout(10):
            while (answer := await client.get("/api/ready")).status_code != 200:
                assert answer.status_code == 503
                await asyncio.sleep(0.05)


async def test_background_work_restarts_after_a_crash(
    monkeypatch: pytest.MonkeyPatch, database_url: SecretStr, caplog: pytest.LogCaptureFixture
) -> None:
    calls = 0
    recovered = asyncio.Event()

    async def flaky(_self: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            message = "defeito"
            raise RuntimeError(message)
        recovered.set()
        await asyncio.sleep(30)

    monkeypatch.setattr("app.application.order_sweeper.OrderSweeper.run", flaky)
    monkeypatch.setattr(composition, "_RESTART_PAUSE_SECONDS", 0)
    async with _running(_settings(database_url=database_url)):
        async with asyncio.timeout(5):
            _ = await recovered.wait()
    assert "background_task_crashed" in caplog.text


async def test_stop_signal_reaches_the_app_and_the_server(database_url: SecretStr) -> None:
    received: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda number, _frame: received.append(number))
    try:
        services = composition.build_services(_settings(database_url=database_url))
        async with services.lifespan():
            with services.order_streams.notifier.subscribe(OrderId(uuid4())) as stopped:
                signal.raise_signal(signal.SIGTERM)
                async with asyncio.timeout(5):
                    _ = await stopped.wait()
        assert received == [signal.SIGTERM]
        signal.raise_signal(signal.SIGTERM)
        assert len(received) == 2
    finally:
        _ = signal.signal(signal.SIGTERM, previous)


async def test_module_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    started: dict[str, object] = {}

    def run(app: str, **options: object) -> None:
        started.update(options, app=app)

    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setenv("NOSSAFASE_PORT", "8123")
    _ = runpy.run_module("app", run_name="__main__")
    assert started["app"] == "app.main:app"
    assert started["port"] == 8123
    assert started["workers"] == 1
    assert started["proxy_headers"] is False


async def test_asgi_entry_point_starts_with_no_configuration() -> None:
    module = runpy.run_module("app.main")
    assert isinstance(module["app"], FastAPI)
