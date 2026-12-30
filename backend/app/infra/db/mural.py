from typing import TYPE_CHECKING, Final, LiteralString

from pydantic import TypeAdapter

from app.domain.models import AdminMuralEntry, MuralEntry, MuralEntryId
from app.infra.db.rows import MuralRow, fetch_all

if TYPE_CHECKING:
    from uuid import UUID

    from app.infra.db.database import Database
    from app.infra.db.rows import Connection, Params

_rows: TypeAdapter[list[MuralRow]] = TypeAdapter(list[MuralRow])

_SELECT: Final = (
    "SELECT entry.id, entry.order_id, orders.nickname, orders.message, orders.immortal_tier AS tier, "
    "entry.published_at, entry.hidden, "
    "ARRAY(SELECT item_name FROM order_lines WHERE order_id = orders.id ORDER BY position) AS item_names "
    "FROM mural_entries AS entry JOIN orders ON orders.id = entry.order_id "
)
# O status é conferido de novo aqui: recado de pedido não pago nunca aparece, mesmo se sobrar uma linha.
_VISIBLE: Final = "WHERE NOT entry.hidden AND orders.status = 'paid' "
_NEWEST: Final = "ORDER BY entry.id DESC LIMIT %(n)s"


class PostgresMuralRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def hall_of_fame(self) -> tuple[MuralEntry, ...]:
        condition = (
            f"{_VISIBLE}AND orders.immortal_tier IN ('gold', 'legendary') "
            "ORDER BY (orders.immortal_tier = 'legendary') DESC, entry.id DESC"
        )
        return _to_public(await self._read(condition, {}))

    async def common_entries(self, *, before: UUID | None, limit: int) -> tuple[MuralEntry, ...]:
        condition = f"{_VISIBLE}AND orders.immortal_tier = 'common' "
        if before is None:
            return _to_public(await self._read(f"{condition}{_NEWEST}", {"n": limit}))
        page = f"{condition}AND entry.id < %(before)s {_NEWEST}"
        return _to_public(await self._read(page, {"before": before, "n": limit}))

    async def admin_entries(self, *, before: UUID | None, limit: int) -> tuple[AdminMuralEntry, ...]:
        if before is None:
            return await self._read(_NEWEST, {"n": limit})
        return await self._read(f"WHERE entry.id < %(before)s {_NEWEST}", {"before": before, "n": limit})

    async def set_hidden(self, entry_id: MuralEntryId, *, hidden: bool) -> AdminMuralEntry | None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE mural_entries SET hidden = %(hidden)s WHERE id = %(id)s", {"id": entry_id, "hidden": hidden}
            )
            entries = await _fetch(connection, "WHERE entry.id = %(id)s", {"id": entry_id})
        return entries[0] if entries else None

    async def _read(self, condition: LiteralString, params: Params) -> tuple[AdminMuralEntry, ...]:
        async with self._database.connection() as connection:
            return await _fetch(connection, condition, params)


async def _fetch(connection: Connection, condition: LiteralString, params: Params) -> tuple[AdminMuralEntry, ...]:
    rows = await fetch_all(connection, _SELECT + condition, params)
    return tuple(row.to_entry() for row in _rows.validate_python(rows))


def _to_public(entries: tuple[AdminMuralEntry, ...]) -> tuple[MuralEntry, ...]:
    return tuple(
        MuralEntry(
            id=entry.id,
            nickname=entry.nickname,
            message=entry.message,
            item_names=entry.item_names,
            tier=entry.tier,
            published_at=entry.published_at,
        )
        for entry in entries
    )
