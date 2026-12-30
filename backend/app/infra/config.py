"""Configuração por variáveis de ambiente `NOSSAFASE_*`, validada na inicialização (fail-fast).

Sem nenhuma variável o app sobe em desenvolvimento com pagamento, e-mail e admin simulados.
"""

import re
import secrets
from decimal import Decimal
from enum import StrEnum
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, Final, Literal, Self

import psycopg
from psycopg.conninfo import conninfo_to_dict
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.domain.models import MAX_INSTALLMENTS, MAX_PIX_AUTOMATIC_INSTALLMENTS, Email
from app.domain.money import Money

_BACKEND_DIR: Final = Path(__file__).resolve().parents[2]
_MIN_SECRET_LENGTH: Final = 32
_MIN_API_KEY_LENGTH: Final = 16
_FULL_PERCENT: Final = 100
# Os outros modos do PostgreSQL aceitam seguir sem criptografia.
_ENCRYPTED: Final = frozenset({"require", "verify-ca", "verify-full"})
# A maior faixa privada é a fc00::/7; uma ainda mais larga só pode ser engano, como 0.0.0.0/1 com 128.0.0.0/1.
_WIDEST_PROXY_PREFIX: Final = 7
_NAMED_SENDER: Final = re.compile(r"[^<>]*[^<>\s] *<(?P<address>[^<>]+)>")
_emails: TypeAdapter[str] = TypeAdapter(Email)

type Network = IPv4Network | IPv6Network


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class SplitRule(BaseModel):
    """Repasse do Asaas para outra carteira, em percentual ou valor fixo."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True, validate_by_name=True)

    wallet_id: Annotated[str, Field(alias="walletId", min_length=1, max_length=64)]
    percentual_value: Annotated[Decimal | None, Field(alias="percentualValue", gt=0, le=100)] = None
    fixed_value: Annotated[Decimal | None, Field(alias="fixedValue", gt=0)] = None

    @model_validator(mode="after")
    def _check_one_value(self) -> Self:
        if (self.percentual_value is None) == (self.fixed_value is None):
            message = "cada split usa percentualValue ou fixedValue, nunca os dois"
            raise ValueError(message)
        return self


def _split(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _split_commas(value: object) -> object:
    return _split(value) if isinstance(value, str) else value


def _parse_networks(value: object) -> object:
    return tuple(ip_network(part, strict=False) for part in _split(value)) if isinstance(value, str) else value


def _random_secret() -> SecretStr:
    return SecretStr(secrets.token_urlsafe(48))


def _check_header_secret(value: SecretStr) -> SecretStr:
    """Um espaço ou quebra de linha colado junto só apareceria depois, com o Asaas ou o Resend recusando tudo."""
    if re.search(r"[^!-~]", value.get_secret_value()):
        message = "o segredo só pode ter caracteres ASCII visíveis, sem espaços nem quebras de linha"
        raise ValueError(message)
    return value


def _check_database_url(value: SecretStr) -> SecretStr:
    message = "não é uma URL do PostgreSQL. Na senha, troque os caracteres especiais: %40 no lugar de @"
    try:
        given = conninfo_to_dict(value.get_secret_value())
    except psycopg.ProgrammingError:
        # A mensagem original repete um pedaço da URL, que pode ser a senha.
        raise ValueError(message) from None
    # Com um "@" solto na senha, o resto dela vira endereço e apareceria no erro de conexão.
    if any("@" in str(part) for name, part in given.items() if name not in {"user", "password"}):
        raise ValueError(message)
    return value


def _sender_address(sender: str) -> str:
    match = _NAMED_SENDER.fullmatch(sender)
    return match["address"] if match else sender


def _check_sender(value: str) -> str:
    """Um remetente malformado só apareceria quando o primeiro presente pago tentasse mandar os e-mails."""
    message = "use só o endereço ou o formato Nome <endereço>"
    if not value.isprintable():
        raise ValueError(message)
    try:
        _ = _emails.validate_python(_sender_address(value))
    except ValidationError:
        raise ValueError(message) from None
    return value


def _is_placeholder(sender: str) -> bool:
    """Domínios reservados para exemplos, como o do modelo do .env."""
    domain = _sender_address(sender).rpartition("@")[2].lower()
    return f".{domain}".endswith((".example", ".example.com"))


def _without_slash(url: str) -> str:
    return url.rstrip("/")


def _format_mobile(value: str) -> str:
    """As mesmas grafias que o build do site aceita em LEGAL_CONTACT_PHONE."""
    match = re.fullmatch(r"\(?([1-9][0-9])\)? ?(9[0-9]{4})[- ]?([0-9]{4})", value.strip())
    if match is None:
        message = "deve ser um celular com DDD, como (21) 91234-5678"
        raise ValueError(message)
    area, prefix, suffix = match.groups()
    return f"({area}) {prefix}-{suffix}"


HeaderSecret = Annotated[SecretStr, AfterValidator(_check_header_secret)]
DatabaseUrl = Annotated[SecretStr, AfterValidator(_check_database_url)]
Sender = Annotated[str, StringConstraints(max_length=320), AfterValidator(_check_sender)]
Mobile = Annotated[str, AfterValidator(_format_mobile)]
SiteUrl = Annotated[
    str, StringConstraints(pattern=r"^https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?$"), AfterValidator(_without_slash)
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NOSSAFASE_",
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        env_ignore_empty=True,
    )

    environment: Environment = Environment.DEVELOPMENT
    host: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # O padrão é o banco do docker-compose.yml. Aponte direto para o PostgreSQL, e não para um PgBouncer.
    database_url: DatabaseUrl = SecretStr("postgresql://nossafase:nossafase@127.0.0.1:5432/nossafase")
    db_pool_min_size: Annotated[int, Field(ge=1, le=100)] = 2
    db_pool_max_size: Annotated[int, Field(ge=1, le=100)] = 10
    catalog_path: Path = _BACKEND_DIR / "data" / "catalog.json"
    event_info_path: Path = _BACKEND_DIR / "data" / "event_info.example.json"

    payment_provider: Literal["mock", "asaas"] = "mock"
    payment_min_charge: Money = Decimal("5.00")
    payment_min_installment: Money = Decimal("5.00")
    payment_max_installments: Annotated[int, Field(ge=1, le=MAX_INSTALLMENTS)] = MAX_INSTALLMENTS
    pix_automatic_enabled: bool | None = None
    pix_automatic_max_installments: Annotated[int, Field(ge=2, le=MAX_PIX_AUTOMATIC_INSTALLMENTS)] = (
        MAX_PIX_AUTOMATIC_INSTALLMENTS
    )
    asaas_base_url: Annotated[str, StringConstraints(pattern=r"^https?://[\w.:-]+$")] = "https://api-sandbox.asaas.com"
    asaas_api_key: HeaderSecret | None = None
    asaas_webhook_token: HeaderSecret = Field(default_factory=_random_secret)
    asaas_split: tuple[SplitRule, ...] = ()

    email_provider: Literal["mock", "resend"] = "mock"
    resend_api_key: HeaderSecret | None = None
    email_from: Sender = "Nossa Fase <lojinha@example.com>"
    couple_emails: Annotated[tuple[Email, ...], NoDecode, BeforeValidator(_split_commas)] = ()
    # Fica bem abaixo da cota do Resend, de que os recibos também dependem.
    boleto_emails_per_day: Annotated[int, Field(ge=1)] = 30
    # Os três vão no recibo do convidado: os links para o site e o contato, por e-mail e WhatsApp.
    site_url: SiteUrl | None = None
    contact_email: Email | None = None
    contact_phone: Mobile | None = None

    admin_auth_mode: Literal["dev", "otp"] = "dev"
    planner_emails: Annotated[tuple[Email, ...], NoDecode, BeforeValidator(_split_commas)] = ()

    whatsapp_provider: Literal["mock", "meta"] = "mock"
    meta_wa_token: HeaderSecret | None = None
    meta_wa_phone_id: Annotated[str | None, StringConstraints(pattern=r"^[0-9]{4,32}$")] = None
    meta_wa_app_secret: HeaderSecret | None = None
    meta_wa_verify_token: HeaderSecret | None = None

    idempotency_secret: SecretStr = Field(default_factory=_random_secret)
    cookie_secure: bool = False
    trusted_proxies: Annotated[tuple[Network, ...], NoDecode, BeforeValidator(_parse_networks)] = ()

    rate_limit_orders: Annotated[int, Field(ge=1)] = 10
    rate_limit_orders_window_seconds: Annotated[int, Field(ge=1)] = 600
    rate_limit_card_declines: Annotated[int, Field(ge=1)] = 30
    rate_limit_card_declines_window_seconds: Annotated[int, Field(ge=1)] = 600
    rate_limit_refunds: Annotated[int, Field(ge=1)] = 10
    rate_limit_refunds_window_seconds: Annotated[int, Field(ge=1)] = 600
    rate_limit_login: Annotated[int, Field(ge=1)] = 20
    rate_limit_login_window_seconds: Annotated[int, Field(ge=1)] = 600
    # Maior que o do login: várias famílias abrem o convite na mesma rede, e cada abertura pode contar.
    rate_limit_invite: Annotated[int, Field(ge=1)] = 60
    rate_limit_invite_window_seconds: Annotated[int, Field(ge=1)] = 600
    rate_limit_requests: Annotated[int, Field(ge=1)] = 240
    rate_limit_requests_window_seconds: Annotated[int, Field(ge=1)] = 60
    max_body_bytes: Annotated[int, Field(ge=1024)] = 32 * 1024
    max_import_bytes: Annotated[int, Field(ge=64 * 1024, le=10 * 1024 * 1024)] = 5 * 1024 * 1024

    sse_max_streams: Annotated[int, Field(ge=1)] = 200
    sse_max_streams_per_ip: Annotated[int, Field(ge=1)] = 6
    sse_max_seconds: Annotated[float, Field(gt=0)] = 600
    sse_ping_seconds: Annotated[float, Field(gt=0)] = 15

    message_max_length: Annotated[int, Field(ge=1, le=1000)] = 280
    nickname_max_length: Annotated[int, Field(ge=1, le=100)] = 40
    max_lines: Annotated[int, Field(ge=1, le=100)] = 20
    max_order_total: Money = Decimal("50000.00")

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @model_validator(mode="after")
    def _check_combinations(self) -> Self:
        problems = [
            *self._payment_problems(),
            *self._email_problems(),
            *self._admin_problems(),
            *self._whatsapp_problems(),
        ]
        if self.db_pool_min_size > self.db_pool_max_size:
            problems.append("DB_POOL_MIN_SIZE não pode passar de DB_POOL_MAX_SIZE")
        if _is_short(self.asaas_webhook_token, _MIN_SECRET_LENGTH):
            problems.append(f"ASAAS_WEBHOOK_TOKEN precisa de pelo menos {_MIN_SECRET_LENGTH} caracteres")
        if self.is_production:
            problems += self._production_problems()
        if problems:
            raise ValueError("configuração inválida: " + "; ".join(problems))
        return self

    def _payment_problems(self) -> list[str]:
        problems: list[str] = []
        if self.payment_provider == "asaas" and _is_short(self.asaas_api_key, _MIN_API_KEY_LENGTH):
            problems.append("PAYMENT_PROVIDER=asaas exige ASAAS_API_KEY")
        if sum(rule.percentual_value or 0 for rule in self.asaas_split) > _FULL_PERCENT:
            problems.append("a soma dos percentuais de ASAAS_SPLIT passa de 100")
        return problems

    def _email_problems(self) -> list[str]:
        if self.email_provider == "resend" and _is_short(self.resend_api_key, _MIN_API_KEY_LENGTH):
            return ["EMAIL_PROVIDER=resend exige RESEND_API_KEY"]
        return []

    def _admin_problems(self) -> list[str]:
        problems: list[str] = []
        couple = {email.strip().lower() for email in self.couple_emails}
        planner = {email.strip().lower() for email in self.planner_emails}
        if couple & planner:
            problems.append("o mesmo e-mail não pode estar em COUPLE_EMAILS e PLANNER_EMAILS")
        if self.admin_auth_mode == "otp" and not (couple or planner):
            problems.append("ADMIN_AUTH_MODE=otp exige COUPLE_EMAILS ou PLANNER_EMAILS")
        return problems

    def _whatsapp_problems(self) -> list[str]:
        if self.whatsapp_provider != "meta":
            return []
        problems: list[str] = []
        if _is_short(self.meta_wa_token, _MIN_API_KEY_LENGTH):
            problems.append("WHATSAPP_PROVIDER=meta exige META_WA_TOKEN")
        if not self.meta_wa_phone_id:
            problems.append("WHATSAPP_PROVIDER=meta exige META_WA_PHONE_ID")
        if _is_short(self.meta_wa_app_secret, _MIN_API_KEY_LENGTH):
            problems.append("WHATSAPP_PROVIDER=meta exige META_WA_APP_SECRET")
        if _is_short(self.meta_wa_verify_token, _MIN_API_KEY_LENGTH):
            problems.append("WHATSAPP_PROVIDER=meta exige META_WA_VERIFY_TOKEN")
        return problems

    def _production_problems(self) -> list[str]:
        given = self.model_fields_set
        sslmode = conninfo_to_dict(self.database_url.get_secret_value()).get("sslmode")
        rules = (
            ("database_url" not in given, "DATABASE_URL é obrigatório em produção: o padrão é o banco local"),
            (sslmode not in _ENCRYPTED, "DATABASE_URL precisa de sslmode=require ou mais forte em produção"),
            (self.payment_provider == "mock", "PAYMENT_PROVIDER=mock é proibido em produção"),
            (self.email_provider == "mock", "EMAIL_PROVIDER=mock é proibido em produção"),
            (self.admin_auth_mode == "dev", "ADMIN_AUTH_MODE=dev é proibido em produção"),
            (not self.cookie_secure, "COOKIE_SECURE=true é obrigatório em produção"),
            (not self.asaas_base_url.startswith("https://"), "ASAAS_BASE_URL precisa ser https em produção"),
            ("asaas_base_url" not in given, "ASAAS_BASE_URL é obrigatório em produção: o padrão é o sandbox"),
            (
                not self.trusted_proxies,
                "TRUSTED_PROXIES é obrigatório em produção: sem ele, todos os convidados dividem um só limite",
            ),
            (
                any(network.prefixlen < _WIDEST_PROXY_PREFIX for network in self.trusted_proxies),
                "TRUSTED_PROXIES não pode confiar em qualquer origem em produção",
            ),
            (not self.couple_emails, "COUPLE_EMAILS é obrigatório em produção"),
            ("email_from" not in given, "EMAIL_FROM é obrigatório em produção"),
            (_is_placeholder(self.email_from), "EMAIL_FROM ainda usa o domínio de exemplo"),
            (self.site_url is not None and not self.site_url.startswith("https://"), "SITE_URL precisa ser https"),
            ("asaas_webhook_token" not in given, "ASAAS_WEBHOOK_TOKEN é obrigatório em produção"),
            (
                "event_info_path" not in given,
                "EVENT_INFO_PATH é obrigatório em produção: o padrão usa dados de exemplo",
            ),
            (
                "idempotency_secret" not in given or _is_short(self.idempotency_secret, _MIN_SECRET_LENGTH),
                f"IDEMPOTENCY_SECRET precisa de pelo menos {_MIN_SECRET_LENGTH} caracteres em produção",
            ),
        )
        return [message for failed, message in rules if failed]


def _is_short(secret: SecretStr | None, minimum: int) -> bool:
    return secret is None or len(secret.get_secret_value().strip()) < minimum
