"""Pedidos no SQLite, incluindo a transação única de cada evento de pagamento."""

import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import UUID, uuid7

from app.domain.models import (
    Charge,
    ChargeState,
    EmailKind,
    InstallmentStatus,
    MuralEntryId,
    NewOrder,
    Order,
    OrderId,
    OrderInstallment,
    OrderStatus,
    OutboxId,
    PaymentEvent,
    PixAutoAuthStatus,
    Reservation,
    UnconfirmedOrder,
)
from app.domain.money import to_cents
from app.infra.db.outbox import insert_email
from app.infra.db.rows import CUSTOMER_IN_USE, fetch_all, fetch_orders, timestamp

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import aiosqlite

    from app.infra.db.database import Database


logger = logging.getLogger(__name__)

# Abas e navegadores em que um convidado repetiria o mesmo envio, com folga.
_MAX_TOKENS: Final = 10
_CLEAR_CODES: Final = (
    "pix_qr_code = NULL, pix_copy_paste = NULL, pix_expires_at = NULL, "
    "boleto_line = NULL, boleto_barcode = NULL, boleto_due_date = NULL"
)
# O código só serve a quem ainda vai pagar.
_WAITING: Final = "status = 'pending' AND anonymized_at IS NULL"
# O e-mail do boleto sai antes de qualquer pagamento, para um endereço que ninguém conferiu.
_BOLETO_EMAILS_PER_ADDRESS: Final = 3
_BOLETO_EMAIL_WINDOW: Final = timedelta(days=1)
_PIX_AUTO_CODE_LIFE: Final = timedelta(days=1)
# O código do cliente no gateway só sobrevive à anonimização enquanto ainda houver parcela a cobrar com ele.
_FORGET_CUSTOMERS: Final = (
    "UPDATE orders SET pix_auto_customer_id = NULL "  # noqa: S608
    f"WHERE pix_auto_customer_id IS NOT NULL AND anonymized_at IS NOT NULL AND NOT ({CUSTOMER_IN_USE})"
)
_CANCEL_SCHEDULED: Final = (
    "UPDATE order_installments SET status = 'cancelled' WHERE order_id = :id AND status = 'scheduled'"
)


class SqliteOrderRepository:
    """Quem tira o pedido da espera apaga o código Pix e o boleto, que não servem para mais nada."""

    def __init__(self, database: Database, *, boleto_emails_per_day: int) -> None:
        self._database: Database = database
        self._boleto_emails_per_day: int = boleto_emails_per_day

    async def reserve(self, new_order: NewOrder) -> Reservation:
        key = str(new_order.idempotency_key)
        async with self._database.transaction() as connection:
            existing = await fetch_all(
                connection, "SELECT id, fingerprint FROM orders WHERE idempotency_key = :key", {"key": key}
            )
            if existing:
                orders = await fetch_orders(connection, "WHERE id = :id", {"id": str(existing[0]["id"])})
                return Reservation(order=orders[0], fingerprint=str(existing[0]["fingerprint"]), created=False)
            await _insert_order(connection, new_order)
            await _insert_token(connection, new_order.order.id, new_order.token_hash)
        return Reservation(order=new_order.order, fingerprint=new_order.fingerprint, created=True)

    async def add_token(self, order_id: OrderId, token_hash: str) -> None:
        async with self._database.transaction() as connection:
            await _insert_token(connection, order_id, token_hash)

    async def token_hashes(self, order_id: OrderId) -> tuple[str, ...]:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection, "SELECT token_hash FROM order_tokens WHERE order_id = :id", {"id": str(order_id)}
            )
        return tuple(str(row["token_hash"]) for row in rows)

    async def get(self, order_id: OrderId) -> Order | None:
        async with self._database.read() as connection:
            orders = await fetch_orders(connection, "WHERE id = :id", {"id": str(order_id)})
        return orders[0] if orders else None

    async def get_by_key(self, idempotency_key: UUID) -> Order | None:
        async with self._database.read() as connection:
            orders = await fetch_orders(connection, "WHERE idempotency_key = :key", {"key": str(idempotency_key)})
        return orders[0] if orders else None

    async def idempotency_key(self, order_id: OrderId) -> UUID | None:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection, "SELECT idempotency_key FROM orders WHERE id = :id", {"id": str(order_id)}
            )
        return UUID(str(rows[0]["idempotency_key"])) if rows else None

    async def get_status(self, order_id: OrderId) -> OrderStatus | None:
        async with self._database.read() as connection:
            rows = await fetch_all(connection, "SELECT status FROM orders WHERE id = :id", {"id": str(order_id)})
        return OrderStatus(str(rows[0]["status"])) if rows else None

    async def claim_charge(self, order_id: OrderId) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE orders SET charge_state = 'in_flight', charge_attempted_at = :now "
                "WHERE id = :id AND charge_state = 'not_charged' AND status = 'pending'",
                {"id": str(order_id), "now": timestamp(datetime.now(UTC))},
            )
            return cursor.rowcount == 1

    async def save_charge(self, order_id: OrderId, charge: Charge) -> None:
        """Não mexe no status, nem do pedido nem da autorização: isso cabe aos avisos, que também tratam o que decorre.

        Se o pedido foi pago ou anonimizado nesse meio-tempo, guarda só os identificadores, que servem à conciliação.
        """
        pix_auto = charge.pix_automatic
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = 'created', gateway_payment_id = :payment_id, "  # noqa: S608
                "gateway_installment_id = :installment_id, "
                f"pix_qr_code = CASE WHEN {_WAITING} THEN :qr_code END, "
                f"pix_copy_paste = CASE WHEN {_WAITING} THEN :copy_paste END, "
                f"pix_expires_at = CASE WHEN {_WAITING} THEN :expires_at END, "
                f"boleto_line = CASE WHEN {_WAITING} THEN :boleto_line END, "
                f"boleto_barcode = CASE WHEN {_WAITING} THEN :boleto_barcode END, "
                f"boleto_due_date = CASE WHEN {_WAITING} THEN :boleto_due_date END, "
                "pix_auto_auth_id = coalesce(:pix_auto_auth_id, pix_auto_auth_id), "
                "pix_auto_conciliation_id = coalesce(:pix_auto_conciliation_id, pix_auto_conciliation_id), "
                "pix_auto_customer_id = coalesce(:pix_auto_customer_id, pix_auto_customer_id), "
                "pix_auto_start_date = coalesce(:pix_auto_start_date, pix_auto_start_date), "
                "pix_auto_finish_date = coalesce(:pix_auto_finish_date, pix_auto_finish_date) "
                "WHERE id = :id",
                {
                    "id": str(order_id),
                    "payment_id": charge.payment_id,
                    "installment_id": charge.installment_id,
                    "qr_code": charge.pix.qr_code_base64 if charge.pix else None,
                    "copy_paste": charge.pix.copy_paste if charge.pix else None,
                    "expires_at": timestamp(charge.pix.expires_at) if charge.pix else None,
                    "boleto_line": charge.boleto.digitable_line if charge.boleto else None,
                    "boleto_barcode": charge.boleto.barcode if charge.boleto else None,
                    "boleto_due_date": charge.boleto.due_date.isoformat() if charge.boleto else None,
                    "pix_auto_auth_id": pix_auto.authorization_id if pix_auto else None,
                    "pix_auto_conciliation_id": pix_auto.conciliation_id if pix_auto else None,
                    "pix_auto_customer_id": pix_auto.customer_id if pix_auto else None,
                    "pix_auto_start_date": pix_auto.start_date.isoformat() if pix_auto else None,
                    "pix_auto_finish_date": pix_auto.finish_date.isoformat() if pix_auto else None,
                },
            )
            _ = await connection.execute(_FORGET_CUSTOMERS)
            _ = await connection.executemany(
                "UPDATE order_cards SET payment_id = ?, installment_id = ? WHERE order_id = ? AND position = ?",
                [(card.payment_id, card.installment_id, str(order_id), card.position) for card in charge.cards],
            )
            await self._enqueue_boleto(connection, order_id, at=datetime.now(UTC))

    async def _enqueue_boleto(self, connection: aiosqlite.Connection, order_id: OrderId, *, at: datetime) -> None:
        """Acima do teto o boleto fica só na página do pedido: o envio é o mesmo de que os recibos dependem."""
        waiting = await fetch_all(
            connection,
            "SELECT (SELECT count(*) FROM email_outbox WHERE kind = 'boleto_issued' AND created_at > :since "
            "AND order_id <> :id) AS total, (SELECT count(*) FROM email_outbox JOIN orders AS other "
            "ON other.id = order_id WHERE kind = 'boleto_issued' AND email_outbox.created_at > :since "
            "AND order_id <> :id AND lower(other.payer_email) = lower(orders.payer_email)) AS same_address "
            "FROM orders WHERE id = :id AND boleto_line IS NOT NULL",
            {"id": str(order_id), "since": timestamp(at - _BOLETO_EMAIL_WINDOW)},
        )
        if not waiting:
            return
        total, same_address = int(str(waiting[0]["total"])), int(str(waiting[0]["same_address"]))
        if total >= self._boleto_emails_per_day or same_address >= _BOLETO_EMAILS_PER_ADDRESS:
            logger.warning("boleto_email_capped", extra={"order_id": str(order_id)})
            return
        await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.BOLETO_ISSUED, at=at)

    async def reserved_orders(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.read() as connection:
            return await fetch_orders(
                connection,
                "WHERE status = 'pending' AND method = 'two_cards' AND charge_state = 'created' "
                "ORDER BY created_at LIMIT :n",
                {"n": limit},
            )

    async def mark_undoing(self, order_id: OrderId) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET undoing_at = coalesce(undoing_at, :now) WHERE id = :id",
                {"id": str(order_id), "now": timestamp(datetime.now(UTC))},
            )

    async def set_charge_state(self, order_id: OrderId, state: ChargeState) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = :state WHERE id = :id", {"id": str(order_id), "state": state.value}
            )

    async def mark_declined(self, order_id: OrderId, *, email: EmailKind | None = None) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = 'not_charged', "  # noqa: S608
                f"status = CASE status WHEN 'pending' THEN 'declined' ELSE status END, {_CLEAR_CODES} WHERE id = :id",
                {"id": str(order_id)},
            )
            if email is not None:
                await insert_email(connection, OutboxId(uuid7()), order_id, email, at=datetime.now(UTC))

    async def unconfirmed_orders(self, *, attempted_before: datetime, limit: int) -> tuple[UnconfirmedOrder, ...]:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection,
                "SELECT id, idempotency_key FROM orders WHERE status = 'pending' AND charge_state <> 'created' "
                "AND coalesce(charge_attempted_at, created_at) < :before ORDER BY created_at LIMIT :n",
                {"before": timestamp(attempted_before), "n": limit},
            )
        return tuple(
            UnconfirmedOrder(id=OrderId(UUID(str(row["id"]))), idempotency_key=UUID(str(row["idempotency_key"])))
            for row in rows
        )

    async def delete_unpaid(self, *, created_before: datetime, limit: int) -> int:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "DELETE FROM orders WHERE id IN (SELECT id FROM orders WHERE status IN ('declined', 'expired') "
                "AND paid_at IS NULL AND created_at < :before ORDER BY created_at LIMIT :n)",
                {"before": timestamp(created_before), "n": limit},
            )
            return cursor.rowcount

    async def expire_unconfirmed(self, order_id: OrderId, *, attempted_before: datetime) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                f"UPDATE orders SET status = 'expired', {_CLEAR_CODES} "  # noqa: S608
                "WHERE id = :id AND status = 'pending' AND charge_state <> 'created' "
                "AND coalesce(charge_attempted_at, created_at) < :before",
                {"id": str(order_id), "before": timestamp(attempted_before)},
            )
            if cursor.rowcount != 1:
                return False
            _ = await connection.execute(
                "UPDATE orders SET pix_auto_status = 'expired' WHERE id = :id AND pix_auto_status = 'created'",
                {"id": str(order_id)},
            )
            _ = await connection.execute(_CANCEL_SCHEDULED, {"id": str(order_id)})
            return True

    async def due_pix_automatic_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        return await self._pending_installments(
            "WHERE o.method = 'pix_automatic' AND o.status = 'paid' AND o.pix_auto_status = 'active' "
            "AND o.pix_auto_auth_id IS NOT NULL AND o.pix_auto_customer_id IS NOT NULL AND i.status = 'scheduled' ",
            due_on_or_before=due_on_or_before,
            now=now,
            limit=limit,
        )

    async def unsettled_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        return await self._pending_installments(
            "WHERE o.status IN ('paid', 'refunded') AND i.number > 1 AND i.status = 'created' "
            "AND i.payment_id IS NOT NULL ",
            due_on_or_before=due_on_or_before,
            now=now,
            limit=limit,
        )

    async def _pending_installments(
        self, where: str, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        async with self._database.read() as connection:
            rows = await fetch_all(
                connection,
                "SELECT i.order_id, i.number FROM order_installments AS i JOIN orders AS o ON o.id = i.order_id "  # noqa: S608
                f"{where} AND i.due_date <= :cutoff AND (i.next_attempt_at IS NULL OR i.next_attempt_at <= :now) "
                "ORDER BY i.due_date, i.order_id, i.number LIMIT :n",
                {"cutoff": due_on_or_before.isoformat(), "now": timestamp(now), "n": limit},
            )
            if not rows:
                return ()
            unique_ids = list(dict.fromkeys(str(row["order_id"]) for row in rows))
            orders = await fetch_orders(
                connection, "WHERE id IN (SELECT value FROM json_each(:ids))", {"ids": json.dumps(unique_ids)}
            )
        by_id = {str(order.id): order for order in orders}
        pairs: list[tuple[Order, OrderInstallment]] = []
        for row in rows:
            order = by_id.get(str(row["order_id"]))
            number = int(str(row["number"]))
            if order is None or order.pix_automatic is None:
                continue
            inst = next((item for item in order.pix_automatic.installments if item.number == number), None)
            if inst is not None:
                pairs.append((order, inst))
        return tuple(pairs)

    async def mark_installment_created(self, order_id: OrderId, number: int, *, payment_id: str) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE order_installments "
                "SET status = CASE WHEN status = 'scheduled' THEN 'created' ELSE status END, "
                "payment_id = coalesce(payment_id, :payment_id), attempts = 0, next_attempt_at = NULL "
                "WHERE order_id = :id AND number = :number",
                {"id": str(order_id), "number": number, "payment_id": payment_id},
            )
            _ = await connection.execute(_FORGET_CUSTOMERS)

    async def postpone_installment(self, order_id: OrderId, number: int, *, next_attempt_at: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE order_installments SET attempts = attempts + 1, next_attempt_at = :at "
                "WHERE order_id = :id AND number = :number AND status IN ('scheduled', 'created')",
                {"id": str(order_id), "number": number, "at": timestamp(next_attempt_at)},
            )

    async def alert_stuck_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE order_installments SET stuck_alert_at = :at "
                "WHERE order_id = :id AND number = :number AND status = 'scheduled' AND stuck_alert_at IS NULL",
                {"id": str(order_id), "number": number, "at": timestamp(at)},
            )
            if cursor.rowcount != 1:
                return False
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_ALERT, at=at)
            return True

    async def refuse_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE order_installments SET status = 'refused' "
                "WHERE order_id = :id AND number = :number AND status = 'scheduled'",
                {"id": str(order_id), "number": number},
            )
            if cursor.rowcount != 1:
                return False
            _ = await connection.execute(_FORGET_CUSTOMERS)
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_ALERT, at=at)
            return True

    async def unsettled_authorizations(self, *, before: datetime, limit: int) -> tuple[Order, ...]:
        async with self._database.read() as connection:
            return await fetch_orders(
                connection,
                "WHERE method = 'pix_automatic' AND pix_auto_status = 'created' AND pix_auto_auth_id IS NOT NULL "
                "AND ((status = 'paid' AND paid_at < :before) OR (status = 'pending' AND pix_expires_at < :before) "
                # Sem o código, não se sabe o prazo dele, que nunca passa de um dia.
                "OR (status = 'pending' AND pix_expires_at IS NULL AND created_at < :day_before)) "
                # Sorteados: se o gateway não resolver alguns, eles não seguram a vez dos outros.
                "ORDER BY random() LIMIT :n",
                {"before": timestamp(before), "day_before": timestamp(before - _PIX_AUTO_CODE_LIFE), "n": limit},
            )

    async def refunded_with_live_authorization(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.read() as connection:
            return await fetch_orders(
                connection,
                "WHERE method = 'pix_automatic' AND status = 'refunded' AND pix_auto_auth_id IS NOT NULL "
                "AND pix_auto_status IN ('created', 'active') ORDER BY random() LIMIT :n",
                {"n": limit},
            )

    async def cancel_pix_automatic_order(self, order_id: OrderId, *, reason: str, at: datetime) -> Order | None:
        key = {"id": str(order_id)}
        async with self._database.transaction() as connection:
            found = await fetch_orders(connection, "WHERE id = :id", key)
            if not found:
                return None
            order = found[0]
            _ = await connection.execute(
                "UPDATE orders SET pix_auto_status = 'cancelled', "  # noqa: S608
                "pix_auto_cancellation_reason = coalesce(pix_auto_cancellation_reason, :reason), "
                "status = CASE status WHEN 'pending' THEN 'expired' ELSE status END, "
                f"{_CLEAR_CODES} WHERE id = :id",
                {"id": str(order_id), "reason": reason},
            )
            _ = await connection.execute(_CANCEL_SCHEDULED, key)
            _ = await connection.execute(_FORGET_CUSTOMERS)
            plan = order.pix_automatic
            has_unpaid = plan is not None and plan.paid_count < len(plan.installments)
            if order.status is OrderStatus.PAID and order.payer_email is not None and has_unpaid:
                await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_STOPPED, at=at)
            updated = await fetch_orders(connection, "WHERE id = :id", key)
        return updated[0] if updated else None

    @asynccontextmanager
    async def payment_event_transaction(self) -> AsyncGenerator[SqlitePaymentEventTransaction]:
        async with self._database.transaction() as connection:
            yield SqlitePaymentEventTransaction(connection)
            _ = await connection.execute(_FORGET_CUSTOMERS)


class SqlitePaymentEventTransaction:
    def __init__(self, connection: aiosqlite.Connection) -> None:
        self._connection: aiosqlite.Connection = connection

    async def record_event(self, event: PaymentEvent, *, received_at: datetime) -> bool:
        cursor = await self._connection.execute(
            "INSERT INTO webhook_events (event_id, type, payment_id, received_at) "
            "VALUES (:id, :type, :payment_id, :at) ON CONFLICT (event_id) DO NOTHING",
            {
                "id": event.event_id,
                "type": event.type,
                "payment_id": event.payment_id,
                "at": timestamp(received_at),
            },
        )
        return cursor.rowcount == 1

    async def find_order(self, event: PaymentEvent) -> Order | None:
        lookups = (
            ("WHERE id = :value", str(event.order_id) if event.order_id else None),
            ("WHERE pix_auto_auth_id = :value LIMIT 1", event.authorization_id),
            ("WHERE pix_auto_conciliation_id = :value LIMIT 1", event.conciliation_id),
            (
                "WHERE id IN (SELECT order_id FROM order_installments WHERE payment_id = :value) LIMIT 1",
                event.payment_id,
            ),
            ("WHERE gateway_payment_id = :value LIMIT 1", event.payment_id),
            ("WHERE gateway_installment_id = :value LIMIT 1", event.installment_id),
            (
                (
                    "WHERE pix_auto_customer_id = :value AND method = 'pix_automatic' AND status = 'pending' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                event.customer_id,
            ),
            (
                "WHERE pix_auto_customer_id = :value AND method = 'pix_automatic' ORDER BY created_at DESC LIMIT 1",
                event.customer_id,
            ),
        )
        for condition, value in lookups:
            if value is not None and (orders := await fetch_orders(self._connection, condition, {"value": value})):
                return orders[0]
        return None

    async def mark_card_returned(self, order_id: OrderId, position: int, *, at: datetime) -> bool:
        _ = await self._connection.execute(
            "UPDATE order_cards SET returned_at = coalesce(returned_at, :at) "
            "WHERE order_id = :id AND position = :position",
            {"id": str(order_id), "position": position, "at": timestamp(at)},
        )
        missing = await fetch_all(
            self._connection,
            "SELECT position FROM order_cards WHERE order_id = :id AND returned_at IS NULL",
            {"id": str(order_id)},
        )
        return not missing

    async def set_pix_automatic_status(
        self, order_id: OrderId, status: PixAutoAuthStatus, *, reason: str | None = None
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE orders SET pix_auto_status = :status, "
            "pix_auto_cancellation_reason = coalesce(:reason, pix_auto_cancellation_reason) WHERE id = :id",
            {"id": str(order_id), "status": status.value, "reason": reason},
        )

    async def link_authorization(
        self, order_id: OrderId, *, authorization_id: str, conciliation_id: str | None, customer_id: str | None
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE orders SET charge_state = 'created', gateway_payment_id = :auth_id, pix_auto_auth_id = :auth_id, "
            "pix_auto_conciliation_id = coalesce(:conciliation_id, pix_auto_conciliation_id), "
            "pix_auto_customer_id = coalesce(:customer_id, pix_auto_customer_id) WHERE id = :id",
            {
                "id": str(order_id),
                "auth_id": authorization_id,
                "conciliation_id": conciliation_id,
                "customer_id": customer_id,
            },
        )

    async def mark_installment_paid(
        self, order_id: OrderId, number: int, *, payment_id: str | None, at: datetime
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE order_installments SET status = 'paid', "
            "payment_id = coalesce(payment_id, :payment_id), "
            "paid_at = coalesce(paid_at, :at) "
            "WHERE order_id = :id AND number = :number",
            {"id": str(order_id), "number": number, "payment_id": payment_id, "at": timestamp(at)},
        )

    async def mark_installment_status(
        self,
        order_id: OrderId,
        number: int,
        status: InstallmentStatus,
        *,
        payment_id: str | None = None,
        instruction_id: str | None = None,
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE order_installments SET status = :status, payment_id = coalesce(payment_id, :payment_id), "
            "instruction_id = coalesce(:instruction_id, instruction_id) "
            "WHERE order_id = :id AND number = :number",
            {
                "id": str(order_id),
                "number": number,
                "status": status.value,
                "payment_id": payment_id,
                "instruction_id": instruction_id,
            },
        )

    async def mark_installment_returned(
        self, order_id: OrderId, number: int, *, payment_id: str | None, at: datetime
    ) -> bool:
        _ = await self._connection.execute(
            "UPDATE order_installments SET status = 'refunded', returned_at = coalesce(returned_at, :at), "
            "payment_id = coalesce(payment_id, :payment_id) WHERE order_id = :id AND number = :number",
            {"id": str(order_id), "number": number, "payment_id": payment_id, "at": timestamp(at)},
        )
        still_paid = await fetch_all(
            self._connection,
            "SELECT number FROM order_installments WHERE order_id = :id AND status = 'paid'",
            {"id": str(order_id)},
        )
        return not still_paid

    async def cancel_scheduled_installments(self, order_id: OrderId) -> None:
        _ = await self._connection.execute(_CANCEL_SCHEDULED, {"id": str(order_id)})

    async def reschedule_installments(self, order_id: OrderId) -> None:
        _ = await self._connection.execute(
            "UPDATE order_installments SET status = 'scheduled', attempts = 0, next_attempt_at = NULL, "
            "stuck_alert_at = NULL "
            "WHERE order_id = :id AND number > 1 AND status = 'cancelled' AND payment_id IS NULL",
            {"id": str(order_id)},
        )

    async def set_status(self, order_id: OrderId, status: OrderStatus, *, paid_at: datetime | None) -> None:
        _ = await self._connection.execute(
            f"UPDATE orders SET status = :status, paid_at = coalesce(:paid_at, paid_at), {_CLEAR_CODES} "  # noqa: S608
            "WHERE id = :id",
            {"id": str(order_id), "status": status.value, "paid_at": timestamp(paid_at) if paid_at else None},
        )

    async def publish_mural_entry(self, entry_id: MuralEntryId, order_id: OrderId, *, at: datetime) -> None:
        _ = await self._connection.execute(
            "INSERT INTO mural_entries (id, order_id, published_at) VALUES (:id, :order_id, :at) "
            "ON CONFLICT (order_id) DO NOTHING",
            {"id": str(entry_id), "order_id": str(order_id), "at": timestamp(at)},
        )

    async def remove_mural_entry(self, order_id: OrderId) -> None:
        _ = await self._connection.execute("DELETE FROM mural_entries WHERE order_id = :id", {"id": str(order_id)})

    async def enqueue_email(self, email_id: OutboxId, order_id: OrderId, kind: EmailKind, *, at: datetime) -> None:
        await insert_email(self._connection, email_id, order_id, kind, at=at)


async def _insert_order(connection: aiosqlite.Connection, new_order: NewOrder) -> None:
    order = new_order.order
    plan = order.pix_automatic
    _ = await connection.execute(
        "INSERT INTO orders (id, status, charge_state, nickname, message, immortal_tier, gifts_cents, immortal_cents, "
        "method, installments, payer_name, payer_email, idempotency_key, fingerprint, created_at, privacy_version, "
        "privacy_accepted_at, pix_auto_auth_id, pix_auto_status, pix_auto_conciliation_id, pix_auto_customer_id, "
        "pix_auto_cancellation_reason, pix_auto_start_date, pix_auto_finish_date, pix_auto_first_cents, "
        "pix_auto_installment_cents) VALUES (:id, :status, :charge_state, :nickname, :message, :immortal_tier, "
        ":gifts_cents, :immortal_cents, :method, :installments, :payer_name, :payer_email, :idempotency_key, "
        ":fingerprint, :created_at, :privacy_version, :privacy_accepted_at, :pix_auto_auth_id, :pix_auto_status, "
        ":pix_auto_conciliation_id, :pix_auto_customer_id, :pix_auto_cancellation_reason, :pix_auto_start_date, "
        ":pix_auto_finish_date, :pix_auto_first_cents, :pix_auto_installment_cents)",
        {
            "id": str(order.id),
            "status": order.status.value,
            "charge_state": order.charge_state.value,
            "nickname": order.nickname,
            "message": order.message,
            "immortal_tier": order.immortal_tier.value,
            "gifts_cents": to_cents(order.gifts_total),
            "immortal_cents": to_cents(order.immortal_total),
            "method": order.method.value,
            "installments": order.installments,
            "payer_name": order.payer_name,
            "payer_email": order.payer_email,
            "idempotency_key": str(new_order.idempotency_key),
            "fingerprint": new_order.fingerprint,
            "created_at": timestamp(order.created_at),
            "privacy_version": order.privacy_version,
            "privacy_accepted_at": timestamp(order.privacy_accepted_at) if order.privacy_accepted_at else None,
            "pix_auto_auth_id": plan.authorization_id if plan else None,
            "pix_auto_status": plan.status.value if plan else None,
            "pix_auto_conciliation_id": plan.conciliation_id if plan else None,
            "pix_auto_customer_id": plan.customer_id if plan else None,
            "pix_auto_cancellation_reason": plan.cancellation_reason if plan else None,
            "pix_auto_start_date": plan.start_date.isoformat() if plan else None,
            "pix_auto_finish_date": plan.finish_date.isoformat() if plan else None,
            "pix_auto_first_cents": to_cents(plan.first_amount) if plan else None,
            "pix_auto_installment_cents": to_cents(plan.installment_amount) if plan else None,
        },
    )
    _ = await connection.executemany(
        "INSERT INTO order_lines (order_id, position, item_id, item_name, amount_cents, price_cents) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [
            (str(order.id), position, line.item_id, line.name, to_cents(line.amount), to_cents(line.price))
            for position, line in enumerate(order.lines)
        ],
    )
    _ = await connection.executemany(
        "INSERT INTO order_cards (order_id, position, amount_cents, installments) VALUES (?, ?, ?, ?)",
        [(str(order.id), card.position, to_cents(card.amount), card.installments) for card in order.cards],
    )
    if plan is not None:
        _ = await connection.executemany(
            "INSERT INTO order_installments (order_id, number, amount_cents, due_date, status) VALUES (?, ?, ?, ?, ?)",
            [
                (str(order.id), inst.number, to_cents(inst.amount), inst.due_date.isoformat(), inst.status.value)
                for inst in plan.installments
            ],
        )


async def _insert_token(connection: aiosqlite.Connection, order_id: OrderId, token_hash: str) -> None:
    """Um pedido anonimizado não volta a ter credencial de acompanhamento.

    Cada repetição do envio cria uma, e toda consulta ao pedido lê todas: só as mais novas ficam.
    """
    _ = await connection.execute(
        "INSERT INTO order_tokens (token_hash, order_id, created_at) "
        "SELECT :hash, id, :at FROM orders WHERE id = :order_id AND anonymized_at IS NULL",
        {"hash": token_hash, "order_id": str(order_id), "at": timestamp(datetime.now(UTC))},
    )
    _ = await connection.execute(
        "DELETE FROM order_tokens WHERE order_id = :order_id AND token_hash <> :hash AND token_hash NOT IN ("
        "SELECT token_hash FROM order_tokens WHERE order_id = :order_id AND token_hash <> :hash "
        "ORDER BY created_at DESC LIMIT :others)",
        {"hash": token_hash, "order_id": str(order_id), "others": _MAX_TOKENS - 1},
    )
