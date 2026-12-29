"""Pedido de devolução. No cartão o site pede o estorno sozinho; no Pix e no boleto quem decide é o casal."""

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from app.domain.errors import NotFoundError, RefundUnavailableError
from app.domain.models import CARD_METHODS, Order, OrderId, OrderStatus, RefundRequest, RefundState
from app.domain.moderation import clean_comment

if TYPE_CHECKING:
    from app.domain.models import AskRefund
    from app.domain.ports import OrderRepository, RefundRepository, Wakeable

COMMENT_MAX_LENGTH: Final = 500
_FINISHED_SHOWN: Final = 50
_NO_MATCH: Final = "Não encontramos um pedido com esse código e esse e-mail. Confira os dois no recibo."
_ALREADY_REFUNDED: Final = "O valor deste pedido já foi devolvido."
_NOT_PAID: Final = "Não recebemos o pagamento deste pedido, então não há valor a devolver."
_IN_PROGRESS: Final = "O estorno deste pedido já foi feito ou está em andamento."


@dataclass(frozen=True, slots=True)
class RefundBoard:
    open: tuple[Order, ...]
    finished: tuple[Order, ...]


class RefundService:
    def __init__(
        self, *, orders: OrderRepository, refunds: RefundRepository, email_worker: Wakeable, refund_worker: Wakeable
    ) -> None:
        self._orders: OrderRepository = orders
        self._refunds: RefundRepository = refunds
        self._email_worker: Wakeable = email_worker
        self._refund_worker: Wakeable = refund_worker

    async def ask(self, command: AskRefund) -> Order:
        """Repetir devolve o pedido de devolução que já existe, sem mudar nada nem mandar outro e-mail."""
        comment = None if command.comment is None else clean_comment(command.comment, max_length=COMMENT_MAX_LENGTH)
        order = await self._orders.get(OrderId(command.order_id))
        # Código e e-mail errados dão a mesma resposta, para não revelar quais pedidos existem.
        if order is None or not _same_email(order.payer_email, command.email):
            raise NotFoundError(_NO_MATCH)
        if order.refund is not None:
            return order
        _require_paid(order)
        automatic = order.method in CARD_METHODS
        request = RefundRequest(
            state=RefundState.QUEUED if automatic else RefundState.AWAITING_COUPLE,
            reason=command.reason,
            comment=comment,
            requested_at=datetime.now(UTC),
        )
        if await self._refunds.open(order.id, request):
            self._email_worker.wake()
            if automatic:
                self._refund_worker.wake()
        order = await self._reload(order.id)
        if order.refund is None:
            # O estorno ou a anonimização chegou no meio do caminho.
            _require_paid(order)
            raise NotFoundError(_NO_MATCH)
        return order

    async def board(self) -> RefundBoard:
        return RefundBoard(
            open=await self._refunds.open_orders(), finished=await self._refunds.finished_orders(limit=_FINISHED_SHOWN)
        )

    async def set_closed(self, order_id: OrderId, *, closed: bool) -> Order:
        """Encerra sem devolver, ou reabre. Não vale para o estorno que já está com o Asaas."""
        await self._refunds.set_closed(order_id, closed_at=datetime.now(UTC) if closed else None)
        order = await self._reload(order_id)
        if order.refund is None:
            raise NotFoundError
        wanted = RefundState.CLOSED if closed else RefundState.AWAITING_COUPLE
        if order.status is not OrderStatus.PAID or order.refund.state is not wanted:
            raise RefundUnavailableError(_IN_PROGRESS)
        return order

    async def _reload(self, order_id: OrderId) -> Order:
        order = await self._orders.get(order_id)
        if order is None:
            raise NotFoundError
        return order


def _same_email(stored: str | None, given: str) -> bool:
    return stored is not None and hmac.compare_digest(stored.lower().encode(), given.lower().encode())


def _require_paid(order: Order) -> None:
    if order.status is OrderStatus.REFUNDED:
        raise RefundUnavailableError(_ALREADY_REFUNDED)
    if order.status is not OrderStatus.PAID:
        raise RefundUnavailableError(_NOT_PAID)
