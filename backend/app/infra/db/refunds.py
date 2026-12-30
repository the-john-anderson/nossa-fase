"""Pedidos de devolução no PostgreSQL. Só um pedido pago tem devolução em aberto."""

from datetime import datetime
from typing import TYPE_CHECKING, Final, LiteralString
from uuid import UUID, uuid7

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import DueRefund, EmailKind, Order, OrderId, OutboxId, RefundRequest, RefundState
from app.infra.db.order_rules import lock_order
from app.infra.db.outbox import insert_email
from app.infra.db.rows import fetch_all, fetch_orders

if TYPE_CHECKING:
    from app.infra.db.database import Database

_JOIN_REFUND: Final = "JOIN refund_requests AS refund ON refund.order_id = orders.id "
_OPEN: Final = (
    f"{_JOIN_REFUND}WHERE orders.status = 'paid' AND refund.state <> 'closed' ORDER BY refund.requested_at, orders.id"
)
_FINISHED: Final = (
    f"{_JOIN_REFUND}WHERE refund.state = 'closed' OR orders.status = 'refunded' "
    "ORDER BY refund.requested_at DESC, orders.id DESC LIMIT %(n)s"
)
_IS_PAID: Final = "EXISTS (SELECT 1 FROM orders WHERE id = %(id)s AND status = 'paid')"


class _DueRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: UUID
    state: RefundState
    attempts: int
    requested_at: datetime


_due_rows: TypeAdapter[list[_DueRow]] = TypeAdapter(list[_DueRow])


class PostgresRefundRepository:
    """As gravações travam o pedido antes: o estorno pode ser confirmado pelo gateway no mesmo instante."""

    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def open(self, order_id: OrderId, request: RefundRequest) -> bool:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            cursor = await connection.execute(
                "INSERT INTO refund_requests (order_id, state, reason, comment, requested_at, next_attempt_at) "
                "SELECT id, %(state)s, %(reason)s, %(comment)s, %(at)s, %(next)s::timestamptz FROM orders "
                "WHERE id = %(id)s AND status = 'paid' AND anonymized_at IS NULL ON CONFLICT (order_id) DO NOTHING",
                {
                    "id": order_id,
                    "state": request.state.value,
                    "reason": request.reason.value if request.reason else None,
                    "comment": request.comment,
                    "at": request.requested_at,
                    "next": request.requested_at if request.state is RefundState.QUEUED else None,
                },
            )
            if cursor.rowcount != 1:
                return False
            for kind in (EmailKind.REFUND_ALERT, EmailKind.REFUND_RECEIVED):
                await insert_email(connection, OutboxId(uuid7()), order_id, kind, at=request.requested_at)
            return True

    async def due(self, *, now: datetime, limit: int) -> tuple[DueRefund, ...]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                "SELECT refund.order_id, refund.state, refund.attempts, refund.requested_at "
                "FROM refund_requests AS refund JOIN orders ON orders.id = refund.order_id "
                "WHERE orders.status = 'paid' AND refund.next_attempt_at <= %(now)s "
                "ORDER BY refund.next_attempt_at, refund.order_id LIMIT %(n)s",
                {"now": now, "n": limit},
            )
        return tuple(
            DueRefund(
                order_id=OrderId(row.order_id), state=row.state, attempts=row.attempts, requested_at=row.requested_at
            )
            for row in _due_rows.validate_python(rows)
        )

    async def mark_requested(self, order_id: OrderId, *, check_at: datetime) -> None:
        await self._reschedule(order_id, "requested", check_at)

    async def schedule_retry(self, order_id: OrderId, *, next_attempt_at: datetime) -> None:
        await self._reschedule(order_id, "queued", next_attempt_at)

    async def _reschedule(self, order_id: OrderId, state: LiteralString, next_attempt_at: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE refund_requests SET state = %(state)s, attempts = attempts + 1, next_attempt_at = %(at)s "
                "WHERE order_id = %(id)s AND state = 'queued'",
                {"id": order_id, "state": state, "at": next_attempt_at},
            )

    async def hand_over(self, order_id: OrderId, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            cursor = await connection.execute(
                "UPDATE refund_requests SET state = 'awaiting_couple', next_attempt_at = NULL "  # noqa: S608
                f"WHERE order_id = %(id)s AND state IN ('queued', 'requested') AND {_IS_PAID}",
                {"id": order_id},
            )
            if cursor.rowcount != 1:
                return False
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.REFUND_FAILED, at=at)
            return True

    async def set_closed(self, order_id: OrderId, *, closed_at: datetime | None) -> None:
        before, after = ("closed", "awaiting_couple") if closed_at is None else ("awaiting_couple", "closed")
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            _ = await connection.execute(
                "UPDATE refund_requests SET state = %(after)s, closed_at = %(at)s "  # noqa: S608
                f"WHERE order_id = %(id)s AND state = %(before)s AND {_IS_PAID}",
                {"id": order_id, "before": before, "after": after, "at": closed_at},
            )

    async def open_orders(self) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            return await fetch_orders(connection, _OPEN, {})

    async def finished_orders(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            return await fetch_orders(connection, _FINISHED, {"n": limit})
