"""Estorno automático do cartão. Quem confirma é o webhook; o que não der certo vai para o casal, com um aviso."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from app.domain.errors import PaymentUnavailableError, RefundRefusedError, StorageError
from app.domain.models import DueRefund, OrderStatus, RefundState

if TYPE_CHECKING:
    from app.domain.ports import OrderRepository, PaymentGateway, RefundRepository, Wakeable

logger = logging.getLogger(__name__)

# Quanto insistir com o gateway fora do ar antes de passar o caso ao casal.
MAX_AGE: Final = timedelta(days=1)
# Quanto esperar o webhook de um estorno aceito. A fila do Asaas atrasa minutos; dois dias já é sinal de problema.
CONFIRMATION_TTL: Final = timedelta(days=2)
_BATCH_SIZE: Final = 20
_POLL_SECONDS: Final = 60.0
_BASE_DELAY: Final = timedelta(minutes=1)
_MAX_DELAY: Final = timedelta(hours=1)
# Já passa de _MAX_DELAY; sem este teto, muitas tentativas estourariam o timedelta.
_MAX_DOUBLINGS: Final = 6


class RefundWorker:
    def __init__(
        self, *, orders: OrderRepository, refunds: RefundRepository, gateway: PaymentGateway, email_worker: Wakeable
    ) -> None:
        self._orders: OrderRepository = orders
        self._refunds: RefundRepository = refunds
        self._gateway: PaymentGateway = gateway
        self._email_worker: Wakeable = email_worker
        self._wake: asyncio.Event = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def run(self) -> None:
        while True:
            self._wake.clear()
            try:
                handled = await self.process_due()
            except StorageError:
                logger.exception("refund_storage_failed")
                handled = 0
            if handled < _BATCH_SIZE:
                await self._sleep()

    async def process_due(self) -> int:
        refunds = await self._refunds.due(now=datetime.now(UTC), limit=_BATCH_SIZE)
        for refund in refunds:
            await self._process(refund)
        return len(refunds)

    async def _sleep(self) -> None:
        try:
            async with asyncio.timeout(_POLL_SECONDS):
                _ = await self._wake.wait()
        except TimeoutError:
            return

    async def _process(self, refund: DueRefund) -> None:
        order = await self._orders.get(refund.order_id)
        if order is None or order.status is not OrderStatus.PAID:
            return
        if refund.state is RefundState.REQUESTED:
            await self._hand_over(refund, "never_confirmed")
            return
        now = datetime.now(UTC)
        try:
            await self._gateway.refund(order)
        except RefundRefusedError as exc:
            await self._hand_over(refund, exc.reason)
        except PaymentUnavailableError:
            if now - refund.requested_at >= MAX_AGE:
                await self._hand_over(refund, "gateway_unavailable")
                return
            delay = min(_BASE_DELAY * (1 << min(refund.attempts, _MAX_DOUBLINGS)), _MAX_DELAY)
            await self._refunds.schedule_retry(refund.order_id, next_attempt_at=now + delay)
        else:
            logger.info("refund_requested", extra={"order_id": str(refund.order_id)})
            await self._refunds.mark_requested(refund.order_id, check_at=now + CONFIRMATION_TTL)

    async def _hand_over(self, refund: DueRefund, reason: str) -> None:
        logger.error("refund_needs_the_couple", extra={"order_id": str(refund.order_id), "reason": reason})
        if await self._refunds.hand_over(refund.order_id, at=datetime.now(UTC)):
            self._email_worker.wake()
