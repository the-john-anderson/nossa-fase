"""Corpos hostis: gigantes, profundos, mentirosos, ambíguos e com preço adulterado."""

import gzip
import json
import re
import unicodedata
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from app.domain.models import PRIVACY_VERSION, OrderId
from tests.adversarial.production import Production, running_production
from tests.adversarial.support import (
    JSON,
    QUADRO,
    Door,
    as_object,
    assert_problem,
    both_doors,
    error_fields,
    order_id_of,
    raw_request,
    submit,
)
from tests.conftest import ADMIN_COOKIE, post_order
from tests.factories import (
    VALID_CPF,
    VALID_PHONE,
    card_payment,
    pix_automatic_payment,
    pix_payload,
    quadro_payload,
    two_cards_payment,
)
from tests.fake_http import body_of, number_text
from tests.postgres import PostgresServer, query

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

    import httpx
    from pydantic import SecretStr

    from tests.conftest import World

pytestmark = pytest.mark.anyio

LIMIT = 32 * 1024


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    """Vale pelo arquivo inteiro: as propriedades mandam centenas de pedidos à mesma loja."""
    return "asyncio"


@pytest.fixture(scope="module")
def shop_url(postgres: PostgresServer) -> Generator[SecretStr]:
    with postgres.new_database() as url:
        yield url


@pytest.fixture(scope="module")
async def running(shop_url: SecretStr) -> AsyncGenerator[Production]:
    """Loja montada como em produção: o valor é conferido no que o Asaas recebe, e não só na resposta do site."""
    async with running_production(shop_url, rate_limit_orders=100_000, rate_limit_requests=100_000) as shop:
        yield shop


def _headers() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid4()), "Content-Type": JSON}


def _raw_headers(*extra: tuple[bytes, bytes]) -> list[tuple[bytes, bytes]]:
    return [(b"content-type", JSON.encode()), (b"idempotency-key", str(uuid4()).encode()), *extra]


@pytest.mark.parametrize("path", ["/api/orders", "/api/orders/quadro", "/api/webhooks/asaas", "/api/nada"])
async def test_oversized_bodies_are_refused_everywhere(client: httpx.AsyncClient, path: str) -> None:
    response = await client.post(path, content=b" " * (LIMIT + 1), headers=_headers())
    _ = assert_problem(response, 413, "payload-too-large")


async def test_the_whatsapp_webhook_takes_bigger_batches_but_not_endless_ones(client: httpx.AsyncClient) -> None:
    path = "/api/webhooks/whatsapp"
    accepted = await client.post(path, content=b" " * (LIMIT + 1), headers=_headers())
    _ = assert_problem(accepted, 401, "unauthorized")
    refused = await client.post(path, content=b" " * (3 * 1024 * 1024 + 1), headers=_headers())
    _ = assert_problem(refused, 413, "payload-too-large")


@both_doors
@pytest.mark.parametrize(
    "declared", [b"99999999999", b"9" * 5000, b"-1", b"1e9", b"", b"0", b"\xb2", b"10, 10", b"0x10"]
)
async def test_the_declared_length_is_never_trusted(world: World, door: Door, declared: bytes) -> None:
    headers = _raw_headers((b"content-length", declared))
    response = await raw_request(world.app, door.path, headers=headers, chunks=[b"x" * 1024] * 40)
    assert response.status == 413
    assert b"payload-too-large" in response.body


async def test_a_huge_declared_length_with_a_small_body_does_not_crash(world: World) -> None:
    headers = _raw_headers((b"content-length", b"9" * 5000))
    response = await raw_request(world.app, "/api/orders", headers=headers, chunks=[b"{}"])
    assert response.status == 413


@both_doors
async def test_an_order_sent_byte_by_byte_still_works(world: World, door: Door) -> None:
    body = json.dumps(door.payload()).encode()
    chunks = [body[index : index + 1] for index in range(len(body))]
    response = await raw_request(world.app, door.path, headers=_raw_headers(), chunks=chunks)
    assert response.status == 201


@both_doors
@pytest.mark.parametrize(
    "body",
    [
        b"[" * 16_000,
        b'{"a":' * 5_000 + b"1" + b"}" * 5_000,
        b'{"lines":' + b"[" * 10_000 + b"]" * 10_000 + b"}",
        b"",
        b"null",
        b"[]",
        b'"texto"',
        b"\xff\xfe{\x00}\x00",
        b"\xef\xbb\xbf{}",
        b'{"nickname":"\xc3\x28"}',
        b'{"nickname":"\\ud800"}',
        b"{'nickname': 'aspas simples'}",
        b"{} {}",
    ],
)
async def test_broken_json_is_a_plain_422(client: httpx.AsyncClient, door: Door, body: bytes) -> None:
    response = await client.post(door.path, content=body, headers=_headers())
    _ = assert_problem(response, 422, "validation")


@both_doors
@pytest.mark.parametrize(
    "content_type",
    ["", "text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", "application/jsonp"],
)
async def test_only_json_is_read(client: httpx.AsyncClient, world: World, door: Door, content_type: str) -> None:
    headers = _headers() | {"Content-Type": content_type}
    response = await client.post(door.path, content=json.dumps(door.payload()), headers=headers)
    _ = assert_problem(response, 422, "validation")
    hidden = await client.patch(
        f"/api/admin/mural/{uuid4()}",
        content=b'{"hidden":true}',
        headers=ADMIN_COOKIE | {"Content-Type": content_type},
    )
    _ = assert_problem(hidden, 422, "validation")
    assert world.gateway.charges == {}


@both_doors
async def test_compressed_bodies_are_not_expanded(client: httpx.AsyncClient, door: Door) -> None:
    bomb = gzip.compress(b" " * 5_000_000 + json.dumps(door.payload()).encode())
    assert len(bomb) < LIMIT
    response = await client.post(door.path, content=bomb, headers=_headers() | {"Content-Encoding": "gzip"})
    _ = assert_problem(response, 422, "validation")


async def test_a_duplicated_key_cannot_show_one_price_and_charge_another(
    client: httpx.AsyncClient, world: World
) -> None:
    body = json.dumps(pix_payload()).replace('"amount": "320.00"', '"amount": "5.00", "amount": "900.00"')
    response = await client.post("/api/orders", content=body, headers=_headers())
    assert response.status_code == 201
    order = await world.orders.get(order_id_of(response))
    assert order is not None
    assert as_object(response)["total"] == f"{order.total:.2f}" == "901.00"


@pytest.mark.parametrize(
    "amount",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        "1e400",
        "320.00",
        "true",
        "null",
        "{}",
        '["320.00"]',
        *(
            json.dumps(text)
            for text in (
                "NaN",
                "Infinity",
                "-5.00",
                "-0.00",
                "0.00",
                "5e1",
                "+5.00",
                " 5.00",
                "5.00\n",
                "5.000",
                "5,00",
                "1.000.00",
                "\u0665.\u0660\u0660",
                "00000005.00",
                "5.00\u0000",
            )
        ),
    ],
)
async def test_absurd_amounts_are_refused(client: httpx.AsyncClient, world: World, amount: str) -> None:
    body = json.dumps(pix_payload()).replace('"amount": "320.00"', f'"amount": {amount}')
    response = await client.post("/api/orders", content=body, headers=_headers())
    problem = assert_problem(response, 422, "validation")
    assert "lines.0.amount" in str(problem.get("errors")) or "JSON" in str(problem.get("errors"))
    assert world.gateway.charges == {}


@pytest.mark.parametrize("extra", ["price", "percent", "name", "overkill", "discount"])
async def test_the_price_list_is_not_negotiable(client: httpx.AsyncClient, extra: str) -> None:
    line = {"item_id": "sofa-soneca", "amount": "320.00", extra: "0.01"}
    _ = assert_problem(await submit(client, lines=[line]), 422, "validation")


@pytest.mark.parametrize(
    "extra",
    [
        "total",
        "gifts_total",
        "immortal_total",
        "status",
        "id",
        "paid_at",
        "charge_state",
        "privacy_accepted_at",
        "anonymized_at",
        # Do quadro: um pedido da lojinha não pode pôr um nome na parede.
        "origin",
        "frame_name",
        "amount",
    ],
)
async def test_server_side_fields_cannot_be_sent(client: httpx.AsyncClient, extra: str) -> None:
    _ = assert_problem(await submit(client, **{extra: "0.01"}), 422, "validation")


async def test_the_total_includes_the_immortal_upgrade(client: httpx.AsyncClient, world: World) -> None:
    lines = [{"item_id": "sofa-soneca", "amount": "0.01"}, {"item_id": "air-fryer", "amount": "0.02"}]
    created = await submit(client, lines=lines, immortal_tier="legendary")
    assert created.status_code == 201
    order = await world.orders.get(OrderId(order_id_of(created)))
    assert order is not None
    assert order.total == Decimal("100.03")
    _ = assert_problem(await submit(client, lines=lines), 422, "below-floor")


@pytest.mark.parametrize(
    "changes",
    [
        {"nickname": {"$ne": None}},
        {"nickname": ["a"]},
        {"message": 1},
        {"immortal_tier": "GOLD"},
        {"immortal_tier": None},
        {"lines": {"item_id": "sofa-soneca"}},
        {"lines": [{"item_id": "sofa-soneca", "amount": "320.00"}] * 2},
        {"lines": [{"item_id": f"item-{n}", "amount": "1.00"} for n in range(101)]},
        {"payer": None},
        {"payer": {"full_name": "A", "cpf": VALID_CPF, "email": "a@b.com\r\nBcc: x@y.com", "phone": VALID_PHONE}},
        {"payer": {"full_name": "A\u202e", "cpf": VALID_CPF, "email": "a@b.com", "phone": VALID_PHONE}},
        {"payer": {"full_name": "A", "cpf": int(VALID_CPF), "email": "a@b.com", "phone": VALID_PHONE}},
        {"payer": {"full_name": "A", "cpf": VALID_CPF, "email": "a@b.com", "phone": int(VALID_PHONE)}},
        {"payer": {"full_name": "A", "cpf": VALID_CPF, "email": "a@b.com"}},
        {"payment": card_payment() | {"installments": "3"}},
        {"payment": card_payment() | {"installments": 0}},
        {"payment": card_payment() | {"installments": -3}},
        {"payment": card_payment() | {"installments": 10**30}},
        {"payment": card_payment() | {"method": "pix"}},
        {"payment": {"method": "pix", "installments": 3}},
    ],
)
async def test_type_confusion_is_refused(client: httpx.AsyncClient, world: World, changes: dict[str, object]) -> None:
    _ = assert_problem(await post_order(client, str(uuid4()), **changes), 422, "validation")
    assert world.gateway.charges == {}


@pytest.mark.parametrize("item_id", ["' OR 1=1 --", "../../etc/passwd", "SOFA-SONECA", "sofa-soneca\u0000", "🛋"])
async def test_item_ids_are_looked_up_not_interpreted(client: httpx.AsyncClient, item_id: str) -> None:
    response = await submit(client, lines=[{"item_id": item_id, "amount": "320.00"}])
    _ = assert_problem(response, 422, "unknown-item")
    assert item_id not in response.text


@pytest.mark.parametrize(
    "query",
    ["limit=0", "limit=51", "limit=-1", "limit=1e1", f"limit={'9' * 5000}", "before=x", "before=' OR 1=1", "limit="],
)
async def test_hostile_mural_queries(client: httpx.AsyncClient, query: str) -> None:
    _ = assert_problem(await client.get(f"/api/mural?{query}"), 422, "validation")


@both_doors
@pytest.mark.parametrize("key", ["", "x", "\xe3", "0" * 5000, "' OR 1=1 --", "00000000-0000-0000-0000-00000000000g"])
async def test_hostile_idempotency_keys(client: httpx.AsyncClient, door: Door, key: str) -> None:
    headers = [(b"idempotency-key", key.encode("latin-1")), (b"content-type", JSON.encode())]
    response = await client.post(door.path, content=json.dumps(door.payload()), headers=headers)
    _ = assert_problem(response, 400, "idempotency-key-missing")


# --- Quadro dos Apoiadores: valor livre e um nome para a parede ---------------------------------------------------

MIN_CENTS = 500
MAX_CENTS = 5_000_000
MONEY = re.compile(r"[0-9]{1,7}\.[0-9]{2}")
ZWJ = "\u200d"
# Para o Unicode são letras, marcas e símbolos, mas não mostram nada.
BLANKS = "\u034f\u115f\u2800\u3164\uffa0\ufe00\U000e0100"
# Controles, marcas de direção, espaços disfarçados, emojis e letras que mudam de tamanho na forma padrão do Unicode.
HOSTILE_CHARS = BLANKS + (
    "A <'\"e\u0301\u0958👩❤\ufe0f\t\r\n\x00\x1b\x85\xa0\xad\u061c\u200b\u200d\u2028\u202e\u2060\u2066"
    "\u3000\ue000\ufeff\ufffe\U000e0041"
)


def _charged(running: Production, created: httpx.Response) -> str:
    """O valor deste pedido no JSON que o Asaas recebeu, exatamente como foi escrito."""
    charge = running.network.sent("payments")[-1]
    assert body_of(charge)["externalReference"] == str(order_id_of(created))
    return number_text(charge, "totalValue" if "installmentCount" in body_of(charge) else "value")


def _count_orders(url: SecretStr) -> int:
    return len(query(url, "SELECT id FROM orders"))


def _reais(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _is_accepted(amount: object) -> bool:
    if not isinstance(amount, str) or MONEY.fullmatch(amount) is None:
        return False
    return MIN_CENTS <= int(amount.replace(".", "")) <= MAX_CENTS


def _refused_amounts() -> st.SearchStrategy[object]:
    """Fora da faixa, quase dinheiro, texto qualquer e o que nem texto é."""
    out_of_range = st.integers(min_value=0, max_value=MIN_CENTS - 1) | st.integers(MAX_CENTS + 1, 999_999_999)
    almost_money = st.from_regex(r"[-+ ]?\d{1,9}[.,eE]?\d{0,3}\s?", fullmatch=True)
    not_text = st.integers() | st.floats() | st.booleans() | st.none() | st.lists(st.just("50.00"), max_size=2)
    amounts = out_of_range.map(_reais) | almost_money | st.text(max_size=12) | not_text
    return amounts.filter(lambda amount: not _is_accepted(amount))


@st.composite
def _gifts(draw: st.DrawFn) -> tuple[int, int | None]:
    """Centavos e parcelas que o site aceita. Sem parcelas é Pix."""
    cents = draw(st.integers(min_value=MIN_CENTS, max_value=MAX_CENTS))
    return cents, draw(st.none() | st.integers(min_value=1, max_value=min(21, cents // MIN_CENTS)))


@given(gift=_gifts())
@example(gift=(MIN_CENTS, None))
@example(gift=(MIN_CENTS, 1))
@example(gift=(MAX_CENTS, None))
@example(gift=(MAX_CENTS, 21))
async def test_any_amount_in_range_is_charged_to_the_cent(running: Production, gift: tuple[int, int | None]) -> None:
    cents, installments = gift
    payment = {"method": "pix"} if installments is None else card_payment(installments=installments)
    created = await QUADRO.submit(running.client, amount=_reais(cents), payment=payment)
    assert created.status_code == 201, created.text
    shown = as_object(created)
    assert (shown["total"], shown["gifts_total"], shown["immortal_total"]) == (_reais(cents), _reais(cents), "0.00")
    assert Decimal(_charged(running, created)) * 100 == cents


@given(amount=_refused_amounts())
@example(amount="0.00")
@example(amount="4.99")
@example(amount="50000.01")
@example(amount="9999999.99")
async def test_any_other_amount_creates_neither_order_nor_charge(
    running: Production, shop_url: SecretStr, amount: object
) -> None:
    before = _count_orders(shop_url), len(running.network.requests)
    # O cliente HTTP não aceita escrever NaN, mas quem ataca escreve.
    body = json.dumps(quadro_payload(amount=amount))
    refused = await running.client.post(QUADRO.path, content=body, headers=_headers())
    assert refused.status_code == 422, refused.text
    assert "set-cookie" not in refused.headers
    assert (_count_orders(shop_url), len(running.network.requests)) == before


@pytest.mark.parametrize(("first", "last"), [("5.00", "900.00"), ("900.00", "5.00")])
async def test_a_duplicated_amount_cannot_show_one_value_and_charge_another(
    running: Production, first: str, last: str
) -> None:
    body = json.dumps(quadro_payload()).replace('"amount": "150.00"', f'"amount": "{first}", "amount": "{last}"')
    created = await running.client.post(QUADRO.path, content=body, headers=_headers())
    assert created.status_code == 201
    assert as_object(created)["total"] == _charged(running, created) == last


@pytest.mark.parametrize(
    "amount",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        "1e400",
        "50.00",
        "5000",
        "true",
        "null",
        '["50.00"]',
        '{"amount": "50.00"}',
        *(
            json.dumps(text)
            for text in (
                "",
                "NaN",
                "Infinity",
                "1e3",
                "5e1",
                " 50.00 ",
                "50.00\n",
                "50.00\u0000",
                "50,00",
                "1.000.00",
                "R$ 50.00",
                "+50.00",
                "-50.00",
                "-0.00",
                "50",
                "50.0",
                "50.000",
                "00000050.00",
                "5_0.00",
                "0x50.00",
                # Dígitos árabes, devanágari, de largura dupla e matemáticos; o último é só o ponto de largura dupla.
                "\u0665\u0660.\u0660\u0660",
                "\u096b\u0966.\u0966\u0966",
                "\uff15\uff10.\uff10\uff10",
                "\U0001d7d3\U0001d7ce.\U0001d7ce\U0001d7ce",
                "50\uff0e00",
            )
        ),
    ],
)
async def test_absurd_quadro_amounts_are_refused(client: httpx.AsyncClient, world: World, amount: str) -> None:
    body = json.dumps(quadro_payload()).replace('"amount": "150.00"', f'"amount": {amount}')
    problem = assert_problem(await client.post(QUADRO.path, content=body, headers=_headers()), 422, "validation")
    assert error_fields(problem) == ["amount"] or "JSON" in str(problem["errors"])
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    "extra",
    [
        # Decididos pelo servidor.
        {"origin": "shop"},
        {"origin": "quadro"},
        {"id": "0198c0de-1234-7000-8000-123456789012"},
        {"status": "paid"},
        {"charge_state": "not_charged"},
        {"total": "5.00"},
        {"gifts_total": "5.00"},
        {"immortal_total": "0.00"},
        {"expected_total": "150.00"},
        {"method": "pix"},
        {"installments": 1},
        {"paid_at": "2027-05-01T12:00:00Z"},
        {"privacy_accepted_at": "2027-05-01T12:00:00Z"},
        {"anonymized_at": None},
        {"refund": None},
        # Só da lojinha: itens com preço de catálogo e recado no mural.
        {"lines": []},
        {"lines": [{"item_id": "sofa-soneca", "amount": "150.00"}]},
        {"items": ["sofa-soneca"]},
        {"immortal_tier": "none"},
        {"immortal_tier": "legendary"},
        {"message": None},
        {"message": "Felicidades!"},
        {"nickname": None},
        {"nickname": "Tia do Pavê"},
    ],
)
async def test_the_quadro_takes_no_field_of_the_server_or_of_the_shop(
    client: httpx.AsyncClient, world: World, extra: dict[str, object]
) -> None:
    """Nem com o valor que o servidor daria: aceito calado, um campo destes pareceria valer."""
    problem = assert_problem(await QUADRO.submit(client, key=str(uuid4()), **extra), 422, "validation")
    assert "não reconhecido" in str(problem["errors"])
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"frame_name": ["Ana"]},
        {"frame_name": {"$ne": None}},
        {"frame_name": 7},
        {"frame_name": True},
        {"privacy_version": None},
        {"privacy_version": [PRIVACY_VERSION]},
        {"payer": None},
        {"payer": ["Ana", VALID_CPF, "a@b.com"]},
        {"payer": {"full_name": "A", "cpf": VALID_CPF, "email": "a@b.com\r\nBcc: x@y.com", "phone": VALID_PHONE}},
        {"payer": {"full_name": "A\u202e", "cpf": VALID_CPF, "email": "a@b.com", "phone": VALID_PHONE}},
        {"payer": {"full_name": "A", "cpf": int(VALID_CPF), "email": "a@b.com", "phone": VALID_PHONE}},
        # O telefone é obrigatório, como no checkout.
        {"payer": {"full_name": "A", "cpf": VALID_CPF, "email": "a@b.com"}},
        {"payment": "pix"},
        {"payment": {"method": "PIX"}},
        {"payment": {"method": "pix", "installments": 3}},
        # O quadro só oferece Pix e um cartão.
        {"payment": {"method": "boleto"}},
        {"payment": pix_automatic_payment()},
        {"payment": two_cards_payment(amounts=("100.00", "50.00"))},
        {"payment": card_payment() | {"method": "pix"}},
        {"payment": card_payment() | {"installments": "3"}},
        {"payment": card_payment() | {"installments": 1.5}},
        {"payment": card_payment() | {"installments": True}},
        {"payment": card_payment() | {"installments": 0}},
        {"payment": card_payment() | {"installments": -3}},
        {"payment": card_payment() | {"installments": 10**30}},
    ],
)
async def test_type_confusion_at_the_quadro_is_refused(
    client: httpx.AsyncClient, world: World, changes: dict[str, object]
) -> None:
    problem = assert_problem(await QUADRO.submit(client, key=str(uuid4()), **changes), 422, "validation")
    assert {field.partition(".")[0] for field in error_fields(problem)} == set(changes)
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    "name",
    [
        "A" * 61,
        " ".join(["Ana"] * 16),
        "\U0001f600" * 61,
        # A forma padrão do Unicode escreve cada uma destas letras com dois caracteres.
        "\u0958" * 31,
        # Acima do teto do texto cru nem o que a limpeza apagaria passa.
        "A" * 2001,
        "\u200b" * 2001,
        "A" * 30_000,
    ],
)
async def test_names_that_do_not_fit_the_frame_are_refused(client: httpx.AsyncClient, world: World, name: str) -> None:
    refused = await QUADRO.submit(client, frame_name=name)
    assert error_fields(assert_problem(refused, 422, "validation")) == ["frame_name"]
    assert name[:10] not in refused.text
    assert world.gateway.charges == {}


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        # Marcação e código são só texto: quem mostra o nome é que faz o escape.
        *(
            (text, text)
            for text in (
                "<script>alert(1)</script>",
                '"><img src=x onerror=alert(1)>',
                "Robert'); DROP TABLE orders;--",
                "{{7*7}} ${7*7} <%= 7 %>",
                "&lt;b&gt; %3Cb%3E \\u003cb\\u003e",
                "../../etc/passwd",
                "Ana 👨\u200d👩\u200d👧 e família",
            )
        ),
        # Controles e quebras de linha.
        ("Tio\x00 Carlos\x1b[2J\x07", "Tio Carlos[2J"),
        ("Tio\r\nBcc: x@golpe.example", "Tio Bcc: x@golpe.example"),
        ("Tio\u2028Carlos\u2029Ana", "Tio Carlos Ana"),
        # Direção do texto.
        ("Tia\u202eanA\u202c", "TiaanA"),
        ("\u2066Tio\u2069 Carlos", "Tio Carlos"),
        # Largura zero e espaços disfarçados.
        ("Tio\u200b Car\u00adlos\ufeff", "Tio Carlos"),
        ("  Tio \u00a0 Carlos\u3000", "Tio Carlos"),
        ("Tio\u3164Carlos\u2800Ana", "Tio Carlos Ana"),
        # O limite de 60 vale para o que fica.
        ("\u200b".join("A" * 60), "A" * 60),
        ("e\u0301" * 60, "\xe9" * 60),
        # Sem nada que se veja, é como não ter preenchido.
        *(
            (text, None)
            for text in ("", " \t ", "\r\n", "\x00\x01", "\u200b\u200d\u2060", "\u202e", "\u3164\u2800", "\u0301")
        ),
    ],
)
async def test_hostile_names_come_back_as_plain_text(
    client: httpx.AsyncClient, world: World, sent: str, kept: str | None
) -> None:
    created = await QUADRO.submit(client, frame_name=sent)
    assert created.status_code == 201, created.text
    order_id = order_id_of(created)
    stored = await world.orders.get(order_id)
    assert stored is not None
    assert stored.frame_name == kept
    for answer in (created, await client.get(f"/api/orders/{order_id}")):
        assert as_object(answer)["frame_name"] == kept
        # Aberta direto no navegador, a resposta também não vira página.
        assert (answer.headers["content-type"], answer.headers["x-content-type-options"]) == (JSON, "nosniff")


@given(name=st.text(max_size=80) | st.text(alphabet=HOSTILE_CHARS, max_size=80))
async def test_any_name_is_refused_or_comes_back_printable(running: Production, name: str) -> None:
    answer = await QUADRO.submit(running.client, frame_name=name)
    if answer.status_code == 422:
        assert error_fields(as_object(answer)) == ["frame_name"]
        # Um nome curto nunca é recusado: no pior caso, a forma padrão do Unicode triplica o texto.
        assert len(name) > 20
        return
    assert answer.status_code == 201, answer.text
    kept = as_object(answer)["frame_name"]
    if kept is None:
        return
    assert isinstance(kept, str)
    assert 1 <= len(kept) <= 60
    assert kept == unicodedata.normalize("NFC", " ".join(kept.split()))
    categories = {unicodedata.category(char) for char in kept if char != ZWJ}
    assert not categories & {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"}
    assert not set(kept) & set(BLANKS)


async def test_an_emoji_cut_in_half_is_refused(client: httpx.AsyncClient, world: World) -> None:
    """Metade de um par substituto não é texto: guardada, quebraria toda leitura do pedido."""
    body = json.dumps(quadro_payload(frame_name="Ana 😀")).replace("\\ude00", "")
    assert '"Ana \\ud83d"' in body
    problem = assert_problem(await client.post(QUADRO.path, content=body, headers=_headers()), 422, "validation")
    assert "JSON" in str(problem["errors"])
    assert world.gateway.charges == {}
