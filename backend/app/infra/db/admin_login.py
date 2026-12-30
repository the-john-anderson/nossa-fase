"""Códigos de entrada e sessões do painel no PostgreSQL. Nem o código nem o cookie ficam aqui, só o hash deles."""

import hmac
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from app.domain.models import AdminIdentity, AdminRole
from app.infra.db.rows import fetch_all

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from app.domain.models import NewAdminSession, NewLoginCode
    from app.infra.db.database import Database


class _SessionRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    email_normalized: str
    role: AdminRole


class _ActivityRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    issued: int
    failures: int


class PostgresAdminLoginRepository:
    def __init__(self, database: Database) -> None:
        self._database: Database = database

    async def recent_activity(self, email: str, *, codes_since: datetime, failures_since: datetime) -> tuple[int, int]:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                "SELECT count(*) FILTER (WHERE created_at > %(codes_since)s) AS issued, "
                # A tentativa que acertou também foi contada: ela não é um erro.
                "coalesce(sum(attempts - (consumed_at IS NOT NULL)::int), 0) AS failures "
                "FROM admin_otp_codes WHERE email_normalized = %(email)s AND created_at > %(failures_since)s",
                {"email": email, "codes_since": codes_since, "failures_since": failures_since},
            )
        activity = _ActivityRow.model_validate(rows[0])
        return activity.issued, activity.failures

    async def save_code(self, code: NewLoginCode) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "INSERT INTO admin_otp_codes (id, email_normalized, code_hash, expires_at, created_at) "
                "VALUES (%(id)s, %(email)s, %(code_hash)s, %(expires_at)s, %(created_at)s)",
                {
                    "id": code.id,
                    "email": code.email,
                    "code_hash": code.code_hash,
                    "expires_at": code.expires_at,
                    "created_at": code.created_at,
                },
            )

    async def exchange_code(
        self, challenge: UUID, *, code_hash: str, session: NewAdminSession, max_attempts: int
    ) -> bool:
        async with self._database.transaction() as connection:
            # A tentativa conta antes da comparação e com a linha travada: muitas ao mesmo tempo não passam do limite.
            rows = await fetch_all(
                connection,
                "UPDATE admin_otp_codes SET attempts = attempts + 1 WHERE id = %(id)s AND email_normalized = %(email)s "
                "AND consumed_at IS NULL AND expires_at > %(now)s AND attempts < %(max)s RETURNING code_hash",
                {"id": challenge, "email": session.email, "now": session.created_at, "max": max_attempts},
            )
            if not rows or not hmac.compare_digest(str(rows[0]["code_hash"]), code_hash):
                return False
            _ = await connection.execute(
                "UPDATE admin_otp_codes SET consumed_at = %(now)s WHERE id = %(id)s",
                {"id": challenge, "now": session.created_at},
            )
            _ = await connection.execute(
                "INSERT INTO admin_sessions (id, token_hash, email_normalized, role, expires_at, created_at) "
                "VALUES (%(id)s, %(token_hash)s, %(email)s, %(role)s, %(expires_at)s, %(created_at)s)",
                {
                    "id": session.id,
                    "token_hash": session.token_hash,
                    "email": session.email,
                    "role": session.role.value,
                    "expires_at": session.expires_at,
                    "created_at": session.created_at,
                },
            )
            return True

    async def find_session(self, token_hash: str, *, now: datetime) -> AdminIdentity | None:
        async with self._database.connection() as connection:
            rows = await fetch_all(
                connection,
                "SELECT email_normalized, role FROM admin_sessions "
                "WHERE token_hash = %(token_hash)s AND revoked_at IS NULL AND expires_at > %(now)s",
                {"token_hash": token_hash, "now": now},
            )
        if not rows:
            return None
        found = _SessionRow.model_validate(rows[0])
        return AdminIdentity(email=found.email_normalized, role=found.role)

    async def revoke_session(self, token_hash: str, *, at: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "UPDATE admin_sessions SET revoked_at = %(at)s WHERE token_hash = %(token_hash)s "
                "AND revoked_at IS NULL",
                {"token_hash": token_hash, "at": at},
            )

    async def forget_old(self, *, codes_before: datetime, sessions_before: datetime) -> None:
        async with self._database.transaction() as connection:
            _ = await connection.execute(
                "DELETE FROM admin_otp_codes WHERE created_at < %(before)s", {"before": codes_before}
            )
            _ = await connection.execute(
                "DELETE FROM admin_sessions WHERE expires_at < %(before)s", {"before": sessions_before}
            )
