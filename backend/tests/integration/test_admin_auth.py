"""Autenticação OTP do painel, envio em fila, controle de rajadas, limpeza de vencidos e modo dev."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import uuid4

import pytest
import time_machine
from pydantic import SecretStr

from app.application.admin_login import DEV_ADMIN_IDENTITY, AdminLoginService
from app.domain.errors import EmailDeliveryError, StorageError, UnauthorizedError
from app.domain.models import AdminRole, EmailMessage
from app.infra.db.admin_login import PostgresAdminLoginRepository
from app.infra.email.composer import ThemedEmailComposer
from tests.conftest import ADMIN_COOKIE, ADMIN_EMAIL, PLANNER_EMAIL, World

if TYPE_CHECKING:
    import httpx

    from app.infra.db.database import Database

pytestmark = pytest.mark.anyio

_OTP_CODE: Final = re.compile(r"\b(\d{6})\b")


def _extract_code(message: EmailMessage) -> str:
    match = _OTP_CODE.search(message.text)
    assert match is not None
    return match.group(1)


def _service(
    database: Database,
    *,
    sent: list[EmailMessage],
    fail: list[EmailDeliveryError] | None = None,
    always_dev: bool = False,
) -> AdminLoginService:
    failures = list(fail or ())

    class _Mail:
        async def send(self, message: EmailMessage) -> None:
            if failures:
                raise failures.pop(0)
            sent.append(message)

    return AdminLoginService(
        repository=PostgresAdminLoginRepository(database),
        composer=ThemedEmailComposer(couple_emails=(ADMIN_EMAIL,)),
        emails=_Mail(),
        roles={ADMIN_EMAIL: AdminRole.COUPLE, PLANNER_EMAIL: AdminRole.PLANNER},
        secret=SecretStr("segredo-de-teste-do-otp"),
        always=DEV_ADMIN_IDENTITY if always_dev else None,
    )


async def test_request_verify_authenticate_and_logout_lifecycle(database: Database) -> None:
    sent: list[EmailMessage] = []
    service = _service(database, sent=sent)
    challenge = uuid4()
    await service.send_code(challenge, ADMIN_EMAIL)
    (message,) = sent
    assert message.to == (ADMIN_EMAIL,)
    code = _extract_code(message)

    identity, token = await service.verify(challenge, ADMIN_EMAIL.upper(), code)
    assert (identity.email, identity.role) == (ADMIN_EMAIL, AdminRole.COUPLE)
    assert await service.authenticate(token) == identity

    await service.logout(token)
    with pytest.raises(UnauthorizedError):
        _ = await service.authenticate(token)


async def test_dev_mode_authenticates_without_cookie_but_respects_real_session(database: Database) -> None:
    sent: list[EmailMessage] = []
    service = _service(database, sent=sent, always_dev=True)
    assert await service.authenticate(None) == DEV_ADMIN_IDENTITY
    assert await service.authenticate("invalido") == DEV_ADMIN_IDENTITY

    challenge = uuid4()
    await service.send_code(challenge, PLANNER_EMAIL)
    identity, token = await service.verify(challenge, PLANNER_EMAIL, _extract_code(sent[0]))
    assert identity.role is AdminRole.PLANNER
    assert await service.authenticate(token) == identity


async def test_per_email_throttling_caps_codes_in_ten_minutes(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    sent: list[EmailMessage] = []
    service = _service(database, sent=sent)
    for _ in range(7):
        await service.send_code(uuid4(), ADMIN_EMAIL)
    assert len(sent) == 5
    assert "admin_login_throttled" in caplog.text


async def test_email_delivery_retries_and_stops_on_permanent_error(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.application.admin_login._SEND_PAUSE_SECONDS", 0.0)
    sent: list[EmailMessage] = []
    transient = _service(database, sent=sent, fail=[EmailDeliveryError("http_503", retryable=True)])
    await transient.send_code(uuid4(), ADMIN_EMAIL)
    assert len(sent) == 1

    sent.clear()
    permanent = _service(database, sent=sent, fail=[EmailDeliveryError("http_422", retryable=False)])
    await permanent.send_code(uuid4(), ADMIN_EMAIL)
    assert sent == []


async def test_queue_full_and_background_runner_survive_errors(
    database: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sent: list[EmailMessage] = []
    service = _service(database, sent=sent)
    for _ in range(105):
        _ = service.request_code("desconhecido@example.com")
    assert "admin_login_queue_full" in caplog.text

    calls: asyncio.Queue[None] = asyncio.Queue()

    async def broken(_challenge: object, _email: str) -> None:
        await calls.put(None)
        raise StorageError

    fresh = _service(database, sent=[])
    monkeypatch.setattr(fresh, "send_code", broken)
    _ = fresh.request_code(ADMIN_EMAIL)
    task = asyncio.create_task(fresh.run())
    async with asyncio.timeout(5):
        await calls.get()
    _ = task.cancel()
    _ = await asyncio.wait([task])
    assert "admin_login_storage_failed" in caplog.text


async def test_forget_old_removes_expired_codes_and_sessions(database: Database) -> None:
    sent: list[EmailMessage] = []
    service = _service(database, sent=sent)
    start = datetime(2027, 5, 1, 12, 0, tzinfo=UTC)
    with time_machine.travel(start, tick=False):
        challenge = uuid4()
        await service.send_code(challenge, ADMIN_EMAIL)
        _, token = await service.verify(challenge, ADMIN_EMAIL, _extract_code(sent[0]))
        await service.send_code(uuid4(), PLANNER_EMAIL)
    with time_machine.travel(start + timedelta(days=8), tick=False):
        await service.forget_old()
        with pytest.raises(UnauthorizedError):
            _ = await service.authenticate(token)


async def test_http_me_and_logout_endpoints(client: httpx.AsyncClient, world: World) -> None:
    me = await client.get("/api/admin/auth/me", headers=ADMIN_COOKIE)
    assert me.status_code == 200
    assert me.json() == {"email": ADMIN_EMAIL, "role": "couple"}
    assert (await client.post("/api/admin/auth/logout")).status_code == 204
    assert world.admin_login is not None
