import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from app.domain.errors import NotFoundError, OrderPendingError, PixAutomaticUnavailableError
from app.domain.models import OrderStatus, PaymentMethod, PixAutoAuthStatus

if TYPE_CHECKING:
    from uuid import UUID

    from app.application.keyed_lock import KeyedLock
    from app.domain.models import Order, OrderId, SalesSummary
    from app.domain.ports import AdminRepository, OrderNotifier, OrderRepository, PaymentGateway, Wakeable

logger = logging.getLogger(__name__)

_ADMIN_CANCEL_REASON: Final = "CANCELLED_BY_ADMIN"
_CANCELLABLE_AUTH: Final = frozenset({PixAutoAuthStatus.CREATED, PixAutoAuthStatus.ACTIVE})


@dataclass(frozen=True, slots=True)
class OrderPage:
    orders: tuple[Order, ...]
    next_before: UUID | None


class AdminService:
    def __init__(
        self,
        repository: AdminRepository,
        *,
        order_locks: KeyedLock[OrderId],
        orders: OrderRepository,
        gateway: PaymentGateway,
        notifier: OrderNotifier,
        email_worker: Wakeable,
    ) -> None:
        self._repository: AdminRepository = repository
        self._order_locks: KeyedLock[OrderId] = order_locks
        self._orders: OrderRepository = orders
        self._gateway: PaymentGateway = gateway
        self._notifier: OrderNotifier = notifier
        self._email_worker: Wakeable = email_worker

    async def summary(self) -> SalesSummary:
        return await self._repository.summary()

    async def orders(self, *, before: UUID | None, limit: int) -> OrderPage:
        found = await self._repository.list_orders(before=before, limit=limit + 1)
        orders = found[:limit]
        return OrderPage(orders, orders[-1].id if len(found) > limit else None)

    async def anonymize(self, order_id: OrderId) -> Order:
        """Atende o pedido de eliminação do titular (LGPD, art. 18). Repetir não muda nada."""
        now = datetime.now(UTC)
        # A mesma trava da fila de e-mails: o que já está saindo termina antes, e nada sai depois.
        async with self._order_locks.hold(order_id):
            order = await self._repository.anonymize_order(order_id, at=now)
        if order is None:
            raise NotFoundError
        if order.anonymized_at is None:
            raise OrderPendingError
        if order.anonymized_at == now:
            logger.info("order_anonymized", extra={"order_id": str(order_id)})
        # Também ao repetir: se a limpeza do arquivo falhou da primeira vez, é aqui que ela se completa.
        await self._repository.scrub()
        return order

    async def cancel_pix_automatic(self, order_id: OrderId) -> Order:
        """Cancela a autorização recorrente no gateway e interrompe parcelas futuras."""
        order = await self._orders.get(order_id)
        if order is None:
            raise NotFoundError
        plan = order.pix_automatic
        if (
            order.method is not PaymentMethod.PIX_AUTOMATIC
            or plan is None
            or plan.authorization_id is None
            or plan.status not in _CANCELLABLE_AUTH
        ):
            raise PixAutomaticUnavailableError
        await self._gateway.cancel_pix_automatic(plan.authorization_id)
        updated = await self._orders.cancel_pix_automatic_order(
            order_id, reason=_ADMIN_CANCEL_REASON, at=datetime.now(UTC)
        )
        if updated is None:
            raise NotFoundError
        logger.info("pix_auto_cancelled_by_admin", extra={"order_id": str(order_id)})
        self._notifier.notify(order_id)
        has_unpaid = plan.paid_count < len(plan.installments)
        if order.status is OrderStatus.PAID and order.payer_email is not None and has_unpaid:
            self._email_worker.wake()
        return updated
