"""Pedidos no PostgreSQL, incluindo a transação única de cada evento de pagamento."""

import logging
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Final, LiteralString
from uuid import UUID, uuid7

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.domain.models import (
    BuyerId,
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
    PixAutomaticCharge,
    PixAutomaticPlan,
    Reservation,
    UnconfirmedOrder,
)
from app.domain.money import to_cents
from app.infra.db.buyers import follow_order, record_attempt
from app.infra.db.order_rules import forget_customer, lock_order
from app.infra.db.outbox import insert_email
from app.infra.db.rows import fetch_all, fetch_orders

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from app.infra.db.database import Database
    from app.infra.db.rows import Connection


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
# "boleto" em ASCII. O teto é do site inteiro: sem esta trava, dois pedidos ao mesmo tempo contariam a mesma vaga.
_BOLETO_CAP_LOCK: Final = 0x626F6C65746F
_PIX_AUTO_CODE_LIFE: Final = timedelta(days=1)
_CANCEL_SCHEDULED: Final = (
    "UPDATE pix_automatic_installments SET status = 'cancelled' WHERE order_id = %(id)s AND status = 'scheduled'"
)
_JOIN_PLAN: Final = "JOIN pix_automatic_plans AS plan ON plan.order_id = orders.id "
_OF_CUSTOMER: Final = f"{_JOIN_PLAN}WHERE plan.customer_id = %(value)s "
_NEWEST: Final = "ORDER BY orders.created_at DESC LIMIT 1 FOR UPDATE OF orders"
_PAID_WITH: Final = "SELECT order_id FROM pix_automatic_installments WHERE payment_id = %(value)s"


class _UnconfirmedRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    idempotency_key: UUID


class _InstallmentKey(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: UUID
    number: int


_unconfirmed: TypeAdapter[list[_UnconfirmedRow]] = TypeAdapter(list[_UnconfirmedRow])
_installment_keys: TypeAdapter[list[_InstallmentKey]] = TypeAdapter(list[_InstallmentKey])


class PostgresOrderRepository:
    """Quem tira o pedido da espera apaga o código Pix e o boleto, que não servem para mais nada."""

    def __init__(self, database: Database, *, boleto_emails_per_day: int) -> None:
        self._database: Database = database
        self._boleto_emails_per_day: int = boleto_emails_per_day

    async def reserve(self, new_order: NewOrder) -> Reservation:
        key = {"key": new_order.idempotency_key}
        async with self._database.transaction() as connection:
            if await _insert_order(connection, new_order):
                await _insert_token(connection, new_order.order.id, new_order.token_hash)
                await record_attempt(connection, BuyerId(uuid7()), new_order.order, phone=new_order.payer_phone)
                return Reservation(order=new_order.order, fingerprint=new_order.fingerprint, created=True)
            # A chave já tem dono. Se era um envio simultâneo, o INSERT só voltou depois de ele terminar de gravar.
            (existing,) = await fetch_all(
                connection, "SELECT fingerprint FROM orders WHERE idempotency_key = %(key)s", key
            )
            (order,) = await fetch_orders(connection, "WHERE idempotency_key = %(key)s", key)
        return Reservation(order=order, fingerprint=str(existing["fingerprint"]), created=False)

    async def add_token(self, order_id: OrderId, token_hash: str) -> None:
        async with self._database.transaction() as connection:
            await _insert_token(connection, order_id, token_hash)

    async def token_hashes(self, order_id: OrderId) -> tuple[str, ...]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection, "SELECT token_hash FROM order_tokens WHERE order_id = %(id)s", {"id": order_id}
            )
        return tuple(str(row["token_hash"]) for row in rows)

    async def get(self, order_id: OrderId) -> Order | None:
        async with self._database.connection() as connection:
            orders = await fetch_orders(connection, "WHERE id = %(id)s", {"id": order_id})
        return orders[0] if orders else None

    async def get_by_key(self, idempotency_key: UUID) -> Order | None:
        async with self._database.connection() as connection:
            orders = await fetch_orders(connection, "WHERE idempotency_key = %(key)s", {"key": idempotency_key})
        return orders[0] if orders else None

    async def idempotency_key(self, order_id: OrderId) -> UUID | None:
        async with self._database.connection() as connection:
            rows = await fetch_all(connection, "SELECT idempotency_key FROM orders WHERE id = %(id)s", {"id": order_id})
        return UUID(str(rows[0]["idempotency_key"])) if rows else None

    async def get_status(self, order_id: OrderId) -> OrderStatus | None:
        async with self._database.connection() as connection:
            rows = await fetch_all(connection, "SELECT status FROM orders WHERE id = %(id)s", {"id": order_id})
        return OrderStatus(str(rows[0]["status"])) if rows else None

    async def claim_charge(self, order_id: OrderId) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                "UPDATE orders SET charge_state = 'in_flight', charge_attempted_at = %(now)s "
                "WHERE id = %(id)s AND charge_state = 'not_charged' AND status = 'pending'",
                {"id": order_id, "now": datetime.now(UTC)},
            )
            return cursor.rowcount == 1

    async def save_charge(self, order_id: OrderId, charge: Charge) -> None:
        """Não mexe no status, nem do pedido nem da autorização: isso cabe aos avisos, que também tratam o que decorre.

        Se o pedido foi pago ou anonimizado nesse meio-tempo, guarda só os identificadores, que servem à conciliação.
        """
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = 'created', gateway_payment_id = %(payment_id)s, "  # noqa: S608
                "gateway_installment_id = %(installment_id)s, "
                f"pix_qr_code = CASE WHEN {_WAITING} THEN %(qr_code)s END, "
                f"pix_copy_paste = CASE WHEN {_WAITING} THEN %(copy_paste)s END, "
                f"pix_expires_at = CASE WHEN {_WAITING} THEN %(expires_at)s::timestamptz END, "
                f"boleto_line = CASE WHEN {_WAITING} THEN %(boleto_line)s END, "
                f"boleto_barcode = CASE WHEN {_WAITING} THEN %(boleto_barcode)s END, "
                f"boleto_due_date = CASE WHEN {_WAITING} THEN %(boleto_due_date)s::date END "
                "WHERE id = %(id)s",
                {
                    "id": order_id,
                    "payment_id": charge.payment_id,
                    "installment_id": charge.installment_id,
                    "qr_code": charge.pix.qr_code_base64 if charge.pix else None,
                    "copy_paste": charge.pix.copy_paste if charge.pix else None,
                    "expires_at": charge.pix.expires_at if charge.pix else None,
                    "boleto_line": charge.boleto.digitable_line if charge.boleto else None,
                    "boleto_barcode": charge.boleto.barcode if charge.boleto else None,
                    "boleto_due_date": charge.boleto.due_date if charge.boleto else None,
                },
            )
            if charge.pix_automatic is not None:
                await _save_authorization(connection, order_id, charge.pix_automatic)
                await forget_customer(connection, order_id)
            async with connection.cursor() as cursor:
                await cursor.executemany(
                    "UPDATE order_cards SET payment_id = %(payment_id)s, installment_id = %(installment_id)s "
                    "WHERE order_id = %(id)s AND position = %(position)s",
                    [
                        {
                            "id": order_id,
                            "position": card.position,
                            "payment_id": card.payment_id,
                            "installment_id": card.installment_id,
                        }
                        for card in charge.cards
                    ],
                )
            if charge.boleto is not None:
                await self._enqueue_boleto(connection, order_id, at=datetime.now(UTC))

    async def _enqueue_boleto(self, connection: Connection, order_id: OrderId, *, at: datetime) -> None:
        """Acima do teto o boleto fica só na página do pedido: o envio é o mesmo de que os recibos dependem."""
        _ = await connection.execute("SELECT pg_advisory_xact_lock(%(key)s)", {"key": _BOLETO_CAP_LOCK})
        waiting = await fetch_all(
            connection,
            "SELECT (SELECT count(*) FROM email_outbox WHERE kind = 'boleto_issued' AND created_at > %(since)s "
            "AND order_id <> %(id)s) AS total, (SELECT count(*) FROM email_outbox JOIN orders AS other "
            "ON other.id = order_id WHERE kind = 'boleto_issued' AND email_outbox.created_at > %(since)s "
            "AND order_id <> %(id)s AND lower(other.payer_email) = lower(orders.payer_email)) AS same_address "
            "FROM orders WHERE id = %(id)s AND boleto_line IS NOT NULL",
            {"id": order_id, "since": at - _BOLETO_EMAIL_WINDOW},
        )
        if not waiting:
            return
        total, same_address = int(str(waiting[0]["total"])), int(str(waiting[0]["same_address"]))
        if total >= self._boleto_emails_per_day or same_address >= _BOLETO_EMAILS_PER_ADDRESS:
            logger.warning("boleto_email_capped", extra={"order_id": str(order_id)})
            return
        await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.BOLETO_ISSUED, at=at)

    async def reserved_orders(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            return await fetch_orders(
                connection,
                "WHERE status = 'pending' AND method = 'two_cards' AND charge_state = 'created' "
                "ORDER BY created_at LIMIT %(n)s",
                {"n": limit},
            )

    async def mark_undoing(self, order_id: OrderId) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET undoing_at = coalesce(undoing_at, %(now)s) WHERE id = %(id)s",
                {"id": order_id, "now": datetime.now(UTC)},
            )

    async def set_charge_state(self, order_id: OrderId, state: ChargeState) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = %(state)s WHERE id = %(id)s", {"id": order_id, "state": state.value}
            )

    async def mark_declined(self, order_id: OrderId, *, email: EmailKind | None = None) -> None:
        now = datetime.now(UTC)
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE orders SET charge_state = 'not_charged', "  # noqa: S608
                f"status = CASE status WHEN 'pending' THEN 'declined' ELSE status END, {_CLEAR_CODES} "
                "WHERE id = %(id)s",
                {"id": order_id},
            )
            await follow_order(connection, order_id, at=now)
            if email is not None:
                await insert_email(connection, OutboxId(uuid7()), order_id, email, at=now)

    async def unconfirmed_orders(self, *, attempted_before: datetime, limit: int) -> tuple[UnconfirmedOrder, ...]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                "SELECT id, idempotency_key FROM orders WHERE status = 'pending' AND charge_state <> 'created' "
                "AND coalesce(charge_attempted_at, created_at) < %(before)s ORDER BY created_at LIMIT %(n)s",
                {"before": attempted_before, "n": limit},
            )
        return tuple(
            UnconfirmedOrder(id=OrderId(row.id), idempotency_key=row.idempotency_key)
            for row in _unconfirmed.validate_python(rows)
        )

    async def delete_unpaid(self, *, created_before: datetime, limit: int) -> int:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                # A trava confere o pedido de novo: um pagamento atrasado que chegue agora tira o pedido da lista. O
                # que já está em uso fica para a próxima ronda.
                "WITH forgotten AS MATERIALIZED (SELECT id FROM orders WHERE status IN ('declined', 'expired') "
                "AND paid_at IS NULL AND created_at < %(before)s ORDER BY created_at LIMIT %(n)s "
                "FOR UPDATE SKIP LOCKED) DELETE FROM orders USING forgotten WHERE orders.id = forgotten.id",
                {"before": created_before, "n": limit},
            )
            return cursor.rowcount

    async def expire_unconfirmed(self, order_id: OrderId, *, attempted_before: datetime) -> bool:
        async with self._database.transaction() as connection:
            cursor = await connection.execute(
                f"UPDATE orders SET status = 'expired', {_CLEAR_CODES} "  # noqa: S608
                "WHERE id = %(id)s AND status = 'pending' AND charge_state <> 'created' "
                "AND coalesce(charge_attempted_at, created_at) < %(before)s",
                {"id": order_id, "before": attempted_before},
            )
            if cursor.rowcount != 1:
                return False
            _ = await connection.execute(
                "UPDATE pix_automatic_plans SET status = 'expired' WHERE order_id = %(id)s AND status = 'created'",
                {"id": order_id},
            )
            _ = await connection.execute(_CANCEL_SCHEDULED, {"id": order_id})
            await follow_order(connection, order_id, at=datetime.now(UTC))
            return True

    async def due_pix_automatic_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        return await self._pending_installments(
            "WHERE orders.status = 'paid' AND plan.status = 'active' AND plan.authorization_id IS NOT NULL "
            "AND plan.customer_id IS NOT NULL AND installment.status = 'scheduled' ",
            due_on_or_before=due_on_or_before,
            now=now,
            limit=limit,
        )

    async def unsettled_installments(
        self, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        return await self._pending_installments(
            "WHERE orders.status IN ('paid', 'refunded') AND installment.number > 1 "
            "AND installment.status = 'created' AND installment.payment_id IS NOT NULL ",
            due_on_or_before=due_on_or_before,
            now=now,
            limit=limit,
        )

    async def _pending_installments(
        self, where: LiteralString, *, due_on_or_before: date, now: datetime, limit: int
    ) -> tuple[tuple[Order, OrderInstallment], ...]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                "SELECT installment.order_id, installment.number FROM pix_automatic_installments AS installment "  # noqa: S608
                "JOIN pix_automatic_plans AS plan ON plan.order_id = installment.order_id "
                f"JOIN orders ON orders.id = installment.order_id {where}"
                "AND installment.due_date <= %(cutoff)s "
                "AND (installment.next_attempt_at IS NULL OR installment.next_attempt_at <= %(now)s) "
                "ORDER BY installment.due_date, installment.order_id, installment.number LIMIT %(n)s",
                {"cutoff": due_on_or_before, "now": now, "n": limit},
            )
            keys = _installment_keys.validate_python(rows)
            orders = await fetch_orders(
                connection, "WHERE id = ANY(%(ids)s)", {"ids": list({key.order_id for key in keys})}
            )
        # As duas leituras veem o mesmo instante do banco, então toda parcela achada tem o seu pedido.
        by_key = {
            (order.id, installment.number): (order, installment)
            for order in orders
            for installment in (order.pix_automatic.installments if order.pix_automatic else ())
        }
        return tuple(by_key[OrderId(key.order_id), key.number] for key in keys)

    async def mark_installment_created(self, order_id: OrderId, number: int, *, payment_id: str) -> None:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            _ = await connection.execute(
                "UPDATE pix_automatic_installments "
                "SET status = CASE WHEN status = 'scheduled' THEN 'created' ELSE status END, "
                "payment_id = coalesce(payment_id, %(payment_id)s), attempts = 0, next_attempt_at = NULL "
                "WHERE order_id = %(id)s AND number = %(number)s",
                {"id": order_id, "number": number, "payment_id": payment_id},
            )
            await forget_customer(connection, order_id)

    async def postpone_installment(self, order_id: OrderId, number: int, *, next_attempt_at: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            _ = await connection.execute(
                "UPDATE pix_automatic_installments SET attempts = attempts + 1, next_attempt_at = %(at)s "
                "WHERE order_id = %(id)s AND number = %(number)s AND status IN ('scheduled', 'created')",
                {"id": order_id, "number": number, "at": next_attempt_at},
            )

    async def alert_stuck_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            cursor = await connection.execute(
                "UPDATE pix_automatic_installments SET stuck_alert_at = %(at)s "
                "WHERE order_id = %(id)s AND number = %(number)s AND status = 'scheduled' AND stuck_alert_at IS NULL",
                {"id": order_id, "number": number, "at": at},
            )
            if cursor.rowcount != 1:
                return False
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_ALERT, at=at)
            return True

    async def refuse_installment(self, order_id: OrderId, number: int, *, at: datetime) -> bool:
        async with self._database.transaction() as connection:
            _ = await lock_order(connection, order_id)
            cursor = await connection.execute(
                "UPDATE pix_automatic_installments SET status = 'refused' "
                "WHERE order_id = %(id)s AND number = %(number)s AND status = 'scheduled'",
                {"id": order_id, "number": number},
            )
            if cursor.rowcount != 1:
                return False
            await forget_customer(connection, order_id)
            await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_ALERT, at=at)
            return True

    async def unsettled_authorizations(self, *, before: datetime, limit: int) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            return await fetch_orders(
                connection,
                f"{_JOIN_PLAN}WHERE plan.status = 'created' AND plan.authorization_id IS NOT NULL "
                "AND ((orders.status = 'paid' AND orders.paid_at < %(before)s) "
                "OR (orders.status = 'pending' AND orders.pix_expires_at < %(before)s) "
                # Sem o código, não se sabe o prazo dele, que nunca passa de um dia.
                "OR (orders.status = 'pending' AND orders.pix_expires_at IS NULL "
                "AND orders.created_at < %(day_before)s)) "
                # Sorteados: se o gateway não resolver alguns, eles não seguram a vez dos outros.
                "ORDER BY random() LIMIT %(n)s",
                {"before": before, "day_before": before - _PIX_AUTO_CODE_LIFE, "n": limit},
            )

    async def refunded_with_live_authorization(self, *, limit: int) -> tuple[Order, ...]:
        async with self._database.connection() as connection:
            return await fetch_orders(
                connection,
                f"{_JOIN_PLAN}WHERE orders.status = 'refunded' AND plan.authorization_id IS NOT NULL "
                "AND plan.status IN ('created', 'active') ORDER BY random() LIMIT %(n)s",
                {"n": limit},
            )

    async def cancel_pix_automatic_order(self, order_id: OrderId, *, reason: str, at: datetime) -> Order | None:
        key = {"id": order_id}
        async with self._database.transaction() as connection:
            found = await fetch_orders(connection, "WHERE id = %(id)s FOR UPDATE", key)
            if not found:
                return None
            order = found[0]
            _ = await connection.execute(
                "UPDATE pix_automatic_plans SET status = 'cancelled', "
                "cancellation_reason = coalesce(cancellation_reason, %(reason)s) WHERE order_id = %(id)s",
                {"id": order_id, "reason": reason},
            )
            _ = await connection.execute(
                f"UPDATE orders SET status = CASE status WHEN 'pending' THEN 'expired' ELSE status END, {_CLEAR_CODES} "  # noqa: S608
                "WHERE id = %(id)s",
                key,
            )
            _ = await connection.execute(_CANCEL_SCHEDULED, key)
            await forget_customer(connection, order_id)
            await follow_order(connection, order_id, at=at)
            plan = order.pix_automatic
            has_unpaid = plan is not None and plan.paid_count < len(plan.installments)
            if order.status is OrderStatus.PAID and order.payer_email is not None and has_unpaid:
                await insert_email(connection, OutboxId(uuid7()), order_id, EmailKind.PIX_AUTO_STOPPED, at=at)
            (updated,) = await fetch_orders(connection, "WHERE id = %(id)s", key)
        return updated

    @asynccontextmanager
    async def payment_event_transaction(self) -> AsyncGenerator[PostgresPaymentEventTransaction]:
        async with self._database.transaction() as connection:
            transaction = PostgresPaymentEventTransaction(connection)
            yield transaction
            await transaction.finish()


class PostgresPaymentEventTransaction:
    def __init__(self, connection: Connection) -> None:
        self._connection: Connection = connection
        self._order_id: OrderId | None = None

    async def finish(self) -> None:
        if self._order_id is not None:
            await forget_customer(self._connection, self._order_id)

    async def record_event(self, event: PaymentEvent, *, received_at: datetime) -> bool:
        cursor = await self._connection.execute(
            "INSERT INTO webhook_events (event_id, type, payment_id, received_at) "
            "VALUES (%(id)s, %(type)s, %(payment_id)s, %(at)s) ON CONFLICT (event_id) DO NOTHING",
            {"id": event.event_id, "type": event.type, "payment_id": event.payment_id, "at": received_at},
        )
        return cursor.rowcount == 1

    async def find_order(self, event: PaymentEvent) -> Order | None:
        """O pedido volta travado: dois avisos dele entram em fila, e o segundo já vê o que o primeiro mudou."""
        lookups: tuple[tuple[LiteralString, UUID | str | None], ...] = (
            ("WHERE id = %(value)s FOR UPDATE", event.order_id),
            (
                f"{_JOIN_PLAN}WHERE plan.authorization_id = %(value)s LIMIT 1 FOR UPDATE OF orders",
                event.authorization_id,
            ),
            (f"{_JOIN_PLAN}WHERE plan.conciliation_id = %(value)s LIMIT 1 FOR UPDATE OF orders", event.conciliation_id),
            (f"WHERE id IN ({_PAID_WITH}) LIMIT 1 FOR UPDATE", event.payment_id),
            ("WHERE gateway_payment_id = %(value)s LIMIT 1 FOR UPDATE", event.payment_id),
            ("WHERE gateway_installment_id = %(value)s LIMIT 1 FOR UPDATE", event.installment_id),
            (f"{_OF_CUSTOMER}AND orders.status = 'pending' {_NEWEST}", event.customer_id),
            (f"{_OF_CUSTOMER}{_NEWEST}", event.customer_id),
        )
        for condition, value in lookups:
            if value is not None and (orders := await fetch_orders(self._connection, condition, {"value": value})):
                self._order_id = orders[0].id
                return orders[0]
        return None

    async def mark_card_returned(self, order_id: OrderId, position: int, *, at: datetime) -> bool:
        _ = await self._connection.execute(
            "UPDATE order_cards SET returned_at = coalesce(returned_at, %(at)s) "
            "WHERE order_id = %(id)s AND position = %(position)s",
            {"id": order_id, "position": position, "at": at},
        )
        missing = await fetch_all(
            self._connection,
            "SELECT position FROM order_cards WHERE order_id = %(id)s AND returned_at IS NULL",
            {"id": order_id},
        )
        return not missing

    async def set_pix_automatic_status(
        self, order_id: OrderId, status: PixAutoAuthStatus, *, reason: str | None = None
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE pix_automatic_plans SET status = %(status)s, "
            "cancellation_reason = coalesce(%(reason)s, cancellation_reason) WHERE order_id = %(id)s",
            {"id": order_id, "status": status.value, "reason": reason},
        )

    async def link_authorization(
        self, order_id: OrderId, *, authorization_id: str, conciliation_id: str | None, customer_id: str | None
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE orders SET charge_state = 'created', gateway_payment_id = %(authorization_id)s WHERE id = %(id)s",
            {"id": order_id, "authorization_id": authorization_id},
        )
        _ = await self._connection.execute(
            "UPDATE pix_automatic_plans SET authorization_id = %(authorization_id)s, "
            "conciliation_id = coalesce(%(conciliation_id)s, conciliation_id), "
            "customer_id = coalesce(%(customer_id)s, customer_id) WHERE order_id = %(id)s",
            {
                "id": order_id,
                "authorization_id": authorization_id,
                "conciliation_id": conciliation_id,
                "customer_id": customer_id,
            },
        )

    async def mark_installment_paid(
        self, order_id: OrderId, number: int, *, payment_id: str | None, at: datetime
    ) -> None:
        _ = await self._connection.execute(
            "UPDATE pix_automatic_installments SET status = 'paid', "
            "payment_id = coalesce(payment_id, %(payment_id)s), paid_at = coalesce(paid_at, %(at)s) "
            "WHERE order_id = %(id)s AND number = %(number)s",
            {"id": order_id, "number": number, "payment_id": payment_id, "at": at},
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
            "UPDATE pix_automatic_installments SET status = %(status)s, "
            "payment_id = coalesce(payment_id, %(payment_id)s), "
            "instruction_id = coalesce(%(instruction_id)s, instruction_id) "
            "WHERE order_id = %(id)s AND number = %(number)s",
            {
                "id": order_id,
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
            "UPDATE pix_automatic_installments SET status = 'refunded', returned_at = coalesce(returned_at, %(at)s), "
            "payment_id = coalesce(payment_id, %(payment_id)s) WHERE order_id = %(id)s AND number = %(number)s",
            {"id": order_id, "number": number, "payment_id": payment_id, "at": at},
        )
        still_paid = await fetch_all(
            self._connection,
            "SELECT number FROM pix_automatic_installments WHERE order_id = %(id)s AND status = 'paid'",
            {"id": order_id},
        )
        return not still_paid

    async def cancel_scheduled_installments(self, order_id: OrderId) -> None:
        _ = await self._connection.execute(_CANCEL_SCHEDULED, {"id": order_id})

    async def reschedule_installments(self, order_id: OrderId) -> None:
        _ = await self._connection.execute(
            "UPDATE pix_automatic_installments SET status = 'scheduled', attempts = 0, next_attempt_at = NULL, "
            "stuck_alert_at = NULL "
            "WHERE order_id = %(id)s AND number > 1 AND status = 'cancelled' AND payment_id IS NULL",
            {"id": order_id},
        )

    async def set_status(self, order_id: OrderId, status: OrderStatus, *, paid_at: datetime | None) -> None:
        _ = await self._connection.execute(
            f"UPDATE orders SET status = %(status)s, paid_at = coalesce(%(paid_at)s, paid_at), {_CLEAR_CODES} "  # noqa: S608
            "WHERE id = %(id)s",
            {"id": order_id, "status": status.value, "paid_at": paid_at},
        )
        await follow_order(self._connection, order_id, at=paid_at or datetime.now(UTC))

    async def publish_mural_entry(self, entry_id: MuralEntryId, order_id: OrderId, *, at: datetime) -> None:
        _ = await self._connection.execute(
            "INSERT INTO mural_entries (id, order_id, published_at) VALUES (%(id)s, %(order_id)s, %(at)s) "
            "ON CONFLICT (order_id) DO NOTHING",
            {"id": entry_id, "order_id": order_id, "at": at},
        )

    async def remove_mural_entry(self, order_id: OrderId) -> None:
        _ = await self._connection.execute("DELETE FROM mural_entries WHERE order_id = %(id)s", {"id": order_id})

    async def enqueue_email(self, email_id: OutboxId, order_id: OrderId, kind: EmailKind, *, at: datetime) -> None:
        await insert_email(self._connection, email_id, order_id, kind, at=at)


async def _insert_order(connection: Connection, new_order: NewOrder) -> bool:
    """Grava o pedido, ou devolve `False` se a chave de idempotência já tem um."""
    order = new_order.order
    cursor = await connection.execute(
        "INSERT INTO orders (id, status, charge_state, origin, frame_name, nickname, message, immortal_tier, "
        "gifts_cents, immortal_cents, method, installments, payer_name, payer_email, idempotency_key, fingerprint, "
        "created_at, privacy_version, privacy_accepted_at) VALUES (%(id)s, %(status)s, %(charge_state)s, %(origin)s, "
        "%(frame_name)s, %(nickname)s, %(message)s, %(immortal_tier)s, %(gifts_cents)s, %(immortal_cents)s, "
        "%(method)s, %(installments)s, %(payer_name)s, %(payer_email)s, %(idempotency_key)s, %(fingerprint)s, "
        "%(created_at)s, %(privacy_version)s, %(privacy_accepted_at)s) ON CONFLICT (idempotency_key) DO NOTHING",
        {
            "id": order.id,
            "status": order.status.value,
            "charge_state": order.charge_state.value,
            "origin": order.origin.value,
            "frame_name": order.frame_name,
            "nickname": order.nickname,
            "message": order.message,
            "immortal_tier": order.immortal_tier.value,
            "gifts_cents": to_cents(order.gifts_total),
            "immortal_cents": to_cents(order.immortal_total),
            "method": order.method.value,
            "installments": order.installments,
            "payer_name": order.payer_name,
            "payer_email": order.payer_email,
            "idempotency_key": new_order.idempotency_key,
            "fingerprint": new_order.fingerprint,
            "created_at": order.created_at,
            "privacy_version": order.privacy_version,
            "privacy_accepted_at": order.privacy_accepted_at,
        },
    )
    if cursor.rowcount != 1:
        return False
    async with connection.cursor() as children:
        await children.executemany(
            "INSERT INTO order_lines (order_id, position, item_id, item_name, amount_cents, price_cents) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (order.id, position, line.item_id, line.name, to_cents(line.amount), to_cents(line.price))
                for position, line in enumerate(order.lines)
            ],
        )
        await children.executemany(
            "INSERT INTO order_cards (order_id, position, amount_cents, installments) VALUES (%s, %s, %s, %s)",
            [(order.id, card.position, to_cents(card.amount), card.installments) for card in order.cards],
        )
    if order.pix_automatic is not None:
        await _insert_plan(connection, order.id, order.pix_automatic)
    return True


async def _insert_plan(connection: Connection, order_id: OrderId, plan: PixAutomaticPlan) -> None:
    _ = await connection.execute(
        "INSERT INTO pix_automatic_plans (order_id, first_cents, installment_cents, start_date, finish_date, status, "
        "authorization_id, conciliation_id, customer_id, cancellation_reason) VALUES (%(order_id)s, %(first_cents)s, "
        "%(installment_cents)s, %(start_date)s, %(finish_date)s, %(status)s, %(authorization_id)s, "
        "%(conciliation_id)s, %(customer_id)s, %(cancellation_reason)s)",
        {
            "order_id": order_id,
            "first_cents": to_cents(plan.first_amount),
            "installment_cents": to_cents(plan.installment_amount),
            "start_date": plan.start_date,
            "finish_date": plan.finish_date,
            "status": plan.status.value,
            "authorization_id": plan.authorization_id,
            "conciliation_id": plan.conciliation_id,
            "customer_id": plan.customer_id,
            "cancellation_reason": plan.cancellation_reason,
        },
    )
    async with connection.cursor() as cursor:
        await cursor.executemany(
            "INSERT INTO pix_automatic_installments (order_id, number, amount_cents, due_date, status) "
            "VALUES (%s, %s, %s, %s, %s)",
            [
                (order_id, inst.number, to_cents(inst.amount), inst.due_date, inst.status.value)
                for inst in plan.installments
            ],
        )


async def _save_authorization(connection: Connection, order_id: OrderId, charge: PixAutomaticCharge) -> None:
    _ = await connection.execute(
        "UPDATE pix_automatic_plans SET authorization_id = %(authorization_id)s, "
        "conciliation_id = coalesce(%(conciliation_id)s, conciliation_id), "
        "customer_id = coalesce(%(customer_id)s, customer_id), "
        "start_date = %(start_date)s, finish_date = %(finish_date)s WHERE order_id = %(id)s",
        {
            "id": order_id,
            "authorization_id": charge.authorization_id,
            "conciliation_id": charge.conciliation_id,
            "customer_id": charge.customer_id,
            "start_date": charge.start_date,
            "finish_date": charge.finish_date,
        },
    )


async def _insert_token(connection: Connection, order_id: OrderId, token_hash: str) -> None:
    """Um pedido anonimizado não volta a ter credencial de acompanhamento.

    Cada repetição do envio cria uma, e toda consulta ao pedido lê todas: só as mais novas ficam.
    """
    # Com a trava, uma anonimização em andamento termina antes, e o INSERT já vê o resultado dela.
    _ = await lock_order(connection, order_id)
    _ = await connection.execute(
        "INSERT INTO order_tokens (token_hash, order_id, created_at) "
        "SELECT %(hash)s, id, %(at)s FROM orders WHERE id = %(order_id)s AND anonymized_at IS NULL",
        {"hash": token_hash, "order_id": order_id, "at": datetime.now(UTC)},
    )
    _ = await connection.execute(
        "DELETE FROM order_tokens WHERE order_id = %(order_id)s AND token_hash <> %(hash)s AND token_hash NOT IN ("
        "SELECT token_hash FROM order_tokens WHERE order_id = %(order_id)s AND token_hash <> %(hash)s "
        "ORDER BY created_at DESC LIMIT %(others)s)",
        {"hash": token_hash, "order_id": order_id, "others": _MAX_TOKENS - 1},
    )
