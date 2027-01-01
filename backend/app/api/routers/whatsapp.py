"""Rotas do painel de disparos WhatsApp e webhook da Meta Cloud API."""

import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.openapi import ADMIN, WHATSAPP_SIGNATURE, problems, requires
from app.api.routers.admin import Limit, new_admin_router
from app.api.schemas import Received
from app.api.services import Services
from app.api.whatsapp_schemas import AdminWhatsAppMessagesView, parse_whatsapp_cursor
from app.domain.errors import UnauthorizedError
from app.domain.guests import GuestFamilyId
from app.domain.models import AdminRole
from app.domain.whatsapp import DispatchWhatsAppCampaign, DispatchWhatsAppResult, WhatsAppMessageStatus
from app.infra.whatsapp.webhook import verify_meta_signature

_dispatch_commands: TypeAdapter[DispatchWhatsAppCampaign] = TypeAdapter(DispatchWhatsAppCampaign)

WhatsAppBefore = Annotated[
    str | None,
    Query(pattern=r"^[0-9]{1,17}_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
]
FamilyIdQuery = Annotated[UUID | None, Query()]
StatusQuery = Annotated[WhatsAppMessageStatus | None, Query()]
HubModeQuery = Annotated[str | None, Query(alias="hub.mode", max_length=32)]
HubVerifyTokenQuery = Annotated[str | None, Query(alias="hub.verify_token", max_length=256)]
HubChallengeQuery = Annotated[str | None, Query(alias="hub.challenge", max_length=128, pattern=r"^[A-Za-z0-9._-]+$")]


def build_admin_whatsapp_router(services: Services) -> APIRouter:
    router = new_admin_router(services, roles=(AdminRole.COUPLE, AdminRole.PLANNER))
    secured = requires(ADMIN)

    @router.post(
        "/whatsapp/dispatch",
        openapi_extra=secured,
        responses=problems("payload-too-large", "validation"),
    )
    async def dispatch_campaign(request: Request) -> DispatchWhatsAppResult:
        command = await read_json(request, _dispatch_commands)
        return await services.whatsapp.dispatch_campaign(command)

    @router.get("/whatsapp/messages", openapi_extra=secured, responses=problems("validation"))
    async def list_messages(
        before: WhatsAppBefore = None,
        limit: Limit = 50,
        family_id: FamilyIdQuery = None,
        status: StatusQuery = None,
    ) -> AdminWhatsAppMessagesView:
        cursor = parse_whatsapp_cursor(before) if before is not None else None
        page = await services.whatsapp.list_messages(
            before=cursor,
            limit=limit,
            family_id=GuestFamilyId(family_id) if family_id is not None else None,
            status=status,
        )
        return AdminWhatsAppMessagesView.build(page)

    return router


def build_whatsapp_webhook_router(services: Services) -> APIRouter:
    router = APIRouter()
    verify_token = (
        services.options.whatsapp_verify_token.get_secret_value().encode()
        if services.options.whatsapp_verify_token is not None
        else None
    )
    app_secret = (
        services.options.whatsapp_app_secret.get_secret_value().encode()
        if services.options.whatsapp_app_secret is not None
        else None
    )

    @router.get(
        "/webhooks/whatsapp",
        response_class=PlainTextResponse,
        responses={
            **problems("unauthorized", "validation"),
            200: {"content": {"text/plain": {"schema": {"type": "string"}}}, "description": "Desafio da Meta"},
        },
    )
    async def verify_webhook(
        hub_mode: HubModeQuery = None,
        hub_verify_token: HubVerifyTokenQuery = None,
        hub_challenge: HubChallengeQuery = None,
    ) -> PlainTextResponse:
        if (
            verify_token is None
            or hub_mode != "subscribe"
            or not hub_challenge
            or not hmac.compare_digest((hub_verify_token or "").encode(), verify_token)
        ):
            raise UnauthorizedError
        return PlainTextResponse(content=hub_challenge)

    @router.post(
        "/webhooks/whatsapp",
        openapi_extra=requires(WHATSAPP_SIGNATURE),
        responses=problems("unauthorized", "payload-too-large", "validation"),
    )
    async def whatsapp_webhook(
        request: Request,
        x_hub_signature_256: Annotated[str | None, Header(include_in_schema=False)] = None,
    ) -> Received:
        body = await request.body()
        if app_secret is None or not verify_meta_signature(body, x_hub_signature_256, app_secret=app_secret):
            raise UnauthorizedError
        await services.whatsapp.handle_webhook(services.parse_whatsapp_webhook(body))
        return Received()

    return router
