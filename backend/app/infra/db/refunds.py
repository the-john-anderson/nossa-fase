"""Pedidos de devolução no SQLite. Só um pedido pago tem devolução em aberto."""

from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID, uuid7

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import DueRefund, EmailKind, Order, OrderId, OutboxId, RefundRequest, RefundState
from app.infra.db.outbox import insert_email
from app.infra.db.rows import fetch_all, fetch_orders, timestamp

if TYPE_CHECKING:
    from app.infra.db.database import Database

_OPEN: Final = (
    "WHERE status = 'paid' AND id IN (SELECT order_id FROM refund_requests WHERE state <> 'closed') "
    "ORDER BY (SELECT requested_at FROM refund_requests WHERE order_id = orders.id), id"
)
_FINISHED: Final = (
    "WHERE id IN (SELECT order_id FROM refund_requests WHERE state = 'closed' OR orders.status = 'refunded') "
    "ORDER BY (SELECT requested_at FROM refund_requests WHERE order_id = orders.id) DESC, id DESC LIMIT :n"
)


class _DueRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: UUID
    state: RefundState
    attempts: int
    requested_at: datetime


_due_rows: TypeAdapter[list[_DueRow]] = TypeAdapter(list[_DueRow])


class SqliteRefundRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def open(self, order_id: OrderId, request: RefundRequest) -> bool:
        at = timestamp(request.requested_at)
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "INSERT INTO refund_requests (order_id, state, reason, comment, requested_at, next_attempt_at) "
                "SELECT id, :state, :reason, :comment, :at, :next FROM orders "
                "WHERE id = :id AND status = 'paid' AND anonymized_at IS NULL ON CONFLICT (order_id) DO NOTHING",
                {
                    "id": str(order_id),
                    "state": request.state.value,
                    "reason": request.reason.value if request.reason else None,
                    "comment": request.comment,
                    "at": at,
                    "next": at if request.state is RefundState.QUEUED else None,
                },
            )
            if cursor.rowcount != 1:
                return False
            for kind in (EmailKind.REFUND_ALERT, EmailKind.REFUND_RECEIVED):
                await insert_email(connection, OutboxId(uuid7()), order_id, kind, at=request.requested_at)
            return True

    async def due(self, *, now: datetime, limit: int) -> tuple[DueRefund, ...]:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection,
                "SELECT r.order_id, r.state, r.attempts, r.requested_at FROM refund_requests AS r "
                "JOIN orders AS o ON o.id = r.order_id WHERE o.status = 'paid' AND r.next_attempt_at <= :now "
                "ORDER BY r.next_attempt_at, r.order_id LIMIT :n",
                {"now": timestamp(now), "n": limit},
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

    async def _reschedule(self, order_id: OrderId, state: str, next_attempt_at: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE refund_requests SET state = :state, attempts = attempts + 1, next_attempt_at = :at "
                "WHERE order_id = :id AND state = 'queued'",
                {"id": str(order_id), "state": state, "at": timestamp(next_attempt_at)},
            )

    async def hand_over(self, order_id: OrderId, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE refund_requests SET state = 'awaiting_couple', next_attempt_at = NULL "
                "WHERE order_id = :id AND state IN ('queued', 'requested') "
                "AND (SELECT status FROM orders WHERE id = :id) = 'paid'",
                {"id": str(order_id)},
            )
            if cursor.rowcount != 1:
                return False
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.REFUND_FAILED, at=at)
            return True

    async def set_closed(self, order_id: OrderId, *, closed_at: datetime | None) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE refund_requests SET state = CASE WHEN :at IS NULL THEN 'awaiting_couple' ELSE 'closed' END, "
                "closed_at = :at WHERE order_id = :id "
                "AND state = CASE WHEN :at IS NULL THEN 'closed' ELSE 'awaiting_couple' END "
                "AND (SELECT status FROM orders WHERE id = :id) = 'paid'",
                {"id": str(order_id), "at": timestamp(closed_at) if closed_at else None},
            )

    async def open_orders(self) -> tuple[Order, ...]:
        async with self._database.read() as connection:
            return await fetch_orders(connection, _OPEN, {})

    async def finished_orders(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.read() as connection:
            return await fetch_orders(connection, _FINISHED, {"n": limit})
