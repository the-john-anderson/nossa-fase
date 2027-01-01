from typing import Annotated, Final
from uuid import UUID

from fastapi import APIRouter, Cookie, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter

from app.api.body import read_json
from app.api.openapi import ORDER_TOKEN, problems, requires
from app.api.order_events import MEDIA_TYPE, OrderEventsResponse
from app.api.schemas import OrderView
from app.api.services import Services
from app.application.checkout import PlacedOrder
from app.domain.errors import IdempotencyKeyMissingError
from app.domain.models import OrderId, PaymentMethod, PlaceOrder, PlaceQuadroOrder
from app.infra.request_context import current_request_context

_COOKIE: Final = "order_token"
_DAY: Final = 24 * 60 * 60
_COOKIE_MAX_AGE: Final = 7 * _DAY
# O banco pode confirmar o boleto muitos dias depois do vencimento.
_BOLETO_COOKIE_MAX_AGE: Final = 30 * _DAY
_commands: TypeAdapter[PlaceOrder] = TypeAdapter(PlaceOrder)
_quadro_commands: TypeAdapter[PlaceQuadroOrder] = TypeAdapter(PlaceQuadroOrder)

OrderToken = Annotated[str | None, Cookie(include_in_schema=False)]


def build_orders_router(services: Services) -> APIRouter:
    router = APIRouter(prefix="/orders", responses=problems("validation", "rate-limited"))
    follow_errors = problems("not-found")
    place_errors = problems(
        "idempotency-key-missing",
        "payment-declined",
        "idempotency-conflict",
        "payload-too-large",
        "payment-unavailable",
    )

    @router.post("", status_code=201, responses=place_errors)
    async def place_order(
        request: Request, response: Response, idempotency_key: Annotated[str | None, Header()] = None
    ) -> OrderView:
        key = _parse_key(idempotency_key)
        command = await read_json(request, _commands)
        placed = await services.checkout.place_order(command, idempotency_key=key, client_ip=_client_ip())
        return _follow(response, placed)

    @router.post("/quadro", status_code=201, responses=place_errors)
    async def place_quadro_order(
        request: Request, response: Response, idempotency_key: Annotated[str | None, Header()] = None
    ) -> OrderView:
        key = _parse_key(idempotency_key)
        command = await read_json(request, _quadro_commands)
        placed = await services.checkout.place_quadro_order(command, idempotency_key=key, client_ip=_client_ip())
        return _follow(response, placed)

    def _follow(response: Response, placed: PlacedOrder) -> OrderView:
        """Entrega a credencial que deixa este navegador, e só ele, acompanhar o pedido."""
        response.set_cookie(
            _COOKIE,
            placed.token,
            max_age=_BOLETO_COOKIE_MAX_AGE if placed.order.method is PaymentMethod.BOLETO else _COOKIE_MAX_AGE,
            path=f"/api/orders/{placed.order.id}",
            secure=services.options.cookie_secure,
            httponly=True,
            samesite="strict",
        )
        return OrderView.build(placed.order)

    @router.get("/{order_id}", openapi_extra=requires(ORDER_TOKEN), responses=follow_errors)
    async def get_order(order_id: UUID, order_token: OrderToken = None) -> OrderView:
        order = await services.order_queries.get(OrderId(order_id), order_token)
        services.code_recovery.request(order)
        return OrderView.build(order)

    @router.get(
        "/{order_id}/events",
        response_class=StreamingResponse,
        openapi_extra=requires(ORDER_TOKEN),
        responses=follow_errors | {200: {"description": "Mudanças de status em SSE", "content": {MEDIA_TYPE: {}}}},
    )
    async def order_events(order_id: UUID, order_token: OrderToken = None) -> OrderEventsResponse:
        await services.order_queries.authorize(OrderId(order_id), order_token)
        return OrderEventsResponse(services.order_streams, OrderId(order_id), client_ip=_client_ip())

    return router


def build_dev_router(services: Services) -> APIRouter:
    router = APIRouter(prefix="/dev/orders")

    @router.post("/{order_id}/confirm", status_code=204, responses=problems("not-found", "validation", "rate-limited"))
    async def confirm(order_id: UUID) -> None:
        await services.payment_events.simulate_confirmation(order_id)

    return router


def _client_ip() -> str:
    context = current_request_context()
    return context.client_ip if context else ""


def _parse_key(value: str | None) -> UUID:
    try:
        return UUID(value or "")
    except ValueError:
        raise IdempotencyKeyMissingError from None
