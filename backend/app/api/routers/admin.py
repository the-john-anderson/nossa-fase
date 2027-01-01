from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, Query, Request
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.openapi import ADMIN, problems, requires
from app.api.schemas import (
    AdminMuralView,
    AdminOrdersView,
    AdminOrderView,
    HideEntry,
)
from app.api.services import Services
from app.domain.errors import ForbiddenError
from app.domain.models import AdminMuralEntry, AdminRole, OrderId, SalesSummary
from app.infra.request_context import current_request_context

_hide_commands: TypeAdapter[HideEntry] = TypeAdapter(HideEntry)

ADMIN_SESSION_COOKIE: Final = "nossafase_admin_session"
ADMIN_LOGIN_COOKIE: Final = "nossafase_admin_login"
Before = Annotated[UUID | None, Query()]
Limit = Annotated[int, Query(ge=1, le=100)]


def new_admin_router(services: Services, *, roles: tuple[AdminRole, ...] = (AdminRole.COUPLE,)) -> APIRouter:
    """Router vazio com o login e o papel do painel: toda rota posta nele já nasce protegida."""
    allowed = frozenset(roles)

    async def require_admin(
        session_token: Annotated[str | None, Cookie(alias=ADMIN_SESSION_COOKIE, include_in_schema=False)] = None,
    ) -> None:
        identity = await services.admin_login.authenticate(session_token)
        context = current_request_context()
        if context is not None:
            context.admin_email = identity.email
        if identity.role not in allowed:
            raise ForbiddenError

    return APIRouter(
        prefix="/admin",
        dependencies=[Depends(require_admin)],
        responses=problems("unauthorized", "forbidden", "rate-limited"),
    )


def build_admin_router(services: Services) -> APIRouter:
    router = new_admin_router(services)
    secured = requires(ADMIN)

    @router.get("/summary", openapi_extra=secured)
    async def summary() -> SalesSummary:
        return await services.admin.summary()

    @router.get("/orders", openapi_extra=secured, responses=problems("validation"))
    async def orders(before: Before = None, limit: Limit = 50) -> AdminOrdersView:
        return AdminOrdersView.build(await services.admin.orders(before=before, limit=limit))

    @router.delete(
        "/orders/{order_id}/personal-data",
        openapi_extra=secured,
        responses=problems("not-found", "order-pending", "validation"),
    )
    async def anonymize(order_id: UUID) -> AdminOrderView:
        return AdminOrderView.build(await services.admin.anonymize(OrderId(order_id)))

    @router.delete(
        "/orders/{order_id}/pix-automatic",
        openapi_extra=secured,
        responses=problems("not-found", "pix-automatic-unavailable", "payment-unavailable", "validation"),
    )
    async def cancel_pix_automatic(order_id: UUID) -> AdminOrderView:
        return AdminOrderView.build(await services.admin.cancel_pix_automatic(OrderId(order_id)))

    @router.get("/mural", openapi_extra=secured, responses=problems("validation"))
    async def mural(before: Before = None, limit: Limit = 50) -> AdminMuralView:
        return AdminMuralView.build(await services.mural.admin_page(before=before, limit=limit))

    @router.patch(
        "/mural/{entry_id}",
        openapi_extra=secured,
        responses=problems("not-found", "payload-too-large", "validation"),
    )
    async def hide_entry(entry_id: UUID, request: Request) -> AdminMuralEntry:
        command = await read_json(request, _hide_commands)
        return await services.mural.set_hidden(entry_id, hidden=command.hidden)

    return router
