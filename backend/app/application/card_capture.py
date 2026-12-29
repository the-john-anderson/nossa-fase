"""Pagamento com dois cartões: cobra as duas reservas ou desfaz tudo.

O pedido só chega aqui depois que o banco aprovou os dois valores. A partir daí o caminho é um só: ou os dois cartões
são cobrados, ou nenhum fica cobrado. Quem espera a cobrança está no banco de dados, e a decisão de desfazer também,
então um reinício não perde nada.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from app.domain.errors import PaymentUnavailableError, StorageError
from app.domain.models import EmailKind

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.application.checkout import CheckoutService
    from app.application.payment_events import PaymentEventService
    from app.domain.models import Order, OrderId
    from app.domain.ports import OrderNotifier, OrderRepository, PaymentGateway

logger = logging.getLogger(__name__)

_BATCH_SIZE: Final = 20
_POLL_SECONDS: Final = 30.0
# Daqui em diante a demora já não é normal, e o log passa a avisar como erro.
_TOO_LONG: Final = timedelta(minutes=30)
# Quando soltar a reserva que sobrou de uma tentativa sem sucesso. A última espera pega a que o banco aprovou depois do
# nosso prazo. Se nada disso der certo, ou se o site reiniciar antes, o gateway a desfaz sozinho em alguns dias, sem
# cobrar.
RELEASE_DELAYS: Final = (0.0, 30.0, 120.0, 900.0)


class CardQueue:
    """Liga o checkout, que reserva, à rotina que cobra ou solta."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock: Callable[[], float] = clock
        self._wake: asyncio.Event = asyncio.Event()
        self._releases: list[tuple[float, OrderId]] = []

    def follow_up(self, order: Order) -> None:
        """Recebe o pedido depois de cada tentativa, tenha ela dado certo ou não."""
        if order.is_known_uncharged:
            now = self._clock()
            self._releases += [(now + delay, order.id) for delay in RELEASE_DELAYS]
        self._wake.set()

    def take_due_releases(self) -> set[OrderId]:
        now = self._clock()
        due = {order_id for at, order_id in self._releases if at <= now}
        self._releases = [(at, order_id) for at, order_id in self._releases if at > now]
        return due

    def reset(self) -> None:
        self._wake.clear()

    async def wait(self) -> None:
        """Até o próximo pedido, a próxima soltura marcada ou a ronda de costume, o que vier antes."""
        next_release = min((at for at, _ in self._releases), default=None)
        seconds = _POLL_SECONDS
        if next_release is not None:
            seconds = min(seconds, max(next_release - self._clock(), 0.0))
        try:
            async with asyncio.timeout(seconds):
                _ = await self._wake.wait()
        except TimeoutError:
            return


class CardCaptureWorker:
    def __init__(
        self,
        *,
        queue: CardQueue,
        orders: OrderRepository,
        gateway: PaymentGateway,
        checkout: CheckoutService,
        payment_events: PaymentEventService,
        notifier: OrderNotifier,
    ) -> None:
        self._queue: CardQueue = queue
        self._orders: OrderRepository = orders
        self._gateway: PaymentGateway = gateway
        self._checkout: CheckoutService = checkout
        self._payment_events: PaymentEventService = payment_events
        self._notifier: OrderNotifier = notifier

    async def run(self) -> None:
        while True:
            self._queue.reset()
            try:
                await self.process_due()
            except* StorageError:
                logger.exception("card_capture_storage_failed")
            await self._queue.wait()

    async def process_due(self) -> None:
        orders = await self._orders.reserved_orders(limit=_BATCH_SIZE)
        # Um pedido lento no gateway não segura os outros.
        async with asyncio.TaskGroup() as group:
            for order in orders:
                _ = group.create_task(self._capture(order))
            for order_id in self._queue.take_due_releases():
                _ = group.create_task(self._release(order_id))

    async def _capture(self, order: Order) -> None:
        context = {"order_id": str(order.id)}
        try:
            charged = await self._charge_or_undo(order)
        except PaymentUnavailableError:
            # Continua à espera: a próxima ronda parte do que o gateway já fez.
            level = logging.ERROR if datetime.now(UTC) - order.created_at > _TOO_LONG else logging.WARNING
            logger.log(level, "card_capture_postponed", extra=context)
            return
        if charged:
            _ = await self._payment_events.confirm_cards(order)
            return
        # A reserva passou e a página disse que faltava só confirmar: quem a fechou precisa saber que não deu certo.
        await self._orders.mark_declined(order.id, email=EmailKind.PAYMENT_UNDONE)
        self._notifier.notify(order.id)

    async def _charge_or_undo(self, order: Order) -> bool:
        if order.undoing_at is None:
            if await self._gateway.capture_cards(order):
                return True
            # Gravado antes de devolver: sem isso, uma devolução interrompida faria a próxima ronda cobrar de novo.
            await self._orders.mark_undoing(order.id)
            logger.warning("card_capture_undone", extra={"order_id": str(order.id)})
        await self._gateway.undo_cards(order)
        return False

    async def _release(self, order_id: OrderId) -> None:
        try:
            await self._checkout.release_cards(order_id)
        except PaymentUnavailableError:
            logger.warning("card_release_postponed", extra={"order_id": str(order_id)})
