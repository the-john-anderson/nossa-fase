"""Base de compradores: quem fechou a Mochila, tenha pago ou não. Só os noivos acessam."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.domain.errors import NotFoundError
from app.domain.models import Buyer, BuyerCursor, BuyerId, BuyerStatusFilter, UpdateBuyer

if TYPE_CHECKING:
    from app.domain.ports import BuyerRepository


@dataclass(frozen=True, slots=True)
class BuyerPage:
    buyers: tuple[Buyer, ...]
    next_before: BuyerCursor | None


class BuyerService:
    def __init__(self, repository: BuyerRepository) -> None:
        self._repository: BuyerRepository = repository

    async def list_buyers(
        self,
        *,
        before: BuyerCursor | None,
        limit: int,
        query: str | None = None,
        status: BuyerStatusFilter | None = None,
    ) -> BuyerPage:
        cleaned = query.strip() if query else None
        rows = await self._repository.list_buyers(before=before, limit=limit + 1, query=cleaned or None, status=status)
        items = rows[:limit]
        next_before = BuyerCursor(last_order_at=items[-1].last_order_at, id=items[-1].id) if len(rows) > limit else None
        return BuyerPage(buyers=items, next_before=next_before)

    async def update(self, buyer_id: BuyerId, changes: UpdateBuyer) -> Buyer:
        updated = await self._repository.update_buyer(buyer_id, changes, at=datetime.now(UTC))
        if updated is None:
            raise NotFoundError
        return updated

    async def delete(self, buyer_id: BuyerId) -> None:
        if not await self._repository.delete_buyer(buyer_id):
            raise NotFoundError
