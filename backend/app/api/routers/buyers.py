"""Base de compradores no painel dos noivos: lista filtrável, edição de contato e exclusão LGPD."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.guest_schemas import BuyerPromoteView
from app.api.openapi import ADMIN, problems, requires
from app.api.routers.admin import Limit, new_admin_router
from app.api.schemas import AdminBuyersView, BuyerView, parse_buyer_cursor
from app.api.services import Services
from app.domain.guests import PromoteBuyer
from app.domain.models import AdminRole, BuyerId, BuyerStatusFilter, UpdateBuyer

_update_commands: TypeAdapter[UpdateBuyer] = TypeAdapter(UpdateBuyer)
_promote_commands: TypeAdapter[PromoteBuyer] = TypeAdapter(PromoteBuyer)

BuyerBefore = Annotated[
    str | None,
    Query(pattern=r"^[0-9]{1,17}_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
]
SearchQuery = Annotated[str | None, Query(max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")]
StatusQuery = Annotated[BuyerStatusFilter | None, Query()]


def build_admin_buyers_router(services: Services) -> APIRouter:
    router = new_admin_router(services, roles=(AdminRole.COUPLE,))
    secured = requires(ADMIN)

    @router.get("/buyers", openapi_extra=secured, responses=problems("validation"))
    async def list_buyers(
        before: BuyerBefore = None,
        limit: Limit = 50,
        q: SearchQuery = None,
        status: StatusQuery = None,
    ) -> AdminBuyersView:
        cursor = parse_buyer_cursor(before) if before is not None else None
        page = await services.buyers.list_buyers(before=cursor, limit=limit, query=q, status=status)
        return AdminBuyersView.build(page)

    @router.patch(
        "/buyers/{buyer_id}",
        openapi_extra=secured,
        responses=problems("not-found", "payload-too-large", "validation"),
    )
    async def update_buyer(buyer_id: UUID, request: Request) -> BuyerView:
        changes = await read_json(request, _update_commands)
        return BuyerView.build(await services.buyers.update(BuyerId(buyer_id), changes))

    @router.delete(
        "/buyers/{buyer_id}",
        status_code=204,
        openapi_extra=secured,
        responses=problems("not-found", "validation"),
    )
    async def delete_buyer(buyer_id: UUID) -> Response:
        await services.buyers.delete(BuyerId(buyer_id))
        return Response(status_code=204)

    @router.post(
        "/buyers/{buyer_id}/promote",
        status_code=201,
        openapi_extra=secured,
        responses=problems("not-found", "buyer-already-linked", "payload-too-large", "validation"),
    )
    async def promote_buyer(buyer_id: UUID, request: Request) -> BuyerPromoteView:
        command = await read_json(request, _promote_commands)
        buyer, family = await services.guests.promote_buyer(BuyerId(buyer_id), command)
        return BuyerPromoteView.build(buyer, family)

    return router
