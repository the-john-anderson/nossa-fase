"""Pedido de devolução: o do convidado, sem login, e a fila do casal, no painel."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.openapi import ADMIN, problems, requires
from app.api.routers.admin import new_admin_router
from app.api.schemas import AdminOrderView, AdminRefundsView, CloseRefund, RefundAnswer
from app.api.services import Services
from app.domain.models import AskRefund, OrderId

_ask_commands: TypeAdapter[AskRefund] = TypeAdapter(AskRefund)
_close_commands: TypeAdapter[CloseRefund] = TypeAdapter(CloseRefund)


def build_refunds_router(services: Services) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/refund-requests",
        responses=problems("not-found", "refund-unavailable", "payload-too-large", "validation", "rate-limited"),
    )
    async def ask_refund(request: Request) -> RefundAnswer:
        return RefundAnswer.build(await services.refunds.ask(await read_json(request, _ask_commands)))

    return router


def build_admin_refunds_router(services: Services) -> APIRouter:
    router = new_admin_router(services)
    secured = requires(ADMIN)

    @router.get("/refunds", openapi_extra=secured)
    async def refunds() -> AdminRefundsView:
        return AdminRefundsView.build(await services.refunds.board())

    @router.patch(
        "/refunds/{order_id}",
        openapi_extra=secured,
        responses=problems("not-found", "refund-unavailable", "payload-too-large", "validation"),
    )
    async def close_refund(order_id: UUID, request: Request) -> AdminOrderView:
        command = await read_json(request, _close_commands)
        return AdminOrderView.build(await services.refunds.set_closed(OrderId(order_id), closed=command.closed))

    return router
