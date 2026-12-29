"""Cria as parcelas do Pix Automático na janela que o banco aceita e resolve as autorizações sem aviso.

O aviso do gateway é o caminho normal. Mas ele se perde se os eventos não estiverem marcados no painel ou se a fila de
avisos parar, e aí as parcelas deixariam de ser cobradas sem que ninguém notasse. Por isso esta rotina também pergunta.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from app.domain.errors import PaymentUnavailableError, StorageError
from app.domain.schedule import PIX_AUTO_MIN_LEAD_DAYS, PIX_AUTO_SCHEDULE_LEAD_DAYS, today_sao_paulo

if TYPE_CHECKING:
    from app.application.payment_events import PaymentEventService
    from app.domain.models import Order, OrderInstallment
    from app.domain.ports import OrderNotifier, OrderRepository, PaymentGateway

logger = logging.getLogger(__name__)

_BATCH_SIZE: Final = 20
_POLL_SECONDS: Final = 300.0
# O banco confirma a autorização logo depois do primeiro pagamento, e o gateway avisa em seguida.
_SETTLE_TIME: Final = timedelta(minutes=30)
_BASE_DELAY: Final = timedelta(minutes=5)
_MAX_DELAY: Final = timedelta(hours=6)
_MAX_DOUBLINGS: Final = 7
# O gateway dá a cobrança por vencida no dia seguinte: a folga é para o aviso dele chegar primeiro.
_OUTCOME_DAYS: Final = 2
_REFUNDED: Final = "ORDER_REFUNDED"


class PixAutomaticSignal:
    """Liga quem trata os avisos, que muda o pedido, à rotina que age no gateway."""

    def __init__(self) -> None:
        self._wake: asyncio.Event = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    def reset(self) -> None:
        self._wake.clear()

    async def wait(self) -> None:
        try:
            async with asyncio.timeout(_POLL_SECONDS):
                _ = await self._wake.wait()
        except TimeoutError:
            return


class PixAutomaticWorker:
    def __init__(
        self,
        *,
        signal: PixAutomaticSignal,
        orders: OrderRepository,
        gateway: PaymentGateway,
        payment_events: PaymentEventService,
        notifier: OrderNotifier,
    ) -> None:
        self._signal: PixAutomaticSignal = signal
        self._orders: OrderRepository = orders
        self._gateway: PaymentGateway = gateway
        self._payment_events: PaymentEventService = payment_events
        self._notifier: OrderNotifier = notifier

    async def run(self) -> None:
        while True:
            self._signal.reset()
            try:
                handled = await self.process_due()
            except StorageError:
                logger.exception("pix_auto_storage_failed")
                handled = 0
            if handled < _BATCH_SIZE:
                await self._signal.wait()

    async def process_due(self) -> int:
        """Devolve quantas parcelas estavam na vez. As que falham saem dela por um tempo, então a fila sempre anda."""
        now = datetime.now(UTC)
        for order in await self._orders.unsettled_authorizations(before=now - _SETTLE_TIME, limit=_BATCH_SIZE):
            await self._sync(order)
        for order in await self._orders.refunded_with_live_authorization(limit=_BATCH_SIZE):
            await self._cancel_refunded(order)
        cutoff = today_sao_paulo(now) + timedelta(days=PIX_AUTO_SCHEDULE_LEAD_DAYS)
        due = await self._orders.due_pix_automatic_installments(due_on_or_before=cutoff, now=now, limit=_BATCH_SIZE)
        for order, installment in due:
            await self._schedule(order, installment)
        overdue = today_sao_paulo(now) - timedelta(days=_OUTCOME_DAYS)
        unsettled = await self._orders.unsettled_installments(due_on_or_before=overdue, now=now, limit=_BATCH_SIZE)
        for order, installment in unsettled:
            await self._find_outcome(order, installment)
        return len(due)

    async def _find_outcome(self, order: Order, installment: OrderInstallment) -> None:
        if installment.payment_id is None:
            return
        try:
            kind = await self._gateway.find_installment_outcome(installment.payment_id)
        except PaymentUnavailableError:
            kind = None
        if kind is not None:
            await self._payment_events.settle_installment(order, installment, kind)
        # Se o aviso resolveu a parcela, isto não muda nada: ela já saiu da vez.
        await self._postpone(order, installment)

    async def _sync(self, order: Order) -> None:
        """Pergunta ao gateway em que pé está a autorização e aplica a resposta como se fosse o aviso."""
        try:
            charge = await self._gateway.find_charge(order)
        except PaymentUnavailableError:
            logger.warning("pix_auto_sync_postponed", extra={"order_id": str(order.id)})
            return
        if charge is not None and charge.pix_automatic is not None:
            await self._payment_events.settle_authorization(order, charge.pix_automatic)

    async def _cancel_refunded(self, order: Order) -> None:
        plan = order.pix_automatic
        if plan is None or plan.authorization_id is None:
            return
        context = {"order_id": str(order.id)}
        try:
            await self._gateway.cancel_pix_automatic(plan.authorization_id)
        except PaymentUnavailableError:
            logger.exception("pix_auto_cancel_postponed", extra=context)
            return
        _ = await self._orders.cancel_pix_automatic_order(order.id, reason=_REFUNDED, at=datetime.now(UTC))
        logger.info("pix_auto_cancelled_after_refund", extra=context)
        self._notifier.notify(order.id)

    async def _schedule(self, order: Order, installment: OrderInstallment) -> None:
        context = {"order_id": str(order.id), "installment_number": installment.number}
        try:
            payment_id = await self._gateway.create_pix_automatic_installment(order, installment)
        except PaymentUnavailableError as exc:
            await self._handle_failure(order, installment, refused=not exc.charge_possible)
            return
        await self._orders.mark_installment_created(order.id, installment.number, payment_id=payment_id)
        logger.info("pix_auto_installment_created", extra=context)
        self._notifier.notify(order.id)

    async def _handle_failure(self, order: Order, installment: OrderInstallment, *, refused: bool) -> None:
        now = datetime.now(UTC)
        context = {
            "order_id": str(order.id),
            "installment_number": installment.number,
            "attempts": installment.attempts + 1,
        }
        if refused:
            # A autorização pode ter acabado sem aviso. Aí as parcelas são canceladas aqui, e o resto não muda nada.
            await self._sync(order)
        is_too_late = installment.due_date < today_sao_paulo(now) + timedelta(days=PIX_AUTO_MIN_LEAD_DAYS)
        # Só com a recusa em mãos: sem resposta, a cobrança pode ter sido criada, e a próxima tentativa a encontra.
        if refused and is_too_late:
            if await self._orders.refuse_installment(order.id, installment.number, at=now):
                logger.error("pix_auto_installment_lost", extra=context)
                self._notifier.notify(order.id)
            return
        # Sem resposta por tanto tempo, o mais provável é a chave do gateway, e só o casal pode trocá-la.
        if is_too_late and await self._orders.alert_stuck_installment(order.id, installment.number, at=now):
            logger.error("pix_auto_installment_stuck", extra=context)
        await self._postpone(order, installment)
        logger.warning("pix_auto_installment_postponed", extra=context)

    async def _postpone(self, order: Order, installment: OrderInstallment) -> None:
        delay = min(_BASE_DELAY * (1 << min(installment.attempts, _MAX_DOUBLINGS)), _MAX_DELAY)
        await self._orders.postpone_installment(order.id, installment.number, next_attempt_at=datetime.now(UTC) + delay)
