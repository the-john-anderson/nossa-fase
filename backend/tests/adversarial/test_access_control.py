"""Quem não tem a credencial não vê nada, nem descobre se o recurso existe."""

import json
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4, uuid7

import pytest
from pydantic import TypeAdapter

from app.api.routers.admin import ADMIN_SESSION_COOKIE
from tests.adversarial.support import (
    JSON,
    QUADRO,
    SHOP,
    Door,
    as_object,
    assert_problem,
    both_doors,
    order_id_of,
    order_token_of,
    raw_request,
    submit,
)
from tests.conftest import ADMIN_SESSION, PLANNER_COOKIE, PLANNER_EMAIL, WEBHOOK_TOKEN
from tests.factories import PaymentEventFactory, quadro_payload

if TYPE_CHECKING:
    import httpx

    from tests.conftest import World

pytestmark = pytest.mark.anyio

# Muda a cada requisição por definição; o resto do corpo não pode variar.
_VOLATILE = ("request_id", "trace_id", "instance")
_paths: TypeAdapter[dict[str, dict[str, object]]] = TypeAdapter(dict[str, dict[str, object]])


def _shape(response: httpx.Response) -> dict[str, object]:
    return {name: value for name, value in as_object(response).items() if name not in _VOLATILE}


@pytest.mark.parametrize("suffix", ["", "/events"])
@pytest.mark.parametrize(
    ("first", "second"),
    [(SHOP, SHOP), (SHOP, QUADRO), (QUADRO, SHOP), (QUADRO, QUADRO)],
    ids=["lojinha e lojinha", "lojinha e quadro", "quadro e lojinha", "quadro e quadro"],
)
async def test_orders_are_isolated_from_each_other(
    client: httpx.AsyncClient, world: World, first: Door, second: Door, suffix: str
) -> None:
    mine, theirs = await first.submit(client), await second.submit(client)
    client.cookies.clear()
    # Com o pedido pago, o SSE de quem tem a credencial termina sozinho.
    paid = PaymentEventFactory.build(order_id=order_id_of(mine), value=Decimal(first.total))
    assert await world.payment_events.handle(paid)
    path = f"/api/orders/{order_id_of(mine)}{suffix}"
    missing = f"/api/orders/{uuid7()}{suffix}"
    refused = [
        await client.get(path),
        await client.get(path, headers={"Cookie": f"order_token={order_token_of(theirs)}"}),
        await client.get(path, headers={"Cookie": "order_token="}),
        await client.get(path, headers={"Cookie": f"order_token={'x' * 5000}"}),
        await client.get(path, headers={"Cookie": f"order_token={order_token_of(mine)}x"}),
        await client.get(path, headers={"Cookie": f"ORDER_TOKEN={order_token_of(mine)}"}),
        await client.get(path, params={"order_token": order_token_of(mine)}),
        await client.get(path, headers={"order-token": order_token_of(mine)}),
        await client.get(missing, headers={"Cookie": f"order_token={order_token_of(mine)}"}),
        await client.get(missing),
    ]
    for response in refused:
        _ = assert_problem(response, 404, "not-found")
        assert "set-cookie" not in response.headers
    assert all(_shape(response) == _shape(refused[0]) for response in refused)
    own = await client.get(path, headers={"Cookie": f"order_token={order_token_of(mine)}"})
    assert own.status_code == 200
    assert '"status":"paid"' in own.text


@both_doors
async def test_the_token_hash_is_not_a_credential(client: httpx.AsyncClient, world: World, door: Door) -> None:
    order_id = order_id_of(await door.submit(client))
    client.cookies.clear()
    (stored,) = await world.orders.token_hashes(order_id)
    response = await client.get(f"/api/orders/{order_id}", headers={"Cookie": f"order_token={stored}"})
    _ = assert_problem(response, 404, "not-found")


@both_doors
async def test_replays_do_not_pile_up_credentials(client: httpx.AsyncClient, world: World, door: Door) -> None:
    """Toda consulta ao pedido lê as credenciais dele: sem teto, um pedido só viraria uma leitura cara para sempre."""
    key = str(uuid4())
    answers = [await door.submit(client, key=key) for _ in range(25)]
    order_id = order_id_of(answers[0])
    assert len(await world.orders.token_hashes(order_id)) == 10
    client.cookies.clear()
    for answer, status in ((answers[0], 404), (answers[14], 404), (answers[15], 200), (answers[-1], 200)):
        cookie = {"Cookie": f"order_token={order_token_of(answer)}"}
        assert (await client.get(f"/api/orders/{order_id}", headers=cookie)).status_code == status


@pytest.mark.parametrize(("door", "field"), [(SHOP, "message"), (QUADRO, "frame_name")], ids=["lojinha", "quadro"])
async def test_a_replay_with_other_data_gives_no_access(client: httpx.AsyncClient, door: Door, field: str) -> None:
    key = str(uuid4())
    created = await door.submit(client, key=key)
    client.cookies.clear()
    conflict = await door.submit(client, key=key, **{field: "Quero ver o pedido alheio"})
    _ = assert_problem(conflict, 409, "idempotency-conflict")
    assert "set-cookie" not in conflict.headers
    assert str(order_id_of(created)) not in conflict.text


@pytest.mark.parametrize(("first", "then"), [(SHOP, QUADRO), (QUADRO, SHOP)], ids=["no quadro", "na lojinha"])
async def test_the_key_of_one_door_gives_no_access_at_the_other(
    client: httpx.AsyncClient, world: World, first: Door, then: Door
) -> None:
    key = str(uuid4())
    created = await first.submit(client, key=key)
    client.cookies.clear()
    conflict = await then.submit(client, key=key)
    _ = assert_problem(conflict, 409, "idempotency-conflict")
    assert "set-cookie" not in conflict.headers
    assert str(order_id_of(created)) not in conflict.text
    assert len(world.gateway.charges) == 1


@pytest.mark.parametrize(
    "path",
    [
        "/api/orders/quadro/",
        "/api/orders//quadro",
        "//api/orders/quadro",
        "/API/orders/quadro",
        "/api/orders/Quadro",
        "/api/orders/QUADRO",
        "/api/orders/\uff51uadro",
        "/api/orders/./quadro",
        "/api/orders/../orders/quadro",
        "/api/orders/quadro/.",
        "/api/orders/quadro/../quadro",
        "/api/orders/quadro/quadro",
        "/api/orders/quadro/events",
        "/api/orders/quadro;x=1",
        "/api/orders/quadro?x=1",
        "/api/orders/quadro\n",
        "/api/orders/quadro\x00",
        "/api/orders/quadro ",
        "/api/orders%2Fquadro",
        "/api/orders\\quadro",
    ],
)
async def test_quadro_path_variants_create_nothing(world: World, path: str) -> None:
    """O limite estrito compara o caminho exato: se a rota aceitasse uma variante, ela criaria pedidos sem limite.

    O caminho entra já decodificado, como o servidor o entrega ao app: aqui, `%2F` foi codificado duas vezes.
    """
    headers = [(b"content-type", JSON.encode()), (b"idempotency-key", str(uuid4()).encode())]
    response = await raw_request(world.app, path, headers=headers, chunks=[json.dumps(quadro_payload()).encode()])
    # Outra rota de pedidos responderia 201 ou 422.
    assert response.status in {404, 405}
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    ("target", "status", "slug"),
    [
        ("", 422, "validation"),
        ("?limit=50", 422, "validation"),
        ("/events", 422, "validation"),
        ("/", 404, "not-found"),
    ],
)
async def test_the_quadro_address_lists_nothing(client: httpx.AsyncClient, target: str, status: int, slug: str) -> None:
    created = await QUADRO.submit(client)
    client.cookies.clear()
    cookie = {"Cookie": f"order_token={order_token_of(created)}"}
    answer = await client.get(f"{QUADRO.path}{target}", headers=cookie)
    _ = assert_problem(answer, status, slug)
    assert "set-cookie" not in answer.headers
    for private in (str(order_id_of(created)), "Tio Carlos", "Maria"):
        assert private not in answer.text


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"])
async def test_only_post_reaches_the_quadro(client: httpx.AsyncClient, world: World, method: str) -> None:
    headers = {"Idempotency-Key": str(uuid4())}
    refused = await client.request(method, QUADRO.path, json=quadro_payload(), headers=headers)
    assert (refused.status_code, refused.headers["allow"]) == (405, "POST")
    assert world.gateway.charges == {}


_PUBLIC_ADMIN_AUTH = {
    ("POST", "/api/admin/auth/request-code"),
    ("POST", "/api/admin/auth/verify-code"),
    ("POST", "/api/admin/auth/logout"),
}


_PLANNER_ALLOWED_PREFIXES = (
    "/api/admin/auth/",
    "/api/admin/event-settings",
    "/api/admin/rsvp-rounds",
    "/api/admin/guests",
    "/api/admin/whatsapp",
    "/api/admin/checkin",
)


def _fill_path(path: str, value: str) -> str:
    return (
        path.replace("{entry_id}", value)
        .replace("{order_id}", value)
        .replace("{buyer_id}", value)
        .replace("{family_id}", value)
        .replace("{member_id}", value)
        .replace("{round_id}", value)
        .replace("{pin_id}", value)
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Cookie": f"{ADMIN_SESSION_COOKIE}="},
        {"Cookie": f"{ADMIN_SESSION_COOKIE}=lixo"},
        {"Cookie": f"{ADMIN_SESSION_COOKIE}={ADMIN_SESSION}x"},
        {"Authorization": f"Bearer {ADMIN_SESSION}"},
        {"Cf-Access-Jwt-Assertion": ADMIN_SESSION},
        {"Cf-Access-Authenticated-User-Email": "noivos@example.com"},
        {"X-Forwarded-User": "noivos@example.com"},
    ],
)
async def test_every_admin_route_checks_identity_first(
    client: httpx.AsyncClient, world: World, headers: dict[str, str]
) -> None:
    paths = _paths.validate_python(world.app.openapi()["paths"])
    documented = {
        (method.upper(), path)
        for path, operations in paths.items()
        if path.startswith("/api/admin")
        for method in operations
    } - _PUBLIC_ADMIN_AUTH
    assert len(documented) >= 8
    for method, path in sorted(documented):
        # Parâmetros inválidos também dão 401: a validação não pode responder antes da identidade.
        valid_id = str(uuid4())
        for target in (
            _fill_path(path, valid_id),
            _fill_path(path, "x") + "?limit=-1&before=x",
        ):
            response = await client.request(method, target, headers=headers, content=b"{")
            _ = assert_problem(response, 401, "unauthorized")


async def test_planner_is_forbidden_from_couple_only_routes(client: httpx.AsyncClient, world: World) -> None:
    me = await client.get("/api/admin/auth/me", headers=PLANNER_COOKIE)
    assert me.status_code == 200
    assert me.json() == {"email": PLANNER_EMAIL, "role": "planner"}

    paths = _paths.validate_python(world.app.openapi()["paths"])
    couple_only = {
        (method.upper(), path)
        for path, operations in paths.items()
        if path.startswith("/api/admin") and not path.startswith(_PLANNER_ALLOWED_PREFIXES)
        for method in operations
    }
    assert len(couple_only) >= 10
    valid_id = str(uuid4())
    for method, path in sorted(couple_only):
        for target in (_fill_path(path, valid_id), _fill_path(path, "x") + "?limit=-1&before=x"):
            response = await client.request(method, target, headers=PLANNER_COOKIE, content=b"{")
            _ = assert_problem(response, 403, "forbidden")

    # A cerimonialista acessa as rotas de convidados, rodadas, configurações e WhatsApp.
    for path in (
        "/api/admin/event-settings",
        "/api/admin/rsvp-rounds",
        "/api/admin/guests/summary",
        "/api/admin/guests/families",
        "/api/admin/whatsapp/messages",
    ):
        allowed = await client.get(path, headers=PLANNER_COOKIE)
        assert allowed.status_code == 200, (path, allowed.text)


async def test_invite_routes_never_expose_private_event_info_without_valid_session(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"Cookie": "nossafase_guest_session="}, {"Cookie": "nossafase_guest_session=lixo.assinatura"}):
        for method, path in (
            ("GET", "/api/invite/session"),
            ("PUT", "/api/invite/rsvp"),
            ("GET", "/api/invite/qr.png"),
            ("GET", "/api/invite/qr.svg"),
        ):
            response = await client.request(method, path, headers=headers, content=b"{}")
            _ = assert_problem(response, 401, "unauthorized")
            assert "Espaço" not in response.text
            assert "wa.me" not in response.text


@pytest.mark.parametrize(
    "path", ["/api/admin", "/api/admin/", "/api//admin/summary", "/api/admin/summary/", "/API/admin/summary"]
)
async def test_path_variants_do_not_reach_the_admin(client: httpx.AsyncClient, path: str) -> None:
    _ = assert_problem(await client.get(path), 404, "not-found")


@pytest.mark.parametrize("token", [None, "", WEBHOOK_TOKEN[:-1], WEBHOOK_TOKEN + "x", WEBHOOK_TOKEN.upper()])
async def test_webhook_refuses_before_reading_the_event(
    client: httpx.AsyncClient, world: World, token: str | None
) -> None:
    created = await submit(client)
    event = PaymentEventFactory.build(order_id=order_id_of(created))
    headers = {} if token is None else {"asaas-access-token": token}
    for body in (event.model_dump_json(), "lixo"):
        response = await client.post("/api/webhooks/asaas", content=body, headers=headers)
        _ = assert_problem(response, 401, "unauthorized")
    assert world.signals.notified == []


@pytest.mark.parametrize("signature", [None, "", "sha256=0000", "md5=abcd", "sha256=\xe9"])
async def test_whatsapp_webhook_refuses_before_reading_body(client: httpx.AsyncClient, signature: str | None) -> None:
    headers = {} if signature is None else {b"X-Hub-Signature-256": signature.encode("latin-1")}
    for body in ('{"object":"whatsapp_business_account"}', "lixo"):
        response = await client.post("/api/webhooks/whatsapp", content=body, headers=headers)
        _ = assert_problem(response, 401, "unauthorized")
    bad_verify = await client.get(
        "/api/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "errado", "hub.challenge": "abc123"},
    )
    _ = assert_problem(bad_verify, 401, "unauthorized")
