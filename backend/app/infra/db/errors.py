"""Erros do PostgreSQL sem os dados que eles carregam."""

import psycopg

from app.domain.errors import StorageError


def storage_error(exc: psycopg.Error, *, doing: str = "") -> StorageError:
    """Só nomes e códigos passam. Use com `from None`, para o erro original também não ir ao log.

    A mensagem de uma consulta recusada traz valores: `Failing row contains (..., Maria da Silva, maria@example.com)`.
    A de uma conexão que falhou, não, e sem ela não dá para saber se foi a senha, o endereço ou a rede.
    """
    is_connection_trouble = isinstance(exc, psycopg.OperationalError) and exc.pgresult is None
    details = (
        type(exc).__name__,
        str(exc) if is_connection_trouble else exc.sqlstate,
        exc.diag.table_name,
        exc.diag.constraint_name,
    )
    text = " ".join(detail for detail in details if detail)
    return StorageError(f"{doing}: {text}" if doing else text)
