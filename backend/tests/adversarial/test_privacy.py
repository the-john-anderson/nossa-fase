"""Canários: dados inconfundíveis entram por toda parte e não podem aparecer onde não devem."""

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, LiteralString
from urllib.parse import unquote_plus
from uuid import uuid4

import httpx
import pytest
from psycopg.sql import SQL, Identifier

from app.infra.db.errors import storage_error
from app.infra.logging import configure_logging
from tests.adversarial.production import (
    ASAAS_KEY,
    IDEMPOTENCY_SECRET,
    QR_CODE,
    RESEND_KEY,
    WEBHOOK_TOKEN,
    Production,
    running_production,
)
from tests.adversarial.support import (
    QUADRO,
    SHOP,
    Door,
    as_object,
    assert_problem,
    both_doors,
    error_fields,
    order_id_of,
    order_token_of,
)
from tests.factories import Json, card_payment, quadro_payload
from tests.fake_http import body_of, errors, reply
from tests.log_state import restored_logging
from tests.postgres import dump, query

if TYPE_CHECKING:
    from collections.abc import Generator

    import psycopg
    from pydantic import SecretStr

    from app.domain.errors import StorageError

pytestmark = pytest.mark.anyio

CPF: Final = "86413579200"
CARD: Final = "4539578763621486"
CVV: Final = "7391"
EMAIL: Final = "canario.fiscal@pagador-secreto.example"
NAME: Final = "Zenobia Quintaneiro"
HOLDER: Final = "ZENOBIA Q CANARIA"
PHONE: Final = "11976543219"
POSTAL_CODE: Final = "78945123"
ADDRESS_NUMBER: Final = "9876B"
NICKNAME: Final = "ApelidoCanarioUnico"
MESSAGE: Final = "RecadoCanarioSuperUnico"
COMMENT: Final = "ComentarioCanarioUnico"
CLIENT_IP: Final = "198.51.100.77"
ELO_4_CARD: Final = "4011780000000006"

NUMBERS: Final = (CPF, "864.135.792-00", CARD, "4539 5787 6362 1486")
BILLING_AND_IP: Final = (POSTAL_CODE, ADDRESS_NUMBER, CLIENT_IP)
PERSONAL: Final = (EMAIL, "Zenobia", "ZENOBIA", "Quintaneiro", PHONE, *BILLING_AND_IP)
# A senha do banco dos testes é igual ao usuário dele, então se procuram os dois formatos do endereço que a carrega.
DATABASE_ADDRESS: Final = ("postgresql://", "password=")
# Sozinho, e não como pedaço de um id ou de um horário: três ou quatro dígitos aparecem em qualquer hexadecimal.
LONE_CVV: Final = re.compile(rf"(?<![0-9A-Za-z.-]){CVV}(?![0-9A-Za-z-])")

# O nome que os pedidos do quadro desta suíte levam quando o teste não manda outro.
FRAME_NAME: Final = str(quadro_payload()["frame_name"])

PAYER: Final = {"full_name": NAME, "cpf": CPF, "email": EMAIL, "phone": PHONE}
PAYMENT: Final = {
    "method": "credit_card",
    "installments": 1,
    "card": {"holder_name": HOLDER, "number": CARD, "expiry_month": "05", "expiry_year": "2090", "cvv": CVV},
    "billing": {"postal_code": POSTAL_CODE, "address_number": ADDRESS_NUMBER},
}


@contextmanager
def _verbose_logs() -> Generator[None]:
    """Até no nível mais falador os dados ficam de fora. Não é fixture: o stdout do `capsys` muda antes do teste."""
    with restored_logging():
        configure_logging("DEBUG")
        yield


def _assert_clean(text: str, *needles: str) -> None:
    for needle in needles:
        position = text.find(needle)
        assert position < 0, f"vazou perto de: {text[max(0, position - 80) : position]!r}"
    leaked = LONE_CVV.search(text)
    assert leaked is None, f"CVV perto de: {text[max(0, leaked.start() - 80) : leaked.start()]!r}"


def _misplaced(door: Door) -> list[Json]:
    """Os dados nos campos que só um dos dois caminhos tem."""
    if door is SHOP:
        return [
            {"lines": [{"item_id": CARD, "amount": "320.00"}]},
            {"lines": [{"item_id": "sofa-soneca", "amount": CARD}]},
            {"immortal_tier": CPF},
            {"message": f"{NAME} http://golpe.example/{CPF}"},
            {"nickname": f"{EMAIL} http://golpe.example/{CARD}"},
            {"immortal_tier": "none", "message": f"{NAME}, CPF {CPF}", "nickname": NAME},
        ]
    return [
        {"amount": CARD},
        {"amount": int(CPF)},
        {"amount": {CARD: CVV}},
        {"frame_name": {CPF: EMAIL}},
        {"frame_name": [NAME, CARD]},
        {"frame_name": f"{NAME}, {EMAIL}, CPF {CPF}, cartão {CARD}"},
        {"nickname": NAME, "message": f"CPF {CPF}"},
    ]


async def _broken_orders(shop: Production, door: Door) -> list[httpx.Response]:
    """Pedidos em que os dados chegam no campo errado, com o tipo errado ou em um JSON quebrado."""
    card = PAYMENT["card"]
    assert isinstance(card, dict)
    order = door.payload(payer=PAYER, payment=PAYMENT)
    bodies: list[object] = [
        order | {CARD: CPF},
        order | {"payer": PAYER | {"cpf": int(CPF)}},
        order | {"payer": PAYER | {CPF: EMAIL}},
        order | {"payer": PAYER | {"email": f"{EMAIL} {CPF}"}},
        order | {"payment": PAYMENT | {"card": card | {"number": f"{CARD}1"}}},
        order | {"payment": PAYMENT | {"card": card | {"cvv": f"{CVV}{CVV}"}}},
        order | {"payment": PAYMENT | {"card": card | {"expiry_month": CVV}}},
        order | {"payment": PAYMENT | {"method": CARD}},
        *(order | wrong for wrong in _misplaced(door)),
        order | {"privacy_version": CPF},
        order | {"privacy_version": [CARD, EMAIL]},
        [CPF, CARD],
        CARD,
    ]
    contents = [*(json.dumps(body) for body in bodies), json.dumps(order)[:-3], json.dumps(order).replace(":", "=")]
    headers = {"Content-Type": "application/json"}
    return [
        await shop.client.post(door.path, content=content, headers=headers | {"Idempotency-Key": str(uuid4())})
        for content in contents
    ]


async def _gateway_trouble(shop: Production, door: Door) -> list[httpx.Response]:
    """O gateway repete os dados do pagador nas respostas de erro, e às vezes o próprio cliente HTTP falha."""
    echo = f"Cartão {CARD} de {NAME}, CPF {CPF}, {EMAIL}"
    answers: list[httpx.Response | Exception] = [
        reply(400, {"errors": [{"code": "invalid_creditCard", "description": echo}]}),
        errors(f"cpf_{CPF}", "invalid_value"),
        httpx.Response(500, text=f"<html>{echo}</html>"),
        httpx.Response(200, text=echo),
        reply(200, {"id": {"echo": echo}}),
        httpx.ReadTimeout(echo),
        httpx.ConnectError(echo),
        # O log guarda a mensagem de um erro inesperado. O filtro reconhece estes três pelo formato; um nome solto em
        # texto livre, não. Por isso o app nunca escreve dados do pagador em exceções.
        RuntimeError(f"cartão {CARD}, CPF {CPF}, {EMAIL}"),
    ]
    responses: list[httpx.Response] = []
    for answer in answers:
        shop.network.answers["payments"] = answer
        responses.append(await door.submit(shop.client, payer=PAYER, payment=PAYMENT))
    return responses


async def _careless_urls(shop: Production) -> list[httpx.Response]:
    return [
        await shop.client.get(path)
        for path in (
            f"/api/orders/{CPF}",
            f"/api/{CARD}/{EMAIL}",
            f"/api/mural?cpf={CPF}&before={CARD}&limit={CVV}",
            f"/api/mural?limit={CPF}",
        )
    ]


async def _refused_rows(shop: Production, url: SecretStr) -> list[httpx.Response]:
    """Gravações de verdade que o banco recusa: um pedido, o estorno e a devolução de outro, e um pedido repetido."""

    async def order() -> httpx.Response:
        return await shop.order(payer=PAYER, payment=PAYMENT, nickname=NICKNAME, message=MESSAGE)

    order_id = order_id_of(await order())
    assert (await shop.webhook("PAYMENT_CONFIRMED", order_id)).status_code == 200
    await _alter(url, "ALTER TABLE orders ADD CONSTRAINT orders_canary CHECK (payer_name IS NULL) NOT VALID")
    await _alter(url, "ALTER TABLE refund_requests ADD CONSTRAINT refunds_canary CHECK (comment IS NULL) NOT VALID")
    ask = {"order_id": str(order_id), "email": EMAIL, "reason": "other", "comment": COMMENT}
    refused = [
        await order(),
        await shop.webhook("PAYMENT_REFUNDED", order_id),
        await shop.client.post("/api/refund-requests", json=ask),
    ]
    await _alter(url, "ALTER TABLE orders DROP CONSTRAINT orders_canary")
    await _alter(url, "CREATE UNIQUE INDEX orders_canary_key ON orders (payer_name, payer_email, nickname, message)")
    return [*refused, await order()]


async def _alter(url: SecretStr, statement: LiteralString) -> None:
    """Em outra thread: o comando espera as transações abertas, que só terminam se o laço de eventos andar."""
    _ = await asyncio.to_thread(query, url, statement)


@both_doors
async def test_canaries_never_leave_their_cage(
    database_url: SecretStr, capsys: pytest.CaptureFixture[str], door: Door
) -> None:
    with _verbose_logs():
        await _release_canaries(database_url, capsys, door)


async def _release_canaries(database_url: SecretStr, capsys: pytest.CaptureFixture[str], door: Door) -> None:
    async with running_production(database_url) as shop:
        shop.client.headers["CF-Connecting-IP"] = CLIENT_IP
        created = await door.submit(shop.client, payer=PAYER, payment=PAYMENT)
        assert created.status_code == 201
        order_id, token = order_id_of(created), order_token_of(created)
        assert (await shop.webhook("PAYMENT_CONFIRMED", order_id, value=door.total)).status_code == 200
        emails = [await shop.next_email(), await shop.next_email()]
        public = [
            created,
            await shop.client.get(f"/api/orders/{order_id}", headers={"Cookie": f"order_token={token}"}),
            await shop.client.get(f"/api/orders/{order_id}/events", headers={"Cookie": f"order_token={token}"}),
            await shop.client.get("/api/mural"),
            await shop.client.get("/api/catalog"),
            *await _broken_orders(shop, door),
            *await _gateway_trouble(shop, door),
            *await _careless_urls(shop),
        ]
        unread = await shop.client.post(
            "/api/webhooks/asaas",
            json={"payment": {"creditCard": {"number": CARD}, "cpfCnpj": CPF, "value": NAME}},
            headers={"asaas-access-token": WEBHOOK_TOKEN},
        )
        public.append(unread)
        otp_code, session_token = await shop.login_admin()
        admin = [await shop.client.get(f"/api/admin/{page}") for page in ("orders", "summary", "mural")]
        admin_buyers = await shop.client.get("/api/admin/buyers")
        assert ('"nickname":"Tia do Pavê"' in public[3].text) is (door is SHOP)

    logs = capsys.readouterr().out
    assert "asaas_request_failed" in logs
    assert "unhandled_error" in logs
    assert "webhook_unreadable" in logs
    secrets = (ASAAS_KEY, RESEND_KEY, WEBHOOK_TOKEN, IDEMPOTENCY_SECRET, *DATABASE_ADDRESS, token, session_token)
    _assert_clean(logs, *NUMBERS, *PERSONAL, FRAME_NAME, *secrets, otp_code)

    for response in public:
        visible = response.text.replace(str(response.request.url.path), "")
        _assert_clean(visible, *NUMBERS, *PERSONAL, *secrets[:-2])
    for response in admin:
        assert response.status_code == 200
        _assert_clean(response.text, *NUMBERS, *BILLING_AND_IP, PHONE, HOLDER, *secrets)
    assert admin_buyers.status_code == 200
    assert PHONE in admin_buyers.text
    _assert_clean(admin_buyers.text, *NUMBERS, *BILLING_AND_IP, HOLDER, *secrets)
    for request in emails:
        _assert_clean(request.content.decode(), *NUMBERS, *BILLING_AND_IP, PHONE, HOLDER, *secrets)

    tables = dump(database_url)
    assert EMAIL in tables["orders"]
    assert PHONE in tables["buyers"]
    assert [table for table, content in tables.items() if PHONE in content] == ["buyers"]
    _assert_never_stored(database_url, *NUMBERS, *BILLING_AND_IP, HOLDER, *secrets, otp_code, "ccv", "cvv")
    _assert_no_cell_has_the_cvv(database_url)


def _assert_never_stored(url: SecretStr, *needles: str) -> None:
    for table, content in dump(url).items():
        for needle in needles:
            assert needle not in content, f"{needle!r} em {table}"


def _assert_no_cell_has_the_cvv(url: SecretStr) -> None:
    """Quatro dígitos podem surgir por acaso em um id ou em um horário, então o CVV é procurado célula a célula."""
    filled = {table for table, content in dump(url).items() if content != "[]"}
    assert filled >= {"orders", "webhook_events", "email_outbox"}
    cells = SQL("SELECT cell.key, cell.value FROM {} AS t, jsonb_each_text(to_jsonb(t)) AS cell")
    for table in filled:
        for cell in query(url, cells.format(Identifier(table))):
            assert not LONE_CVV.search(str(cell["value"])), f"{table}.{cell['key']}"


@both_doors
async def test_only_the_gateway_receives_the_tax_and_card_data(database_url: SecretStr, door: Door) -> None:
    async with running_production(database_url) as shop:
        created = await door.submit(shop.client, payer=PAYER, payment=PAYMENT)
        _ = await shop.webhook("PAYMENT_CONFIRMED", order_id_of(created), value=door.total)
        _ = await shop.next_email(), await shop.next_email()
        requests = [(request.url, request.content.decode()) for request in shop.network.requests]
        assert {url.path for url, body in requests if CPF in body or CARD in body} == {"/v3/customers", "/v3/payments"}
        assert all(CPF not in str(url) for url, _ in requests)


@both_doors
async def test_errors_name_the_field_without_repeating_what_was_sent(database_url: SecretStr, door: Door) -> None:
    async with running_production(database_url) as shop:
        wrong = PAYER | {"cpf": CPF[:-1] + "9", "email": CPF}
        refused = await door.submit(shop.client, payer=wrong, payment=PAYMENT)
        problem = assert_problem(refused, 422, "validation")
        assert "payer.cpf" in str(problem["errors"])
        assert "payer.email" in str(problem["errors"])
        assert CPF[:-1] not in str(problem)


@pytest.mark.parametrize("payment", [{"method": "pix"}, PAYMENT], ids=["Pix", "cartão"])
async def test_the_frame_name_stays_between_the_guest_and_the_couple(database_url: SecretStr, payment: Json) -> None:
    """O nome é para a parede da casa: não é público, e quem cobra não precisa dele."""
    async with running_production(database_url) as shop:
        created = await QUADRO.submit(shop.client, payment=payment)
        assert as_object(created)["frame_name"] == FRAME_NAME
        order_id = order_id_of(created)
        assert (await shop.webhook("PAYMENT_CONFIRMED", order_id, value=QUADRO.total)).status_code == 200
        _ = await shop.next_email(), await shop.next_email()
        guest = {"Cookie": f"order_token={order_token_of(created)}"}
        _ = await shop.login_admin()
        pages: dict[str, dict[str, str]] = {
            f"/api/orders/{order_id}": guest,
            f"/api/orders/{order_id}/events": guest,
            "/api/mural": {},
            "/api/catalog": {},
            "/api/admin/orders": {},
            "/api/admin/mural": {},
            "/api/admin/summary": {},
        }
        answers = {path: await shop.client.get(path, headers=headers) for path, headers in pages.items()}
        assert {answer.status_code for answer in answers.values()} == {200}
        shown = [path for path, answer in answers.items() if FRAME_NAME in answer.text]
        assert shown == [f"/api/orders/{order_id}", "/api/admin/orders"]
        outside = [
            (request.url.host, unquote_plus(str(request.url)) + request.content.decode())
            for request in shop.network.requests
        ]
    # O recibo e o aviso ao casal. O Asaas recebe o cliente e a cobrança, e nenhum dos dois traz o nome.
    assert [host for host, sent in outside if FRAME_NAME in sent] == ["api.resend.com"] * 2


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ({}, None),
        ({"frame_name": None}, None),
        ({"frame_name": ""}, None),
        ({"frame_name": "   "}, None),
        ({"frame_name": "\u200b\u2060\ufeff"}, None),
        ({"frame_name": FRAME_NAME}, FRAME_NAME),
    ],
    ids=["ausente", "nulo", "vazio", "espaços", "invisível", "escrito"],
)
async def test_the_civil_name_never_stands_in_for_the_frame_name(
    database_url: SecretStr, sent: Json, shown: str | None
) -> None:
    body = {field: value for field, value in quadro_payload(payer=PAYER).items() if field != "frame_name"} | sent
    async with running_production(database_url) as shop:
        created = await shop.client.post(QUADRO.path, json=body, headers={"Idempotency-Key": str(uuid4())})
        assert as_object(created)["frame_name"] == shown
        order_id = order_id_of(created)
        assert (await shop.webhook("PAYMENT_CONFIRMED", order_id, value=QUADRO.total)).status_code == 200
        emails = [body_of(await shop.next_email()) for _ in range(2)]
        guest = {"Cookie": f"order_token={order_token_of(created)}"}
        public = [
            created,
            await shop.client.get(f"/api/orders/{order_id}", headers=guest),
            await shop.client.get(f"/api/orders/{order_id}/events", headers=guest),
            await shop.client.get("/api/mural"),
            await shop.client.get("/api/catalog"),
        ]
    for response in public:
        assert response.is_success
        _assert_clean(response.text, *PERSONAL)
    [receipt] = [email for email in emails if email["to"] == [EMAIL]]
    [alert] = [email for email in emails if email["to"] != [EMAIL]]
    _assert_clean(str(receipt), "Zenobia", "Quintaneiro")
    # O casal precisa saber de quem é o presente, ainda mais quando o nome ficou em branco.
    assert NAME in str(alert["text"])


@pytest.mark.parametrize(
    "refused",
    [FRAME_NAME * 4, FRAME_NAME * 200, [FRAME_NAME], {FRAME_NAME: FRAME_NAME}],
    ids=["longo", "acima do teto", "lista", "objeto"],
)
async def test_a_refused_frame_name_is_not_repeated(
    database_url: SecretStr, capsys: pytest.CaptureFixture[str], refused: object
) -> None:
    with _verbose_logs():
        async with running_production(database_url) as shop:
            response = await QUADRO.submit(shop.client, payer=PAYER, frame_name=refused)
            assert error_fields(assert_problem(response, 422, "validation")) == ["frame_name"]
            assert shop.charges() == 0
    logs = capsys.readouterr().out
    assert QUADRO.path in logs
    for text in (response.text, logs):
        _assert_clean(text, FRAME_NAME, *PERSONAL)


def test_a_careless_log_line_hides_the_frame_name(capsys: pytest.CaptureFixture[str]) -> None:
    """Hoje nenhuma linha leva o nome. Se um dia alguém o anexar, ele sai filtrado."""
    with _verbose_logs():
        nested = {"frameName": FRAME_NAME, "Frame-Name": [FRAME_NAME]}
        logging.getLogger("app").info("quadro_order", extra={"frame_name": FRAME_NAME, "order": nested})
    logs = capsys.readouterr().out
    assert "quadro_order" in logs
    assert FRAME_NAME not in logs


async def test_blank_nickname_never_leaks_civil_name_to_mural(database_url: SecretStr) -> None:
    async with running_production(database_url) as shop:
        for nickname in (None, "", "   "):
            created = await shop.order(payer=PAYER, nickname=nickname, message="Felicidades sem nome!")
            assert created.status_code == 201
            assert (await shop.webhook("PAYMENT_CONFIRMED", order_id_of(created))).status_code == 200
            _ = await shop.next_email(), await shop.next_email()
        _ = await shop.login_admin()
        public_mural = await shop.client.get("/api/mural")
        admin_mural = await shop.client.get("/api/admin/mural")
        for response in (public_mural, admin_mural):
            assert response.status_code == 200
            assert response.text.count('"nickname":"Anônimo"') == 3
            _assert_clean(response.text, *NUMBERS, *PERSONAL)


@pytest.mark.parametrize(
    ("door", "written"),
    [(SHOP, {"nickname": NICKNAME, "message": MESSAGE}), (QUADRO, {"frame_name": "NomeCanarioDaParede"})],
    ids=["lojinha", "quadro"],
)
async def test_anonymization_erases_the_personal_data_from_every_table(
    database_url: SecretStr, capsys: pytest.CaptureFixture[str], door: Door, written: dict[str, str]
) -> None:
    """Os dados pessoais precisam sumir de todas as colunas de todas as tabelas, não só das que o site lê."""
    qr_image = "QRIMAGE_CANARIO_SECRETO_XYZ"
    qr_payload = "PIXCOPYPASTE_CANARIO_SECRETO_XYZ"
    stored = (NAME, EMAIL, *written.values(), qr_image, qr_payload)
    needles = (*stored, "Zenobia", "Quintaneiro", PHONE, CPF, CARD)

    with _verbose_logs():
        async with running_production(database_url) as shop:
            shop.network.answers["qr_code"] = reply(200, QR_CODE | {"encodedImage": qr_image, "payload": qr_payload})
            created = await door.submit(shop.client, payer=PAYER, **written)
            assert created.status_code == 201
            order_id = order_id_of(created)
            cookies = created.headers.get_list("set-cookie")
            assert len(cookies) == 1
            attributes = [part.strip().lower() for part in cookies[0].split(";")]
            assert {"httponly", "samesite=strict", "secure", f"path=/api/orders/{order_id}"} <= set(attributes)
            # Antes do pagamento, que já apaga o código Pix.
            tables = dump(database_url)
            for stored_pii in stored:
                assert stored_pii in tables["orders"], f"esperava {stored_pii!r} no banco antes de anonimizar"
            assert PHONE in tables["buyers"]
            assert (await shop.webhook("PAYMENT_CONFIRMED", order_id, value=door.total)).status_code == 200
            _ = await shop.next_email(), await shop.next_email()

            _ = await shop.login_admin()
            erased = await shop.client.delete(f"/api/admin/orders/{order_id}/personal-data")
            assert erased.status_code == 200, erased.text
            _assert_never_stored(database_url, *needles)
        # As rotinas de fundo também terminaram, e nenhuma trouxe nada de volta.
        _assert_never_stored(database_url, *needles)

    logs = capsys.readouterr().out
    assert "order_anonymized" in logs
    _assert_clean(logs, *needles)


async def test_a_row_refused_by_the_database_never_leaks(
    database_url: SecretStr, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """O erro do PostgreSQL repete a linha recusada. Dele só podem sair o tipo, o código, a tabela e a restrição."""
    originals: list[str] = []

    def remember(exc: psycopg.Error, *, doing: str = "") -> StorageError:
        originals.append(str(exc))
        return storage_error(exc, doing=doing)

    monkeypatch.setattr("app.infra.db.database.storage_error", remember)
    with _verbose_logs():
        async with running_production(database_url) as shop:
            answers = await _refused_rows(shop, database_url)

    # Se os dados não estivessem no erro original, o resto do teste não provaria nada.
    row = [NAME, EMAIL, NICKNAME, MESSAGE]
    carried = [[text for text in (*row, COMMENT) if text in original] for original in originals]
    assert carried == [row, row, [COMMENT], row]

    logs = capsys.readouterr().out
    assert re.findall(r"StorageError: ([\w ]+)", logs) == [
        "CheckViolation 23514 orders orders_canary",
        "CheckViolation 23514 orders orders_canary",
        "CheckViolation 23514 refund_requests refunds_canary",
        "UniqueViolation 23505 orders orders_canary_key",
    ]
    _assert_clean(logs, *NUMBERS, *PERSONAL, NICKNAME, MESSAGE, COMMENT)
    for answer in answers:
        _ = assert_problem(answer, 500, "internal")
        _assert_clean(answer.text, *NUMBERS, *PERSONAL, NICKNAME, MESSAGE, COMMENT)


@both_doors
async def test_brand_installment_refusal_never_leaks_card_or_brand_policy(
    database_url: SecretStr, capsys: pytest.CaptureFixture[str], door: Door
) -> None:
    with _verbose_logs():
        async with running_production(database_url) as shop:
            payment = card_payment(ELO_4_CARD, installments=13)
            response = await door.submit(shop.client, payer=PAYER, payment=payment)
            problem = assert_problem(response, 422, "installments-invalid")
            assert ELO_4_CARD not in response.text
            assert ELO_4_CARD[:6] not in response.text
            assert "Visa" not in str(problem["detail"])
            assert "Mastercard" not in str(problem["detail"])
            assert shop.charges() == 0
    logs = capsys.readouterr().out
    _assert_clean(logs, ELO_4_CARD, *NUMBERS, *PERSONAL)
