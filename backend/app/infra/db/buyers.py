"""Quem já fechou a Mochila, tenha pago ou não. Só o casal vê."""

import re
from datetime import datetime
from typing import TYPE_CHECKING, Final
from uuid import UUID

from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import Buyer, BuyerCursor, BuyerId, BuyerStatusFilter, Order, OrderId, OrderStatus, UpdateBuyer
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from app.infra.db.database import Database
    from app.infra.db.rows import Connection, Param

_COLUMNS: Final = SQL(
    "id, email_normalized, full_name, phone, has_paid_order, orders_count, last_order_status, last_order_at, "
    "linked_family_id, created_at"
)
_NON_DIGITS: Final = re.compile(r"\D+")
# Um e-mail ou nome com número não é telefone: o "2" de joao2@ acharia todo mundo que tem 2 no número.
_PHONE_QUERY: Final = re.compile(r"[\d\s()+.-]+")


class _BuyerRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: UUID
    email_normalized: str
    full_name: str
    phone: str
    has_paid_order: bool
    orders_count: int
    last_order_status: OrderStatus
    last_order_at: datetime
    linked_family_id: UUID | None
    created_at: datetime

    def to_buyer(self) -> Buyer:
        return Buyer(
            id=BuyerId(self.id),
            email=self.email_normalized,
            full_name=self.full_name,
            phone=self.phone,
            has_paid_order=self.has_paid_order,
            orders_count=self.orders_count,
            last_order_status=self.last_order_status,
            last_order_at=self.last_order_at,
            linked_family_id=self.linked_family_id,
            created_at=self.created_at,
        )


_rows: TypeAdapter[list[_BuyerRow]] = TypeAdapter(list[_BuyerRow])


class PostgresBuyerRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def list_buyers(
        self,
        *,
        before: BuyerCursor | None,
        limit: int,
        query: str | None,
        status: BuyerStatusFilter | None,
    ) -> tuple[Buyer, ...]:
        clauses: list[SQL] = []
        params: dict[str, Param] = {"n": limit}
        if status is BuyerStatusFilter.PAID:
            clauses.append(SQL("has_paid_order = TRUE"))
        elif status is BuyerStatusFilter.UNPAID:
            clauses.append(SQL("has_paid_order = FALSE"))
        if before is not None:
            clauses.append(SQL("(last_order_at, id) < (%(before_at)s, %(before_id)s)"))
            params["before_at"] = before.last_order_at
            params["before_id"] = before.id
        if query:
            escaped = _escape_like(query)
            params["pattern"] = f"%{escaped}%"
            digits = _NON_DIGITS.sub("", query) if _PHONE_QUERY.fullmatch(query) else ""
            if digits:
                params["phone_pattern"] = f"%{digits}%"
                clauses.append(
                    SQL(
                        "(fold_text(full_name) LIKE fold_text(%(pattern)s) ESCAPE '\\' "
                        "OR email_normalized LIKE lower(%(pattern)s) ESCAPE '\\' "
                        "OR phone LIKE %(phone_pattern)s ESCAPE '\\')"
                    )
                )
            else:
                clauses.append(
                    SQL(
                        "(fold_text(full_name) LIKE fold_text(%(pattern)s) ESCAPE '\\' "
                        "OR email_normalized LIKE lower(%(pattern)s) ESCAPE '\\')"
                    )
                )
        where = SQL(" WHERE ") + SQL(" AND ").join(clauses) if clauses else SQL("")
        statement = (
            SQL("SELECT ")
            + _COLUMNS
            + SQL(" FROM buyers")
            + where
            + SQL(" ORDER BY last_order_at DESC, id DESC LIMIT %(n)s")
        )
        async with self._database.connection() as connection:
            rows = await fetch_all(connection, statement, params)
        return tuple(row.to_buyer() for row in _rows.validate_python(rows))

    async def update_buyer(self, buyer_id: BuyerId, changes: UpdateBuyer, *, at: datetime) -> Buyer | None:
        statement = (
            SQL("UPDATE buyers SET full_name = %(full_name)s, phone = %(phone)s, updated_at = %(at)s ")
            + SQL("WHERE id = %(id)s RETURNING ")
            + _COLUMNS
        )
        async with self._database.transaction() as connection:
            rows = await fetch_all(
                connection,
                statement,
                {"id": buyer_id, "full_name": changes.full_name, "phone": changes.phone, "at": at},
            )
        return _rows.validate_python(rows)[0].to_buyer() if rows else None

    async def delete_buyer(self, buyer_id: BuyerId) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute("DELETE FROM buyers WHERE id = %(id)s", {"id": buyer_id})
            return cursor.rowcount == 1


async def record_attempt(connection: Connection, buyer_id: BuyerId, order: Order, *, phone: str) -> None:
    """Roda na transação que grava o pedido novo. Repetição com a mesma chave não conta de novo."""
    if order.payer_email is None or order.payer_name is None:
        return
    _ = await connection.execute(
        "INSERT INTO buyers (id, email_normalized, full_name, phone, has_paid_order, last_order_status, "
        "last_order_at, created_at, updated_at) "
        "VALUES (%(id)s, lower(%(email)s), %(full_name)s, %(phone)s, %(paid)s, %(status)s, %(at)s, %(at)s, %(at)s) "
        "ON CONFLICT (email_normalized) DO UPDATE SET full_name = excluded.full_name, phone = excluded.phone, "
        "has_paid_order = buyers.has_paid_order OR excluded.has_paid_order, "
        "orders_count = buyers.orders_count + 1, last_order_status = excluded.last_order_status, "
        "last_order_at = excluded.last_order_at, updated_at = excluded.updated_at",
        {
            "id": buyer_id,
            "email": order.payer_email,
            "full_name": order.payer_name,
            "phone": phone,
            "paid": order.status is OrderStatus.PAID,
            "status": order.status.value,
            "at": order.created_at,
        },
    )


async def follow_order(connection: Connection, order_id: OrderId, *, at: datetime) -> None:
    """Leva ao comprador a situação nova do pedido, já travado por quem chama. Um pedido antigo não esconde o último."""
    _ = await connection.execute(
        "UPDATE buyers SET has_paid_order = buyers.has_paid_order OR orders.status = 'paid', "
        "last_order_status = CASE WHEN buyers.last_order_at <= orders.created_at THEN orders.status "
        "ELSE buyers.last_order_status END, updated_at = %(at)s "
        "FROM orders WHERE orders.id = %(id)s AND orders.payer_email IS NOT NULL "
        "AND buyers.email_normalized = lower(orders.payer_email)",
        {"id": order_id, "at": at},
    )


async def forget_buyer(connection: Connection, email: str) -> None:
    """Apaga o comprador quando sai o último pedido identificado daquele e-mail.

    Trava primeiro a linha do comprador para serializar anonimizações concorrentes do mesmo e-mail:
    em READ COMMITTED, quem entra por último enxerga todos os `payer_email = NULL` já confirmados.
    """
    _ = await connection.execute(
        "SELECT 1 FROM buyers WHERE email_normalized = lower(%(email)s) FOR UPDATE", {"email": email}
    )
    _ = await connection.execute(
        "DELETE FROM buyers WHERE email_normalized = lower(%(email)s) AND NOT EXISTS "
        "(SELECT 1 FROM orders WHERE lower(payer_email) = lower(%(email)s))",
        {"email": email},
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
