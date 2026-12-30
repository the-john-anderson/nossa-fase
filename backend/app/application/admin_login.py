"""Entrada no painel: um código de seis dígitos por e-mail, que só vale no navegador que o pediu.

Não há cadastro: quem entra está na configuração. O id do pedido vai em um cookie, e é o que impede um estranho de
gastar as tentativas do código que os noivos acabaram de receber, ou de tentar adivinhá-lo.
"""

import asyncio
import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import UUID, uuid4, uuid7

from app.application.order_tokens import hash_token, new_token
from app.domain.errors import EmailDeliveryError, StorageError, UnauthorizedError
from app.domain.models import AdminIdentity, AdminRole, AdminSessionId, NewAdminSession, NewLoginCode

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import SecretStr

    from app.domain.ports import AdminLoginRepository, EmailService, LoginCodeComposer

logger = logging.getLogger(__name__)

DEV_ADMIN_IDENTITY: Final = AdminIdentity(email="dev@localhost", role=AdminRole.COUPLE)
CODE_TTL: Final = timedelta(minutes=10)
SESSION_TTL: Final = timedelta(hours=24)
MAX_ATTEMPTS: Final = 5
# Por e-mail. Quem pede de muitas redes diferentes não enche a caixa de entrada nem ganha tentativas sem fim.
_MAX_CODES: Final = 5
_CODES_WINDOW: Final = CODE_TTL
_MAX_FAILURES: Final = 100
_FAILURES_WINDOW: Final = timedelta(days=1)
# A janela de cima ainda precisa das linhas de ontem.
_KEEP_CODES: Final = timedelta(days=2)
_KEEP_SESSIONS: Final = timedelta(days=7)
_KEY_LABEL: Final = b"admin-login-code"
_QUEUE_SIZE: Final = 100
_SEND_ATTEMPTS: Final = 3
_SEND_PAUSE_SECONDS: Final = 2.0
_WRONG: Final = "Código errado ou vencido. Confira os seis números ou peça outro neste mesmo navegador."


class AdminLoginService:
    def __init__(
        self,
        *,
        repository: AdminLoginRepository,
        composer: LoginCodeComposer,
        emails: EmailService,
        roles: Mapping[str, AdminRole],
        secret: SecretStr,
        always: AdminIdentity | None = None,
    ) -> None:
        self._repository: AdminLoginRepository = repository
        self._composer: LoginCodeComposer = composer
        self._emails: EmailService = emails
        self._roles: dict[str, AdminRole] = {_normalize(email): role for email, role in roles.items()}
        self._key: bytes = hmac.digest(secret.get_secret_value().encode(), _KEY_LABEL, hashlib.sha256)
        # Só em desenvolvimento: o painel abre sem login.
        self._always: AdminIdentity | None = always
        self._requests: asyncio.Queue[tuple[UUID, str]] = asyncio.Queue(maxsize=_QUEUE_SIZE)

    def request_code(self, email: str) -> UUID:
        """Devolve na hora o id do pedido, exista o e-mail na lista ou não.

        Quem confere a lista e manda o código é a rotina: se fosse aqui, a demora da resposta revelaria quem é da casa.
        """
        challenge = uuid4()
        try:
            self._requests.put_nowait((challenge, _normalize(email)))
        except asyncio.QueueFull:
            logger.warning("admin_login_queue_full")
        return challenge

    async def verify(self, challenge: UUID | None, email: str, code: str) -> tuple[AdminIdentity, str]:
        """Troca o código por uma sessão. Toda falha é igual, para não dizer o que estava certo."""
        now = datetime.now(UTC)
        address = _normalize(email)
        if challenge is None:
            raise UnauthorizedError(_WRONG)
        # Fora da lista não há código gravado: a troca falha do mesmo jeito e no mesmo tempo.
        role = self._roles.get(address)
        token = new_token()
        session = NewAdminSession(
            id=AdminSessionId(uuid7()),
            token_hash=hash_token(token),
            email=address,
            role=role or AdminRole.PLANNER,
            created_at=now,
            expires_at=now + SESSION_TTL,
        )
        code_hash = self._hash(challenge, address, code) if role is not None else hash_token(new_token())
        exchanged = await self._repository.exchange_code(
            challenge, code_hash=code_hash, session=session, max_attempts=MAX_ATTEMPTS
        )
        if not exchanged or role is None:
            logger.warning("admin_login_failed")
            raise UnauthorizedError(_WRONG)
        logger.info("admin_login", extra={"role": role.value})
        return AdminIdentity(email=address, role=role), token

    async def authenticate(self, token: str | None) -> AdminIdentity:
        if token:
            identity = await self._repository.find_session(hash_token(token), now=datetime.now(UTC))
            # Quem saiu da lista ou mudou de papel perde a sessão aberta assim que o site sobe com a configuração nova.
            if identity is not None and self._roles.get(identity.email) is identity.role:
                return identity
        if self._always is not None:
            return self._always
        raise UnauthorizedError

    async def logout(self, token: str | None) -> None:
        if token:
            await self._repository.revoke_session(hash_token(token), at=datetime.now(UTC))

    async def forget_old(self) -> None:
        now = datetime.now(UTC)
        await self._repository.forget_old(codes_before=now - _KEEP_CODES, sessions_before=now - _KEEP_SESSIONS)

    async def run(self) -> None:
        while True:
            challenge, email = await self._requests.get()
            try:
                await self.send_code(challenge, email)
            except StorageError:
                logger.exception("admin_login_storage_failed")

    async def send_code(self, challenge: UUID, email: str) -> None:
        if email not in self._roles:
            return
        now = datetime.now(UTC)
        issued, failures = await self._repository.recent_activity(
            email, codes_since=now - _CODES_WINDOW, failures_since=now - _FAILURES_WINDOW
        )
        if issued >= _MAX_CODES or failures >= _MAX_FAILURES:
            logger.error("admin_login_throttled", extra={"issued": issued, "failures": failures})
            return
        code = f"{secrets.randbelow(1_000_000):06}"
        await self._repository.save_code(
            NewLoginCode(
                id=challenge,
                email=email,
                code_hash=self._hash(challenge, email, code),
                created_at=now,
                expires_at=now + CODE_TTL,
            )
        )
        message = self._composer.compose_login_code(challenge, email, code, valid_for=CODE_TTL)
        for attempt in range(1, _SEND_ATTEMPTS + 1):
            try:
                await self._emails.send(message)
            except EmailDeliveryError as exc:
                logger.warning("admin_login_code_not_sent", extra={"reason": exc.reason, "attempt": attempt})
                if not exc.retryable:
                    return
                await asyncio.sleep(_SEND_PAUSE_SECONDS)
            else:
                return

    def _hash(self, challenge: UUID, email: str, code: str) -> str:
        return hmac.new(self._key, f"{challenge}|{email}|{code}".encode(), hashlib.sha256).hexdigest()


def _normalize(email: str) -> str:
    return email.strip().lower()
