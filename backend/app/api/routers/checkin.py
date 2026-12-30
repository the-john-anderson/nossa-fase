"""Rotas do check-in offline da recepção (/api/checkin/*) e gestão de PINs no painel (/api/admin/checkin/*)."""

from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.checkin_schemas import AdminCheckinPinsView
from app.api.openapi import ADMIN, CHECKIN_SESSION, problems, requires
from app.api.routers.admin import new_admin_router
from app.api.services import Services
from app.domain.checkin import (
    CheckinPinId,
    CheckinSession,
    CheckinSnapshot,
    CheckinSummary,
    CheckinSyncResult,
    CreateCheckinPin,
    IssuedCheckinPin,
    SyncCheckinBatch,
    VerifyCheckinPin,
)
from app.domain.models import AdminRole
from app.infra.request_context import current_request_context

CHECKIN_SESSION_COOKIE: Final = "nossafase_checkin_session"
_CHECKIN_COOKIE_PATH: Final = "/api/checkin"

_create_pin_commands: TypeAdapter[CreateCheckinPin] = TypeAdapter(CreateCheckinPin)
_verify_pin_commands: TypeAdapter[VerifyCheckinPin] = TypeAdapter(VerifyCheckinPin)
_sync_commands: TypeAdapter[SyncCheckinBatch] = TypeAdapter(SyncCheckinBatch)

CheckinCookie = Annotated[str | None, Cookie(alias=CHECKIN_SESSION_COOKIE, include_in_schema=False)]


def build_admin_checkin_router(services: Services) -> APIRouter:
    router = new_admin_router(services, roles=(AdminRole.COUPLE, AdminRole.PLANNER))
    secured = requires(ADMIN)

    @router.post(
        "/checkin/pins",
        status_code=201,
        openapi_extra=secured,
        responses=problems("payload-too-large", "validation"),
    )
    async def create_pin(request: Request) -> IssuedCheckinPin:
        command = await read_json(request, _create_pin_commands)
        context = current_request_context()
        admin_email = context.admin_email if context is not None and context.admin_email else "desenvolvimento@local"
        return await services.checkin.create_pin(command, created_by_email=admin_email.lower())

    @router.get("/checkin/pins", openapi_extra=secured)
    async def list_pins() -> AdminCheckinPinsView:
        return AdminCheckinPinsView(pins=await services.checkin.list_pins())

    @router.delete(
        "/checkin/pins/{pin_id}",
        status_code=204,
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def revoke_pin(pin_id: UUID) -> Response:
        await services.checkin.revoke_pin(CheckinPinId(pin_id))
        return Response(status_code=204)

    @router.get("/checkin/summary", openapi_extra=secured)
    async def summary() -> CheckinSummary:
        return await services.checkin.summary()

    return router


def build_checkin_router(services: Services) -> APIRouter:
    router = APIRouter(prefix="/checkin", responses=problems("rate-limited"))
    secured = requires(CHECKIN_SESSION)

    @router.post(
        "/auth",
        responses=problems("unauthorized", "payload-too-large", "validation"),
    )
    async def authenticate(request: Request, response: Response) -> CheckinSession:
        command = await read_json(request, _verify_pin_commands)
        cookie_value, session = await services.checkin.authenticate_pin(command.pin)
        response.set_cookie(
            key=CHECKIN_SESSION_COOKIE,
            value=cookie_value,
            expires=session.expires_at,
            httponly=True,
            secure=services.options.cookie_secure,
            samesite="lax",
            path=_CHECKIN_COOKIE_PATH,
        )
        return session

    @router.post("/logout", status_code=204)
    async def logout() -> Response:
        response = Response(status_code=204)
        response.delete_cookie(
            key=CHECKIN_SESSION_COOKIE,
            path=_CHECKIN_COOKIE_PATH,
            httponly=True,
            secure=services.options.cookie_secure,
            samesite="lax",
        )
        return response

    @router.get("/snapshot", openapi_extra=secured, responses=problems("unauthorized"))
    async def snapshot(checkin_cookie: CheckinCookie = None) -> CheckinSnapshot:
        return await services.checkin.snapshot(checkin_cookie)

    @router.post(
        "/sync",
        openapi_extra=secured,
        responses=problems("unauthorized", "payload-too-large", "validation"),
    )
    async def sync(request: Request, checkin_cookie: CheckinCookie = None) -> CheckinSyncResult:
        _ = await services.checkin.verify_session(checkin_cookie)
        batch = await read_json(request, _sync_commands)
        return await services.checkin.sync(checkin_cookie, batch)

    return router
