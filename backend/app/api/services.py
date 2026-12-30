"""Tudo que as rotas precisam, montado na inicialização e recebido por parâmetro."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from starlette.datastructures import Headers

from app.domain.models import Catalog, PaymentCapabilities, PaymentEvent
from app.domain.whatsapp import WhatsAppWebhookPayload

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from pydantic import SecretStr

    from app.api.order_events import OrderStreams
    from app.application.admin import AdminService
    from app.application.admin_login import AdminLoginService
    from app.application.buyers import BuyerService
    from app.application.checkin import CheckinService
    from app.application.checkout import CheckoutService, OrderLimits
    from app.application.code_recovery import CodeRecovery
    from app.application.guests import GuestService
    from app.application.invite import InviteService
    from app.application.mural import MuralService
    from app.application.orders import OrderQueries
    from app.application.payment_events import PaymentEventService
    from app.application.refunds import RefundService
    from app.application.whatsapp import WhatsAppService
    from app.infra.security.rate_limit import ClientLimiter

type ClientIpResolver = Callable[[str | None, Headers], str]
type WebhookParser = Callable[[bytes], PaymentEvent]
type WhatsAppWebhookParser = Callable[[bytes], WhatsAppWebhookPayload]


@dataclass(frozen=True, slots=True)
class ApiOptions:
    cookie_secure: bool
    docs_enabled: bool
    dev_routes_enabled: bool
    max_body_bytes: int
    max_import_bytes: int
    webhook_token: SecretStr
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None


@dataclass(frozen=True, slots=True)
class RateLimits:
    """Por cliente: um limite geral e quatro estritos, para pedidos, devoluções, login do painel e convite."""

    requests: ClientLimiter
    orders: ClientLimiter
    refunds: ClientLimiter
    login: ClientLimiter
    invite: ClientLimiter


@dataclass(frozen=True, slots=True)
class Services:
    options: ApiOptions
    catalog: Catalog
    limits: OrderLimits
    capabilities: PaymentCapabilities
    checkout: CheckoutService
    order_queries: OrderQueries
    order_streams: OrderStreams
    payment_events: PaymentEventService
    code_recovery: CodeRecovery
    refunds: RefundService
    mural: MuralService
    admin: AdminService
    admin_login: AdminLoginService
    buyers: BuyerService
    guests: GuestService
    invite: InviteService
    whatsapp: WhatsAppService
    checkin: CheckinService
    parse_webhook: WebhookParser
    parse_whatsapp_webhook: WhatsAppWebhookParser
    resolve_client_ip: ClientIpResolver
    rate_limits: RateLimits
    is_ready: Callable[[], Awaitable[bool]]
    lifespan: Callable[[], AbstractAsyncContextManager[None]]
