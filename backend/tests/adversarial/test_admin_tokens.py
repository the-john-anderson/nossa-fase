"""Ataques ao login por código de 6 dígitos e às sessões em cookie, com a configuração de produção."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import pytest
import time_machine

from app.api.routers.admin import ADMIN_LOGIN_COOKIE, ADMIN_SESSION_COOKIE
from app.application.admin_login import CODE_TTL, MAX_ATTEMPTS, SESSION_TTL
from tests.adversarial.production import COUPLE_EMAIL, PLANNER_EMAIL, Production, running_production
from tests.adversarial.support import as_object, assert_problem
from tests.fake_http import body_of
from tests.postgres import dump

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import httpx
    from pydantic import SecretStr

pytestmark = pytest.mark.anyio

_OTP_CODE: Final = re.compile(r"\b(\d{6})\b")
_VOLATILE: Final = ("request_id", "trace_id", "instance")
ROUTES: Final = (
    ("GET", "/api/admin/auth/me"),
    ("GET", "/api/admin/summary"),
    ("GET", "/api/admin/orders"),
    ("GET", "/api/admin/mural"),
    ("GET", "/api/admin/buyers"),
    ("PATCH", f"/api/admin/mural/{uuid4()}"),
    ("PATCH", f"/api/admin/buyers/{uuid4()}"),
    ("DELETE", f"/api/admin/buyers/{uuid4()}"),
    ("DELETE", f"/api/admin/orders/{uuid4()}/personal-data"),
    ("DELETE", f"/api/admin/orders/{uuid4()}/pix-automatic"),
)


@pytest.fixture
async def shop(database_url: SecretStr) -> AsyncGenerator[Production]:
    async with running_production(database_url) as running:
        yield running


def _shape(problem: dict[str, object]) -> str:
    return str({field: value for field, value in problem.items() if field not in _VOLATILE})


async def _call(shop: Production, method: str, path: str, cookie: str | None = None) -> httpx.Response:
    content = b'{"hidden":true}' if method == "PATCH" else None
    headers = {"Content-Type": "application/json"}
    if cookie is not None:
        headers["Cookie"] = cookie
    return await shop.client.request(method, path, content=content, headers=headers)


async def _request_code(shop: Production, email: str) -> tuple[str, str]:
    asked = await shop.client.post("/api/admin/auth/request-code", json={"email": email})
    assert asked.status_code == 202, asked.text
    challenge = shop.client.cookies.get(ADMIN_LOGIN_COOKIE)
    assert challenge is not None
    sent = await shop.next_email()
    match = _OTP_CODE.search(str(body_of(sent)["text"]))
    assert match is not None
    return challenge, match.group(1)


async def test_every_forged_session_fails_the_same_way_on_every_route(shop: Production) -> None:
    attacks = (
        None,
        f"{ADMIN_SESSION_COOKIE}=",
        f"{ADMIN_SESSION_COOKIE}=lixo",
        f"{ADMIN_SESSION_COOKIE}={'a' * 64}",
        f"outro=1; {ADMIN_SESSION_COOKIE}=falso",
    )
    shapes: set[str] = set()
    for method, path in ROUTES:
        for cookie in attacks:
            problem = assert_problem(await _call(shop, method, path, cookie), 401, "unauthorized")
            shapes.add(_shape(problem))
    assert len(shapes) == 1


async def test_unknown_email_gets_the_same_202_and_never_sends_mail(shop: Production) -> None:
    stranger = await shop.client.post("/api/admin/auth/request-code", json={"email": "penetra@example.com"})
    known = await shop.client.post("/api/admin/auth/request-code", json={"email": COUPLE_EMAIL})
    assert (stranger.status_code, known.status_code) == (202, 202)
    assert stranger.json() == known.json() == {"received": True}
    # Só o e-mail da lista sai pelo Resend.
    sent = await shop.next_email()
    assert body_of(sent)["to"] == [COUPLE_EMAIL]
    await asyncio.sleep(0.05)
    assert shop.network.emails.empty()


async def test_code_works_only_in_the_same_browser_and_only_once(shop: Production, database_url: SecretStr) -> None:
    challenge, code = await _request_code(shop, COUPLE_EMAIL)
    # Sem o cookie do pedido, ou com outro cookie, mesmo o código certo falha.
    shop.client.cookies.clear()
    for bad_cookie in (None, f"{ADMIN_LOGIN_COOKIE}=nao-e-uuid", f"{ADMIN_LOGIN_COOKIE}={uuid4()}"):
        headers = {} if bad_cookie is None else {"Cookie": bad_cookie}
        failed = await shop.client.post(
            "/api/admin/auth/verify-code", json={"email": COUPLE_EMAIL, "code": code}, headers=headers
        )
        _ = assert_problem(failed, 401, "unauthorized")

    # E-mail errado com o cookie e o código certos também falha.
    wrong_email = await shop.client.post(
        "/api/admin/auth/verify-code",
        json={"email": PLANNER_EMAIL, "code": code},
        headers={"Cookie": f"{ADMIN_LOGIN_COOKIE}={challenge}"},
    )
    _ = assert_problem(wrong_email, 401, "unauthorized")

    # Código e cookie certos abrem a sessão (com flags de produção) e o código nunca vale de novo.
    ok = await shop.client.post(
        "/api/admin/auth/verify-code",
        json={"email": COUPLE_EMAIL.upper(), "code": code},
        headers={"Cookie": f"{ADMIN_LOGIN_COOKIE}={challenge}"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"email": COUPLE_EMAIL, "role": "couple"}
    set_cookies = [header.lower() for header in ok.headers.get_list("set-cookie")]
    session_header = next(header for header in set_cookies if header.startswith(f"{ADMIN_SESSION_COOKIE}="))
    assert {"httponly", "secure", "samesite=lax", "path=/"} <= {part.strip() for part in session_header.split(";")}
    # O hash no banco nunca aceita ser usado como cookie.
    token = shop.client.cookies.get(ADMIN_SESSION_COOKIE)
    assert token is not None
    assert token not in str(dump(database_url))
    assert code not in dump(database_url)["admin_otp_codes"]

    reused = await shop.client.post(
        "/api/admin/auth/verify-code",
        json={"email": COUPLE_EMAIL, "code": code},
        headers={"Cookie": f"{ADMIN_LOGIN_COOKIE}={challenge}"},
    )
    _ = assert_problem(reused, 401, "unauthorized")


async def test_five_wrong_guesses_burn_the_code_even_under_concurrency(shop: Production) -> None:
    challenge, code = await _request_code(shop, COUPLE_EMAIL)
    wrong = "000000" if code != "000000" else "999999"
    headers = {"Cookie": f"{ADMIN_LOGIN_COOKIE}={challenge}"}
    answers = await asyncio.gather(
        *(
            shop.client.post(
                "/api/admin/auth/verify-code", json={"email": COUPLE_EMAIL, "code": wrong}, headers=headers
            )
            for _ in range(MAX_ATTEMPTS)
        )
    )
    assert [answer.status_code for answer in answers] == [401] * MAX_ATTEMPTS
    # Depois de 5 tentativas, nem o código certo entra mais.
    burned = await shop.client.post(
        "/api/admin/auth/verify-code", json={"email": COUPLE_EMAIL, "code": code}, headers=headers
    )
    _ = assert_problem(burned, 401, "unauthorized")


async def test_expired_code_and_expired_or_revoked_session_are_refused(shop: Production) -> None:
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False):
        challenge, code = await _request_code(shop, COUPLE_EMAIL)
    with time_machine.travel(start + CODE_TTL + timedelta(seconds=1), tick=False):
        late = await shop.client.post(
            "/api/admin/auth/verify-code",
            json={"email": COUPLE_EMAIL, "code": code},
            headers={"Cookie": f"{ADMIN_LOGIN_COOKIE}={challenge}"},
        )
        _ = assert_problem(late, 401, "unauthorized")

    with time_machine.travel(start, tick=False):
        _, token = await shop.login_admin(COUPLE_EMAIL)
        assert (await shop.client.get("/api/admin/summary")).status_code == 200
    with time_machine.travel(start + SESSION_TTL + timedelta(seconds=1), tick=False):
        _ = assert_problem(await shop.client.get("/api/admin/summary"), 401, "unauthorized")

    # Sessão revogada no logout deixa de valer na hora, mesmo reenviando o cookie antigo.
    with time_machine.travel(start, tick=False):
        _, token = await shop.login_admin(COUPLE_EMAIL)
        assert (await shop.client.post("/api/admin/auth/logout")).status_code == 204
        _ = assert_problem(
            await shop.client.get("/api/admin/summary", headers={"Cookie": f"{ADMIN_SESSION_COOKIE}={token}"}),
            401,
            "unauthorized",
        )


async def test_planner_login_sees_me_but_is_forbidden_from_financial_routes(shop: Production) -> None:
    _ = await shop.login_admin(PLANNER_EMAIL)
    me = await shop.client.get("/api/admin/auth/me")
    assert me.status_code == 200
    assert as_object(me) == {"email": PLANNER_EMAIL, "role": "planner"}
    for method, path in ROUTES[1:]:
        content = b'{"hidden":true}' if method == "PATCH" else None
        headers = {"Content-Type": "application/json"} if content else {}
        _ = assert_problem(await shop.client.request(method, path, content=content, headers=headers), 403, "forbidden")


async def test_removed_email_loses_existing_session_after_restart(database_url: SecretStr) -> None:
    async with running_production(database_url) as first:
        _, token = await first.login_admin(PLANNER_EMAIL)
        assert (await first.client.get("/api/admin/auth/me")).status_code == 200

    async with running_production(database_url, planner_emails="") as restarted:
        refused = await restarted.client.get(
            "/api/admin/auth/me", headers={"Cookie": f"{ADMIN_SESSION_COOKIE}={token}"}
        )
        _ = assert_problem(refused, 401, "unauthorized")


async def test_login_routes_have_a_strict_rate_limit(database_url: SecretStr) -> None:
    async with running_production(database_url, rate_limit_login=2) as limited:
        codes = [
            (await limited.client.post("/api/admin/auth/request-code", json={"email": COUPLE_EMAIL})).status_code
            for _ in range(3)
        ]
        assert codes == [202, 202, 429]
        # O limite de login não trava quem está comprando nem quem abre o convite.
        opened = await limited.client.post("/api/invite/enter", json={"invite_code": "ZZZZZZZZ"})
        assert opened.status_code == 404
        assert (await limited.client.get("/api/catalog")).status_code == 200


async def test_opening_invites_never_locks_the_panel_login(database_url: SecretStr) -> None:
    async with running_production(database_url, rate_limit_invite=2, rate_limit_login=1) as limited:
        opened = [
            (await limited.client.post("/api/invite/enter", json={"invite_code": "ZZZZZZZZ"})).status_code
            for _ in range(3)
        ]
        assert opened == [404, 404, 429]
        asked = await limited.client.post("/api/admin/auth/request-code", json={"email": COUPLE_EMAIL})
        assert asked.status_code == 202
