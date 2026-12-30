"""Migrações do PostgreSQL: cada arquivo em uma transação própria, registrado em `schema_migrations`."""

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Final

import psycopg

from app.domain.errors import StorageError
from app.infra.db.errors import storage_error
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from app.infra.db.rows import Connection

logger = logging.getLogger(__name__)

MIGRATIONS_DIR: Final = Path(__file__).parent / "migrations"
_MIGRATION_NAME: Final = re.compile(r"(?P<version>\d{4})_[a-z0-9_]+\.sql")
# "nossafas" em ASCII: um número que nenhum outro programa usaria por acaso no mesmo banco.
_LOCK_KEY: Final = 0x6E6F737361666173


async def migrate(connection: Connection, folder: Path = MIGRATIONS_DIR) -> None:
    """Aplica o que falta. Se duas cópias do site subirem juntas, a segunda espera a primeira terminar.

    A trava é da sessão e se solta quando a conexão fecha, então quem chama abre uma só para isto, direto no
    PostgreSQL: atrás de um PgBouncer em modo de transação, a trava ficaria presa em uma sessão qualquer.
    """
    _ = await connection.execute("SELECT pg_advisory_lock(%(key)s)", {"key": _LOCK_KEY})
    _ = await connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    rows = await fetch_all(connection, "SELECT version FROM schema_migrations", {})
    for version, sql in _pending(folder, applied={int(str(row["version"])) for row in rows}):
        await _apply(connection, version, sql)


def _pending(folder: Path, *, applied: set[int]) -> list[tuple[int, bytes]]:
    found: dict[int, bytes] = {}
    for path in sorted(folder.glob("*.sql")):
        match = _MIGRATION_NAME.fullmatch(path.name)
        if match is None or int(match["version"]) in found:
            message = f"migração com nome inválido ou repetido: {path.name}"
            raise StorageError(message)
        found[int(match["version"])] = path.read_bytes()
    return [(version, sql) for version, sql in found.items() if version not in applied]


async def _apply(connection: Connection, version: int, sql: bytes) -> None:
    try:
        async with connection.transaction():
            # Uma tabela em uso faria o ALTER esperar e, atrás dele, o resto do site. Melhor desistir e tentar de novo.
            _ = await connection.execute("SET LOCAL lock_timeout = '5s'")
            _ = await connection.execute(sql)
            _ = await connection.execute(
                "INSERT INTO schema_migrations (version) VALUES (%(version)s)", {"version": version}
            )
    except psycopg.Error as exc:
        raise storage_error(exc, doing=f"migração {version}") from None
    logger.info("migration_applied", extra={"version": version})
