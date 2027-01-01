"""Um banco PostgreSQL novo para cada teste, copiado de um modelo já migrado. Criar e apagar custa uns 20 ms."""

import asyncio
import os
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, LiteralString
from uuid import uuid4

from psycopg import Connection
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row
from psycopg.sql import SQL, Composed, Identifier
from pydantic import SecretStr

from app.infra.db.database import Database

if TYPE_CHECKING:
    from collections.abc import Generator

    from app.infra.db.rows import Params, Row

# O padrão é o serviço "postgres" do docker-compose.yml. O usuário precisa poder criar bancos.
SERVER_URL: Final = os.environ.get(
    "NOSSAFASE_TEST_DATABASE_URL", "postgresql://nossafase:nossafase@127.0.0.1:5432/postgres"
)


class PostgresServer:
    def __init__(self, admin: Connection[DictRow]) -> None:
        self._admin: Connection[DictRow] = admin
        self._template: str = _new_name()

    def prepare_template(self) -> None:
        self._create(self._template, source="template0")
        asyncio.run(_migrate(url_of(self._template)))

    def drop_template(self) -> None:
        self._drop(self._template)

    @contextmanager
    def new_database(self, *, migrated: bool = True) -> Generator[SecretStr]:
        name = _new_name()
        self._create(name, source=self._template if migrated else "template0")
        try:
            yield url_of(name)
        finally:
            self._drop(name)

    def _create(self, name: str, *, source: str) -> None:
        statement = SQL("CREATE DATABASE {} TEMPLATE {}").format(Identifier(name), Identifier(source))
        _ = self._admin.execute(statement)

    def _drop(self, name: str) -> None:
        # FORCE: um teste que falhou no meio pode ter deixado uma conexão aberta.
        _ = self._admin.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(Identifier(name)))


@contextmanager
def running_server() -> Generator[PostgresServer]:
    with _connect(SERVER_URL) as admin:
        server = PostgresServer(admin)
        server.prepare_template()
        try:
            yield server
        finally:
            server.drop_template()


def url_of(name: str) -> SecretStr:
    return SecretStr(make_conninfo(SERVER_URL, dbname=name))


def query(url: SecretStr, statement: LiteralString | Composed, params: Params | None = None) -> list[Row]:
    """Uma consulta ou gravação por fora do app, em uma conexão só dela."""
    with _connect(url.get_secret_value()) as connection:
        cursor = connection.execute(statement, params)
        return [] if cursor.description is None else [*cursor]


def dump(url: SecretStr) -> dict[str, str]:
    """O conteúdo de cada tabela como texto, para procurar um dado em qualquer coluna."""
    tables = query(url, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    return {
        name: str(query(url, SQL("SELECT to_jsonb(t) AS content FROM {} AS t").format(Identifier(name))))
        for name in (str(table["tablename"]) for table in tables)
    }


def _connect(url: str) -> Connection[DictRow]:
    return Connection[DictRow].connect(url, autocommit=True, row_factory=dict_row)


def _new_name() -> str:
    return f"nossafase_teste_{uuid4().hex}"


async def _migrate(url: SecretStr) -> None:
    database = Database(url)
    await database.open()
    await database.close()
