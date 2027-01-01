"""Conexões PostgreSQL: um pool só, com escritas curtas e leituras que enxergam o banco parado em um instante."""

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final

import psycopg
from psycopg import AsyncConnection
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from app.domain.errors import StorageError
from app.infra.db.errors import storage_error
from app.infra.db.migrator import migrate
from app.infra.db.rows import Connection, fetch_all

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from pydantic import SecretStr

# Quanto esperar por uma conexão livre. Além disso, a requisição falha em vez de prender o convidado.
_CHECKOUT_SECONDS: Final = 5.0
_STARTUP_SECONDS: Final = 30.0
# Depois disso o pool desiste de insistir, e quem tenta de novo é o próximo pedido, na hora. Com o padrão da biblioteca,
# de 5 minutos, a espera entre tentativas dobra, e o site demoraria a perceber que o banco voltou.
_RECONNECT_SECONDS: Final = 5.0
# Os keepalives notam em um minuto que a rede caiu; sem eles, a consulta em andamento esperaria o sistema desistir.
_DEFAULTS: Final = {
    "application_name": "nossafase",
    "connect_timeout": 5,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}
_UTC: Final = "-c timezone=UTC"
# Nada aqui passa de milissegundos. Os limites existem para um defeito não segurar a trava de um pedido.
_LIMITS: Final = "-c statement_timeout=15s -c lock_timeout=5s -c idle_in_transaction_session_timeout=30s"


class Database:
    def __init__(self, url: SecretStr, *, min_size: int = 1, max_size: int = 10) -> None:
        self._url: SecretStr = url
        self._min_size: int = min_size
        self._max_size: int = max_size
        self._pool: AsyncConnectionPool[Connection] | None = None

    async def open(self) -> None:
        """Migra e só então abre o pool: nenhuma consulta vê um esquema antigo."""
        url = self._url.get_secret_value()
        try:
            async with await AsyncConnection[DictRow].connect(
                _conninfo(url, options=_UTC), autocommit=True, row_factory=dict_row
            ) as connection:
                await migrate(connection)
            pool = AsyncConnectionPool(
                _conninfo(url, options=f"{_UTC} {_LIMITS}"),
                connection_class=AsyncConnection[DictRow],
                kwargs={"autocommit": True, "row_factory": dict_row},
                min_size=self._min_size,
                max_size=self._max_size,
                open=False,
                check=self._check_alive,
                reconnect_timeout=_RECONNECT_SECONDS,
                timeout=_CHECKOUT_SECONDS,
                name="nossafase",
            )
            try:
                await pool.open(wait=True, timeout=_STARTUP_SECONDS)
            except BaseException:
                await pool.close()
                raise
        except psycopg.Error as exc:
            raise storage_error(exc, doing="abertura do banco") from None
        self._pool = pool

    async def close(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            await pool.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[Connection]:
        """Escrita: tudo ou nada.

        Duas escritas correm ao mesmo tempo. Quem decide a partir do que leu precisa antes travar o pedido, com
        `lock_order` ou `FOR UPDATE`; senão, a decisão pode valer para um pedido que já mudou.
        """
        async with self._checkout() as connection, connection.transaction():
            yield connection

    @asynccontextmanager
    async def connection(self) -> AsyncGenerator[Connection]:
        """Só leitura. Consultas seguidas veem o mesmo instante: o pedido nunca sai com as parcelas de outra hora."""
        async with self._checkout() as connection, connection.transaction():
            _ = await connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            yield connection

    async def is_ready(self) -> bool:
        try:
            async with self.connection() as connection:
                return bool(await fetch_all(connection, "SELECT 1 FROM schema_migrations LIMIT 1", {}))
        except StorageError:
            return False

    async def _check_alive(self, connection: Connection) -> None:
        """O Azure derruba as conexões quando reinicia o banco. Sem conferir antes, o erro cairia no próximo pagamento.

        Se uma caiu, as outras paradas também caíram: trocar todas agora evita a espera do pool entre uma e outra.
        """
        try:
            _ = await connection.execute("")
        except psycopg.Error:
            if self._pool is not None:
                await self._pool.check()
            raise

    @asynccontextmanager
    async def _checkout(self) -> AsyncGenerator[Connection]:
        if self._pool is None:
            message = "banco fechado"
            raise StorageError(message)
        try:
            async with self._pool.connection() as connection:
                yield connection
        except psycopg.Error as exc:
            raise storage_error(exc) from None


def _conninfo(url: str, *, options: str) -> str:
    """O que vier na URL vale mais que os padrões, menos o fuso e os limites, de que o código depende."""
    given = conninfo_to_dict(url)
    merged = _DEFAULTS | given | {"options": f"{given.get('options') or ''} {options}".strip()}
    return make_conninfo("", **merged)
