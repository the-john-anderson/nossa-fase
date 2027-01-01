import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, override

import httpx
import pytest
from hypothesis import HealthCheck, settings
from pydantic import SecretStr

from app.api.application import create_app
from app.api.order_events import OrderStreams
from app.api.routers.admin import ADMIN_SESSION_COOKIE
from app.api.services import ApiOptions, RateLimits, Services
from app.application.admin import AdminService
from app.application.admin_login import AdminLoginService
from app.application.buyers import BuyerService
from app.application.card_capture import CardCaptureWorker, CardQueue
from app.application.checkin import CheckinService
from app.application.checkout import CardControls, CheckoutService, OrderLimits
from app.application.code_recovery import CodeRecovery
from app.application.guests import GuestService
from app.application.invite import InviteService
from app.application.keyed_lock import KeyedLock
from app.application.mural import MuralService
from app.application.orders import OrderQueries
from app.application.payment_events import PaymentEventService
from app.application.pix_automatic_worker import PixAutomaticSignal, PixAutomaticWorker
from app.application.refund_worker import RefundWorker
from app.application.refunds import RefundService
from app.application.whatsapp import WhatsAppService
from app.domain.models import (
    AdminIdentity,
    AdminRole,
    Catalog,
    EmailMessage,
    OrderId,
    PaymentCapabilities,
    PaymentEvent,
    PaymentMethod,
)
from app.infra.catalog import load_catalog
from app.infra.config import Settings
from app.infra.db.admin import PostgresAdminRepository
from app.infra.db.admin_login import PostgresAdminLoginRepository
from app.infra.db.buyers import PostgresBuyerRepository
from app.infra.db.checkin import PostgresCheckinRepository
from app.infra.db.database import Database
from app.infra.db.guests import PostgresGuestRepository
from app.infra.db.mural import PostgresMuralRepository
from app.infra.db.orders import PostgresOrderRepository
from app.infra.db.outbox import PostgresEmailOutbox
from app.infra.db.refunds import PostgresRefundRepository
from app.infra.db.whatsapp import PostgresWhatsAppRepository
from app.infra.email.composer import ThemedEmailComposer
from app.infra.event_info import load_event_info
from app.infra.notifier import InProcessNotifier
from app.infra.payments.mock import MockPaymentGateway
from app.infra.qrcode import SegnoQrCodeRenderer
from app.infra.security.rate_limit import ClientLimiter, SlidingWindowCardBrake, StreamSlots
from app.infra.spreadsheets import GuestSpreadsheetCodec
from app.infra.whatsapp.mock import MockWhatsAppGateway
from app.infra.whatsapp.webhook import parse_meta_webhook
from tests.factories import pix_payload
from tests.postgres import PostgresServer, running_server

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

    from fastapi import FastAPI
    from starlette.datastructures import Headers

ADMIN_SESSION: Final = "sessao-casal-de-teste"
PLANNER_SESSION: Final = "sessao-planner-de-teste"
ADMIN_EMAIL: Final = "noivos@example.com"
PLANNER_EMAIL: Final = "cerimonialista@example.com"
ADMIN_COOKIE: Final = {"Cookie": f"{ADMIN_SESSION_COOKIE}={ADMIN_SESSION}"}
PLANNER_COOKIE: Final = {"Cookie": f"{ADMIN_SESSION_COOKIE}={PLANNER_SESSION}"}
WEBHOOK_TOKEN: Final = "token-de-teste-com-mais-de-32-caracteres"
WHATSAPP_APP_SECRET: Final = "segredo-meta-whatsapp-de-teste-32c"
WHATSAPP_VERIFY_TOKEN: Final = "verify-meta-whatsapp-de-teste-32c"

# "ci" é determinístico; "dev" procura casos novos a cada execução. HYPOTHESIS_PROFILE escolhe à mão.
settings.register_profile(
    "ci", max_examples=100, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow]
)
settings.register_profile("dev", max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci" if os.environ.get("CI") else "dev"))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class SignalRecorder(InProcessNotifier):
    """O notificador de verdade, que também anota as chamadas e faz as vezes do worker de e-mail."""

    notified: list[OrderId] = field(default_factory=list)
    wakes: int = 0

    def __post_init__(self) -> None:
        super().__init__()

    @override
    def notify(self, order_id: OrderId) -> None:
        self.notified.append(order_id)
        super().notify(order_id)

    def wake(self) -> None:
        self.wakes += 1


@dataclass
class LoginMailSink:
    sent: list[EmailMessage] = field(default_factory=list)

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class _TestAdminLoginService(AdminLoginService):
    @override
    async def authenticate(self, token: str | None) -> AdminIdentity:
        if token == ADMIN_SESSION:
            return AdminIdentity(email=ADMIN_EMAIL, role=AdminRole.COUPLE)
        if token == PLANNER_SESSION:
            return AdminIdentity(email=PLANNER_EMAIL, role=AdminRole.PLANNER)
        return await super().authenticate(token)


@dataclass(frozen=True)
class World:
    """O backend montado com PostgreSQL de verdade, gateway mock e autenticação de teste."""

    app: FastAPI
    database: Database
    orders: PostgresOrderRepository
    outbox: PostgresEmailOutbox
    gateway: MockPaymentGateway
    checkout: CheckoutService
    payment_events: PaymentEventService
    code_recovery: CodeRecovery
    card_queue: CardQueue
    card_capture: CardCaptureWorker
    signals: SignalRecorder
    streams: OrderStreams
    rate_limits: RateLimits
    order_locks: KeyedLock[OrderId]
    admin: AdminService
    admin_login: AdminLoginService
    login_mail: LoginMailSink
    buyers: BuyerService
    guests: GuestService
    invite: InviteService
    whatsapp: WhatsAppService
    checkin: CheckinService
    refunds: PostgresRefundRepository
    refund_worker: RefundWorker
    pix_auto_worker: PixAutomaticWorker
    pix_auto_signal: PixAutomaticSignal


@pytest.fixture(scope="session")
def catalog() -> Catalog:
    return load_catalog(Settings().catalog_path)


@pytest.fixture(scope="session")
def capabilities() -> PaymentCapabilities:
    return default_capabilities()


def default_capabilities() -> PaymentCapabilities:
    config = Settings()
    return PaymentCapabilities(
        methods=tuple(PaymentMethod),
        min_charge=config.payment_min_charge,
        min_installment=config.payment_min_installment,
        max_installments=config.payment_max_installments,
        max_installments_other_brands=12,
        sandbox=True,
    )


@pytest.fixture(scope="session")
def postgres() -> Generator[PostgresServer]:
    with running_server() as server:
        yield server


@pytest.fixture
def database_url(postgres: PostgresServer) -> Generator[SecretStr]:
    with postgres.new_database() as url:
        yield url


@pytest.fixture
async def database(database_url: SecretStr) -> AsyncGenerator[Database]:
    opened = Database(database_url)
    await opened.open()
    yield opened
    await opened.close()


@pytest.fixture
def world(database: Database, catalog: Catalog, capabilities: PaymentCapabilities) -> World:
    return build_world(database, catalog, MockPaymentGateway(capabilities))


def build_world(
    database: Database,
    catalog: Catalog,
    gateway: MockPaymentGateway,
    *,
    docs_enabled: bool = False,
    card_brake: SlidingWindowCardBrake | None = None,
    boleto_emails_per_day: int | None = None,
) -> World:
    """Montar o OpenAPI custa dez vezes mais que o resto, então só o monta quem o testa."""
    config = Settings()
    signals = SignalRecorder()
    boleto_cap = config.boleto_emails_per_day if boleto_emails_per_day is None else boleto_emails_per_day
    orders = PostgresOrderRepository(database, boleto_emails_per_day=boleto_cap)
    limits = OrderLimits(
        message_max_length=config.message_max_length,
        nickname_max_length=config.nickname_max_length,
        max_lines=config.max_lines,
        max_order_total=config.max_order_total,
    )
    card_queue = CardQueue()
    checkout = CheckoutService(
        catalog=catalog,
        limits=limits,
        orders=orders,
        gateway=gateway,
        fingerprint_key=SecretStr("chave-de-teste"),
        card_controls=CardControls(
            brake=card_brake or SlidingWindowCardBrake(limit=1_000, window_seconds=60), queue=card_queue
        ),
    )
    payment_events = PaymentEventService(orders=orders, notifier=signals, email_worker=signals, pix_auto_worker=signals)
    code_recovery = CodeRecovery(checkout)
    card_capture = CardCaptureWorker(
        queue=card_queue,
        orders=orders,
        gateway=gateway,
        checkout=checkout,
        payment_events=payment_events,
        notifier=signals,
    )
    queries = OrderQueries(orders)
    order_locks: KeyedLock[OrderId] = KeyedLock()
    streams = OrderStreams(
        queries=queries, notifier=signals, slots=StreamSlots(total=4, per_client=2), max_seconds=30, ping_seconds=15
    )
    # Folgados: as rajadas dos testes saem do mesmo IP. Os limites têm testes próprios.
    rate_limits = RateLimits(
        requests=ClientLimiter(limit=10_000, window_seconds=60),
        orders=ClientLimiter(limit=1_000, window_seconds=60),
        refunds=ClientLimiter(limit=1_000, window_seconds=60),
        login=ClientLimiter(limit=1_000, window_seconds=60),
        invite=ClientLimiter(limit=1_000, window_seconds=60),
    )
    admin = AdminService(
        PostgresAdminRepository(database),
        order_locks=order_locks,
        orders=orders,
        gateway=gateway,
        notifier=signals,
        email_worker=signals,
    )
    login_mail = LoginMailSink()
    admin_login = _TestAdminLoginService(
        repository=PostgresAdminLoginRepository(database),
        composer=ThemedEmailComposer(couple_emails=(ADMIN_EMAIL,)),
        emails=login_mail,
        roles={ADMIN_EMAIL: AdminRole.COUPLE, PLANNER_EMAIL: AdminRole.PLANNER},
        secret=SecretStr("chave-de-teste-do-login"),
    )
    buyers = BuyerService(PostgresBuyerRepository(database))
    guest_repo = PostgresGuestRepository(database)
    guests = GuestService(guest_repo, GuestSpreadsheetCodec())
    qr = SegnoQrCodeRenderer()
    whatsapp = WhatsAppService(
        guests=guest_repo,
        messages=PostgresWhatsAppRepository(database),
        gateway=MockWhatsAppGateway(),
        qr=qr,
        provider="mock",
        site_url="https://nossafase.live",
    )
    invite = InviteService(
        guests=guest_repo,
        qr=qr,
        event_info=load_event_info(config.event_info_path),
        secret=SecretStr("chave-de-teste-do-convite"),
        on_decline_notices=whatsapp.request_decline_alert,
    )
    checkin = CheckinService(
        repository=PostgresCheckinRepository(database),
        secret=SecretStr("chave-de-teste-do-checkin"),
    )
    refunds = PostgresRefundRepository(database)
    refund_worker = RefundWorker(orders=orders, refunds=refunds, gateway=gateway, email_worker=signals)
    pix_auto_signal = PixAutomaticSignal()
    pix_auto_worker = PixAutomaticWorker(
        signal=pix_auto_signal, orders=orders, gateway=gateway, payment_events=payment_events, notifier=signals
    )
    services = Services(
        options=ApiOptions(
            cookie_secure=False,
            docs_enabled=docs_enabled,
            dev_routes_enabled=True,
            max_body_bytes=config.max_body_bytes,
            max_import_bytes=config.max_import_bytes,
            webhook_token=SecretStr(WEBHOOK_TOKEN),
            whatsapp_app_secret=SecretStr(WHATSAPP_APP_SECRET),
            whatsapp_verify_token=SecretStr(WHATSAPP_VERIFY_TOKEN),
        ),
        catalog=catalog,
        limits=limits,
        capabilities=gateway.capabilities,
        checkout=checkout,
        order_queries=queries,
        order_streams=streams,
        payment_events=payment_events,
        code_recovery=code_recovery,
        refunds=RefundService(orders=orders, refunds=refunds, email_worker=signals, refund_worker=signals),
        mural=MuralService(PostgresMuralRepository(database)),
        admin=admin,
        admin_login=admin_login,
        buyers=buyers,
        guests=guests,
        invite=invite,
        whatsapp=whatsapp,
        checkin=checkin,
        parse_webhook=PaymentEvent.model_validate_json,
        parse_whatsapp_webhook=parse_meta_webhook,
        resolve_client_ip=_peer_ip,
        rate_limits=rate_limits,
        is_ready=database.is_ready,
        lifespan=_no_lifespan,
    )
    return World(
        app=create_app(services),
        database=database,
        orders=orders,
        outbox=PostgresEmailOutbox(database),
        gateway=gateway,
        checkout=checkout,
        payment_events=payment_events,
        code_recovery=code_recovery,
        card_queue=card_queue,
        card_capture=card_capture,
        signals=signals,
        streams=streams,
        rate_limits=rate_limits,
        order_locks=order_locks,
        admin=admin,
        admin_login=admin_login,
        login_mail=login_mail,
        buyers=buyers,
        guests=guests,
        invite=invite,
        whatsapp=whatsapp,
        checkin=checkin,
        refunds=refunds,
        refund_worker=refund_worker,
        pix_auto_worker=pix_auto_worker,
        pix_auto_signal=pix_auto_signal,
    )


@pytest.fixture
async def client(world: World) -> AsyncGenerator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=world.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as opened:
        yield opened


def _peer_ip(peer: str | None, _headers: Headers) -> str:
    return peer or ""


@asynccontextmanager
async def _no_lifespan() -> AsyncGenerator[None]:
    yield


async def post_order(client: httpx.AsyncClient, key: str, **changes: object) -> httpx.Response:
    return await client.post("/api/orders", json=pix_payload(**changes), headers={"Idempotency-Key": key})
