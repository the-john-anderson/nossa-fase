"""O que vale para todo repositório que grava em um pedido. As duas rodam na transação de quem chama."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.domain.models import OrderId
    from app.infra.db.rows import Connection


async def lock_order(connection: Connection, order_id: OrderId) -> bool:
    """Segura o pedido até o fim da transação e devolve se ele existe.

    Quem grava só nas tabelas filhas trava o pedido antes. Assim um aviso de pagamento, que lê tudo e só depois decide,
    nunca vê metade de outra gravação.
    """
    cursor = await connection.execute("SELECT 1 FROM orders WHERE id = %(id)s FOR UPDATE", {"id": order_id})
    return cursor.rowcount == 1


async def forget_customer(connection: Connection, order_id: OrderId) -> None:
    """Apaga o código do cliente no gateway de um pedido anonimizado que não tem mais parcela a cobrar com ele."""
    _ = await connection.execute(
        "UPDATE pix_automatic_plans AS plan SET customer_id = NULL FROM orders "
        "WHERE orders.id = plan.order_id AND plan.order_id = %(id)s AND plan.customer_id IS NOT NULL "
        "AND orders.anonymized_at IS NOT NULL AND NOT (orders.status = 'paid' AND plan.status = 'active' "
        "AND EXISTS (SELECT 1 FROM pix_automatic_installments AS installment "
        "WHERE installment.order_id = plan.order_id AND installment.status = 'scheduled'))",
        {"id": order_id},
    )
