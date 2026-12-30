"""Entrada e saída do painel por código de seis dígitos (OTP) e sessão em cookie HttpOnly."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.openapi import ADMIN, problems, requires
from app.api.routers.admin import ADMIN_LOGIN_COOKIE, ADMIN_SESSION_COOKIE
from app.api.schemas import AdminMeView, Received
from app.api.services import Services
from app.application.admin_login import CODE_TTL, SESSION_TTL
from app.domain.models import RequestLoginCode, VerifyLoginCode
from app.infra.request_context import current_request_context

_request_commands: TypeAdapter[RequestLoginCode] = TypeAdapter(RequestLoginCode)
_verify_commands: TypeAdapter[VerifyLoginCode] = TypeAdapter(VerifyLoginCode)


def _parse_challenge(raw: str | None) -> UUID | None:
    if not raw:
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


def build_admin_auth_router(services: Services) -> APIRouter:
    router = APIRouter(prefix="/admin/auth", responses=problems("rate-limited"))
    secure = services.options.cookie_secure

    @router.post(
        "/request-code",
        status_code=202,
        responses=problems("payload-too-large", "validation"),
    )
    async def request_code(request: Request, response: Response) -> Received:
        command = await read_json(request, _request_commands)
        challenge = services.admin_login.request_code(command.email)
        response.set_cookie(
            key=ADMIN_LOGIN_COOKIE,
            value=str(challenge),
            max_age=int(CODE_TTL.total_seconds()),
            path="/api/admin/auth",
            httponly=True,
            secure=secure,
            samesite="strict",
        )
        return Received()

    @router.post(
        "/verify-code",
        responses=problems("unauthorized", "payload-too-large", "validation"),
    )
    async def verify_code(
        request: Request,
        response: Response,
        login_cookie: Annotated[str | None, Cookie(alias=ADMIN_LOGIN_COOKIE, include_in_schema=False)] = None,
    ) -> AdminMeView:
        command = await read_json(request, _verify_commands)
        identity, token = await services.admin_login.verify(_parse_challenge(login_cookie), command.email, command.code)
        context = current_request_context()
        if context is not None:
            context.admin_email = identity.email
        response.delete_cookie(
            key=ADMIN_LOGIN_COOKIE,
            path="/api/admin/auth",
            httponly=True,
            secure=secure,
            samesite="strict",
        )
        response.set_cookie(
            key=ADMIN_SESSION_COOKIE,
            value=token,
            max_age=int(SESSION_TTL.total_seconds()),
            path="/",
            httponly=True,
            secure=secure,
            samesite="lax",
        )
        return AdminMeView.build(identity)

    @router.post("/logout", status_code=204)
    async def logout(
        session_token: Annotated[str | None, Cookie(alias=ADMIN_SESSION_COOKIE, include_in_schema=False)] = None,
    ) -> Response:
        await services.admin_login.logout(session_token)
        response = Response(status_code=204)
        response.delete_cookie(
            key=ADMIN_SESSION_COOKIE,
            path="/",
            httponly=True,
            secure=secure,
            samesite="lax",
        )
        return response

    @router.get("/me", openapi_extra=requires(ADMIN), responses=problems("unauthorized"))
    async def me(
        session_token: Annotated[str | None, Cookie(alias=ADMIN_SESSION_COOKIE, include_in_schema=False)] = None,
    ) -> AdminMeView:
        identity = await services.admin_login.authenticate(session_token)
        context = current_request_context()
        if context is not None:
            context.admin_email = identity.email
        return AdminMeView.build(identity)

    return router
