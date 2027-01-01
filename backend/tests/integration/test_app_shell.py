import asyncio
from typing import TYPE_CHECKING

import httpx
import pytest
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr, TypeAdapter

from app.application.keyed_lock import KeyedLock
from app.domain.errors import StorageError
from app.infra.db.database import Database
from app.infra.db.rows import fetch_all
from tests.conftest import build_world
from tests.postgres import query

if TYPE_CHECKING:
    from app.domain.models import Catalog
    from tests.conftest import World

pytestmark = pytest.mark.anyio

_objects: TypeAdapter[dict[str, object]] = TypeAdapter(dict[str, object])
_paths: TypeAdapter[dict[str, dict[str, dict[str, object]]]] = TypeAdapter(dict[str, dict[str, dict[str, object]]])


async def test_health_ready_and_catalog(client: httpx.AsyncClient, world: World) -> None:
    assert (await client.get("/api/health")).json() == {"status": "ok"}
    assert (await client.get("/api/ready")).json() == {"status": "ok"}
    catalog = await client.get("/api/catalog")
    assert '"max_order_total":"50000.00"' in catalog.text
    assert '"min_charge":"5.00"' in catalog.text
    assert '"max_installments":21,"max_installments_other_brands":12' in catalog.text
    assert catalog.headers["x-content-type-options"] == "nosniff"
    await world.database.close()
    assert (await client.get("/api/ready")).status_code == 503


async def test_unknown_routes_and_methods(client: httpx.AsyncClient) -> None:
    missing = await client.get("/api/nada")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == "application/problem+json"
    assert set(_objects.validate_json(missing.content)) >= {
        "type",
        "title",
        "status",
        "detail",
        "instance",
        "request_id",
        "trace_id",
    }
    refused = await client.delete("/api/catalog")
    assert refused.status_code == 405
    assert refused.headers["allow"] == "GET"
    assert _objects.validate_json(refused.content)["type"] == "urn:nossafase:error:method-not-allowed"


async def test_internal_errors_reveal_nothing(client: httpx.AsyncClient, world: World) -> None:
    await world.database.close()
    response = await client.get("/api/mural")
    assert response.status_code == 500
    assert "banco" not in response.text
    assert response.headers["x-request-id"]
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_openapi_describes_the_order_body(database: Database, catalog: Catalog, world: World) -> None:
    documented = build_world(database, catalog, world.gateway, docs_enabled=True)
    transport = httpx.ASGITransport(app=documented.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        document = await client.get("/api/openapi.json")
    assert '"$ref":"#/components/schemas/PlaceOrder"' in document.text
    assert "$defs" not in document.text
    for name in ("LineInput", "CardPayment", "HideEntry", "PlaceQuadroOrder"):
        assert f'"{name}":' in document.text
    paths = _paths.validate_python(_objects.validate_json(document.content)["paths"])
    key = {"name": "Idempotency-Key", "in": "header", "required": True, "schema": {"type": "string", "format": "uuid"}}
    for path, command in (("/api/orders", "PlaceOrder"), ("/api/orders/quadro", "PlaceQuadroOrder")):
        operation = paths[path]["post"]
        body = {"schema": {"$ref": f"#/components/schemas/{command}"}}
        assert operation["requestBody"] == {"required": True, "content": {"application/json": body}}
        assert operation["parameters"] == [key]


async def _write_half_and_fail(database: Database) -> None:
    async with database.transaction() as connection:
        _ = await connection.execute(
            "INSERT INTO webhook_events (event_id, type, received_at) VALUES ('a', 'b', now())"
        )
        _ = await connection.execute("INSERT INTO orders (id) VALUES (uuidv7())")


async def test_database_reopens_and_rolls_back(database_url: SecretStr) -> None:
    for _ in range(2):
        database = Database(database_url)
        await database.open()
        assert await database.is_ready()
        with pytest.raises(StorageError, match="NotNullViolation 23502 orders"):
            await _write_half_and_fail(database)
        # A primeira gravação era válida, e foi desfeita junto com a que falhou.
        assert query(database_url, "SELECT * FROM webhook_events") == []
        await database.close()
        assert not await database.is_ready()


async def _session(url: SecretStr, *, options: str) -> dict[object, object]:
    """O que vale na conexão que grava, quando a URL do banco já traz opções."""
    database = Database(SecretStr(make_conninfo(url.get_secret_value(), options=options)))
    await database.open()
    async with database.transaction() as connection:
        rows = await fetch_all(connection, "SELECT name, setting FROM pg_settings WHERE source = 'client'", {})
    await database.close()
    return {row["name"]: row["setting"] for row in rows}


async def test_every_commit_reaches_the_disk(database_url: SecretStr) -> None:
    """Só o `synchronous_commit` garante o pagamento já confirmado ao Asaas depois de uma queda de luz.

    O PostgreSQL vem com ele ligado. O servidor dos testes o desliga para ganhar tempo, então aqui a URL o liga de novo.
    """
    assert (await _session(database_url, options="-c synchronous_commit=on"))["synchronous_commit"] == "on"


async def test_the_url_cannot_change_the_time_zone_nor_the_limits(database_url: SecretStr) -> None:
    loose = "-c timezone=America/Sao_Paulo -c statement_timeout=0 -c lock_timeout=0"
    assert await _session(database_url, options=loose) == {
        "application_name": "nossafase",
        "TimeZone": "UTC",
        "statement_timeout": "15000",
        "lock_timeout": "5000",
        "idle_in_transaction_session_timeout": "30000",
    }


async def test_keyed_lock_serialises_only_the_same_key() -> None:
    locks: KeyedLock[str] = KeyedLock()
    running: list[str] = []

    async def work(key: str) -> None:
        async with locks.hold(key):
            assert key not in running
            running.append(key)
            await asyncio.sleep(0)
            running.remove(key)

    _ = await asyncio.gather(*(work(key) for key in "aabbab"))
    assert running == []
