from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import EmailKind, OrderId, OutboxEmail, OutboxId
from app.infra.db.rows import fetch_all, timestamp

if TYPE_CHECKING:
    import aiosqlite

    from app.infra.db.database import Database


class _OutboxRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    order_id: UUID
    kind: EmailKind
    attempts: int
    created_at: datetime


_rows: TypeAdapter[list[_OutboxRow]] = TypeAdapter(list[_OutboxRow])

_ONCE: Final = "ON CONFLICT (order_id, kind) DO NOTHING"
# O id novo é o que faz o serviço de e-mail aceitar o segundo aviso, em vez de tomá-lo por repetição do primeiro.
_AGAIN: Final = (
    "ON CONFLICT (order_id, kind) DO UPDATE SET id = excluded.id, status = 'pending', attempts = 0, "
    "next_attempt_at = excluded.next_attempt_at, created_at = excluded.created_at, sent_at = NULL"
)
# Um pedido pode ter mais de um problema: a segunda parcela recusada precisa avisar tanto quanto a primeira.
_REPEATABLE: Final = frozenset({EmailKind.PIX_AUTO_ALERT})


async def insert_email(
    connection: aiosqlite.Connection, email_id: OutboxId, order_id: OrderId, kind: EmailKind, *, at: datetime
) -> None:
    """Roda na transação de quem chama. Cada pedido tem um e-mail de cada tipo, e só o alerta ao casal se repete."""
    _ = await connection.execute(
        "INSERT INTO email_outbox (id, order_id, kind, next_attempt_at, created_at) "  # noqa: S608
        f"VALUES (:id, :order_id, :kind, :at, :at) {_AGAIN if kind in _REPEATABLE else _ONCE}",
        {"id": str(email_id), "order_id": str(order_id), "kind": kind.value, "at": timestamp(at)},
    )


class SqliteEmailOutbox:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def due_emails(self, *, now: datetime, limit: int) -> tuple[OutboxEmail, ...]:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection,
                "SELECT id, order_id, kind, attempts, created_at FROM email_outbox "
                # O boleto por último: ele também está na página do pedido, e o recibo não.
                "WHERE status = 'pending' AND next_attempt_at <= :now "
                "ORDER BY kind = 'boleto_issued', next_attempt_at, id LIMIT :n",
                {"now": timestamp(now), "n": limit},
            )
        return tuple(
            OutboxEmail(
                id=OutboxId(row.id),
                order_id=OrderId(row.order_id),
                kind=row.kind,
                attempts=row.attempts,
                created_at=row.created_at,
            )
            for row in _rows.validate_python(rows)
        )

    async def is_pending(self, email_id: OutboxId) -> bool:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection,
                "SELECT 1 FROM email_outbox WHERE id = :id AND status = 'pending'",
                {"id": str(email_id)},
            )
        return bool(rows)

    async def mark_sent(self, email_id: OutboxId, *, at: datetime) -> None:
        await self._update("status = 'sent', attempts = attempts + 1, sent_at = :at", email_id, at=timestamp(at))

    async def schedule_retry(self, email_id: OutboxId, *, next_attempt_at: datetime) -> None:
        await self._update("attempts = attempts + 1, next_attempt_at = :at", email_id, at=timestamp(next_attempt_at))

    async def mark_failed(self, email_id: OutboxId) -> None:
        await self._update("status = 'failed', attempts = attempts + 1", email_id)

    async def _update(self, assignments: str, email_id: OutboxId, **params: str) -> None:
        # `assignments` é sempre um trecho fixo deste módulo.
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                f"UPDATE email_outbox SET {assignments} WHERE id = :id",  # noqa: S608
                {"id": str(email_id), **params},
            )
