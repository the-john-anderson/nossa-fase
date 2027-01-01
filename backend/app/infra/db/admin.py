from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import ItemTotal, Order, SalesSummary
from app.domain.money import from_cents
from app.infra.db.buyers import forget_buyer
from app.infra.db.order_rules import forget_customer
from app.infra.db.rows import fetch_all, fetch_orders

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from app.domain.models import OrderId
    from app.infra.db.database import Database

# O recado no mural, a credencial do convidado, os e-mails na fila e o motivo da devolução somem com os dados do pedido.
_PERSONAL_ROWS: Final = (
    "DELETE FROM mural_entries WHERE order_id = %(id)s",
    "DELETE FROM order_tokens WHERE order_id = %(id)s",
    "DELETE FROM email_outbox WHERE order_id = %(id)s",
    # A linha fica: um estorno em andamento não pode ser esquecido.
    "UPDATE refund_requests SET reason = NULL, comment = NULL WHERE order_id = %(id)s",
)


class _TotalsRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    gifts_cents: int
    immortal_cents: int
    received_cents: int
    paid_orders: int
    pending_orders: int
    refunded_orders: int
    open_refunds: int


class _ItemRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str
    item_name: str
    total_cents: int
    contributions: int


_items: TypeAdapter[list[_ItemRow]] = TypeAdapter(list[_ItemRow])


class PostgresAdminRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def summary(self) -> SalesSummary:
        async with self._database.connection() as connection:
            totals_rows = await fetch_all(
                connection,
                "SELECT coalesce(sum(gifts_cents) FILTER (WHERE status = 'paid'), 0) AS gifts_cents, "
                "coalesce(sum(immortal_cents) FILTER (WHERE status = 'paid'), 0) AS immortal_cents, "
                "coalesce(sum(gifts_cents + immortal_cents) "
                "FILTER (WHERE status = 'paid' AND method <> 'pix_automatic'), 0) "
                # Também a parcela debitada depois da devolução: esse dinheiro está com o casal.
                "+ coalesce((SELECT sum(amount_cents) FROM pix_automatic_installments WHERE status = 'paid'), 0) "
                "AS received_cents, "
                "count(*) FILTER (WHERE status = 'paid') AS paid_orders, "
                "count(*) FILTER (WHERE status = 'pending') AS pending_orders, "
                "count(*) FILTER (WHERE status = 'refunded') AS refunded_orders, "
                "(SELECT count(*) FROM refund_requests AS refund JOIN orders AS refundable "
                "ON refundable.id = refund.order_id "
                "WHERE refundable.status = 'paid' AND refund.state = 'awaiting_couple') AS open_refunds FROM orders",
                {},
            )
            item_rows = await fetch_all(
                connection,
                "SELECT line.item_id, max(line.item_name) AS item_name, sum(line.amount_cents) AS total_cents, "
                "count(*) AS contributions FROM order_lines AS line JOIN orders ON orders.id = line.order_id "
                "WHERE orders.status = 'paid' GROUP BY line.item_id ORDER BY total_cents DESC, line.item_id",
                {},
            )
        totals = _TotalsRow.model_validate(totals_rows[0])
        return SalesSummary(
            paid_total=from_cents(totals.gifts_cents + totals.immortal_cents),
            received_total=from_cents(totals.received_cents),
            gifts_total=from_cents(totals.gifts_cents),
            immortal_total=from_cents(totals.immortal_cents),
            paid_orders=totals.paid_orders,
            pending_orders=totals.pending_orders,
            refunded_orders=totals.refunded_orders,
            open_refunds=totals.open_refunds,
            items=tuple(
                ItemTotal(
                    item_id=row.item_id,
                    name=row.item_name,
                    total=from_cents(row.total_cents),
                    contributions=row.contributions,
                )
                for row in _items.validate_python(item_rows)
            ),
        )

    async def list_orders(self, *, before: UUID | None, limit: int) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            if before is None:
                return await fetch_orders(connection, "ORDER BY id DESC LIMIT %(n)s", {"n": limit})
            return await fetch_orders(
                connection, "WHERE id < %(before)s ORDER BY id DESC LIMIT %(n)s", {"before": before, "n": limit}
            )

    async def anonymize_order(self, order_id: OrderId, *, at: datetime) -> Order | None:
        key = {"id": order_id}
        async with self._database.transaction() as connection:
            found = await fetch_all(connection, "SELECT payer_email FROM orders WHERE id = %(id)s FOR UPDATE", key)
            cursor = await connection.execute(
                "UPDATE orders SET payer_name = NULL, payer_email = NULL, nickname = NULL, message = NULL, "
                "frame_name = NULL, fingerprint = '', "
                "pix_qr_code = NULL, pix_copy_paste = NULL, pix_expires_at = NULL, "
                "boleto_line = NULL, boleto_barcode = NULL, boleto_due_date = NULL, anonymized_at = %(at)s "
                "WHERE id = %(id)s AND status <> 'pending' AND anonymized_at IS NULL",
                {**key, "at": at},
            )
            # Só na primeira vez: um pagamento posterior põe na fila o aviso ao casal, que não tem dado do convidado.
            if cursor.rowcount == 1:
                await forget_customer(connection, order_id)
                for statement in _PERSONAL_ROWS:
                    _ = await connection.execute(statement, key)
                if found and isinstance(email := found[0]["payer_email"], str):
                    await forget_buyer(connection, email)
            orders = await fetch_orders(connection, "WHERE id = %(id)s", key)
        return orders[0] if orders else None
