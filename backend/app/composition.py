"""Monta o backend a partir da configuração. É o único lugar que escolhe entre serviços reais e simulados."""

import asyncio
import logging
import signal
import threading
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING, Final, cast

import httpx
from pydantic import SecretStr

from app.api.order_events import OrderStreams
from app.api.services import ApiOptions, ClientIpResolver, RateLimits, Services
from app.application.admin import AdminService
from app.application.admin_login import DEV_ADMIN_IDENTITY, AdminLoginService
from app.application.buyers import BuyerService
from app.application.card_capture import CardCaptureWorker, CardQueue
from app.application.checkin import CheckinService
from app.application.checkout import CardControls, CheckoutService, OrderLimits
from app.application.code_recovery import CodeRecovery
from app.application.email_worker import EmailOutboxWorker
from app.application.guests import GuestService
from app.application.invite import InviteService
from app.application.keyed_lock import KeyedLock
from app.application.mural import MuralService
from app.application.order_sweeper import OrderSweeper
from app.application.orders import OrderQueries
from app.application.payment_events import PaymentEventService
from app.application.pix_automatic_worker import PixAutomaticSignal, PixAutomaticWorker
from app.application.refund_worker import RefundWorker
from app.application.refunds import RefundService
from app.application.whatsapp import WhatsAppService
from app.domain.models import MAX_INSTALLMENTS_OTHER_BRANDS, AdminRole, OrderId, PaymentCapabilities, PaymentMethod
from app.infra.catalog import load_catalog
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
from app.infra.email.services import MockEmailService, ResendEmailService
from app.infra.event_info import load_event_info
from app.infra.notifier import InProcessNotifier
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.payments.asaas_webhook import parse_webhook
from app.infra.payments.mock import MockPaymentGateway
from app.infra.qrcode import SegnoQrCodeRenderer
from app.infra.security.client_ip import resolve_client_ip
from app.infra.security.rate_limit import ClientLimiter, SlidingWindowCardBrake, StreamSlots
from app.infra.spreadsheets import GuestSpreadsheetCodec
from app.infra.whatsapp.meta import MetaWhatsAppGateway
from app.infra.whatsapp.mock import MockWhatsAppGateway
from app.infra.whatsapp.webhook import parse_meta_webhook

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Mapping
    from types import FrameType

    from starlette.datastructures import Headers

    from app.domain.ports import EmailService, PaymentGateway, WhatsAppGateway
    from app.infra.config import Settings

logger = logging.getLogger(__name__)

_RESTART_PAUSE_SECONDS: Final = 5.0
_STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)


def build_services(settings: Settings) -> Services:
    database = Database(settings.database_url, min_size=settings.db_pool_min_size, max_size=settings.db_pool_max_size)
    client = httpx.AsyncClient()
    catalog = load_catalog(settings.catalog_path)
    event_info = load_event_info(settings.event_info_path)
    orders = PostgresOrderRepository(database, boleto_emails_per_day=settings.boleto_emails_per_day)
    guest_repo = PostgresGuestRepository(database)
    notifier = InProcessNotifier()
    gateway = _build_gateway(settings, client)
    limits = OrderLimits(
        message_max_length=settings.message_max_length,
        nickname_max_length=settings.nickname_max_length,
        max_lines=settings.max_lines,
        max_order_total=settings.max_order_total,
    )
    card_queue = CardQueue()
    checkout = CheckoutService(
        catalog=catalog,
        limits=limits,
        orders=orders,
        gateway=gateway,
        fingerprint_key=settings.idempotency_secret,
        card_controls=CardControls(
            brake=SlidingWindowCardBrake(
                limit=settings.rate_limit_card_declines,
                window_seconds=settings.rate_limit_card_declines_window_seconds,
                # A mesma folga que um endereço já tem para fechar pedidos.
                client_limit=settings.rate_limit_orders,
            ),
            queue=card_queue,
        ),
    )
    # Uma só para a fila de e-mails e a anonimização: é ela que impede um e-mail com dados já apagados.
    order_locks: KeyedLock[OrderId] = KeyedLock()
    composer = ThemedEmailComposer(
        couple_emails=settings.couple_emails,
        site_url=settings.site_url,
        contact_email=settings.contact_email,
        contact_phone=settings.contact_phone,
    )
    email_service = _build_email_service(settings, client)
    email_worker = EmailOutboxWorker(
        outbox=PostgresEmailOutbox(database),
        orders=orders,
        composer=composer,
        service=email_service,
        order_locks=order_locks,
    )
    admin_login = _build_admin_login(settings, database=database, composer=composer, emails=email_service)
    refunds = PostgresRefundRepository(database)
    refund_worker = RefundWorker(orders=orders, refunds=refunds, gateway=gateway, email_worker=email_worker)
    sweeper = OrderSweeper(checkout=checkout, notifier=notifier, on_sweep=admin_login.forget_old)
    code_recovery = CodeRecovery(checkout)
    pix_auto_signal = PixAutomaticSignal()
    payment_events = PaymentEventService(
        orders=orders, notifier=notifier, email_worker=email_worker, pix_auto_worker=pix_auto_signal
    )
    pix_auto_worker = PixAutomaticWorker(
        signal=pix_auto_signal, orders=orders, gateway=gateway, payment_events=payment_events, notifier=notifier
    )
    card_capture = CardCaptureWorker(
        queue=card_queue,
        orders=orders,
        gateway=gateway,
        checkout=checkout,
        payment_events=payment_events,
        notifier=notifier,
    )
    queries = OrderQueries(orders)
    qr = SegnoQrCodeRenderer()
    whatsapp = WhatsAppService(
        guests=guest_repo,
        messages=PostgresWhatsAppRepository(database),
        gateway=_build_whatsapp_gateway(settings, client),
        qr=qr,
        provider=settings.whatsapp_provider,
        site_url=settings.site_url,
    )

    @asynccontextmanager
    async def lifespan() -> AsyncGenerator[None]:
        async with client:
            await database.open()
            try:
                workers = {
                    "email_worker": email_worker.run,
                    "refund_worker": refund_worker.run,
                    "pix_automatic_worker": pix_auto_worker.run,
                    "order_sweeper": sweeper.run,
                    "code_recovery": code_recovery.run,
                    "card_capture": card_capture.run,
                    "admin_login": admin_login.run,
                    "whatsapp_decline_alerts": whatsapp.run_decline_alerts,
                }
                async with _background(workers):
                    with _on_stop_signal(notifier.close):
                        yield
                    notifier.close()
                    await whatsapp.finish_decline_alerts()
            finally:
                await database.close()

    return Services(
        options=ApiOptions(
            cookie_secure=settings.cookie_secure,
            docs_enabled=not settings.is_production,
            dev_routes_enabled=settings.payment_provider == "mock",
            max_body_bytes=settings.max_body_bytes,
            max_import_bytes=settings.max_import_bytes,
            webhook_token=settings.asaas_webhook_token,
            whatsapp_app_secret=settings.meta_wa_app_secret,
            whatsapp_verify_token=settings.meta_wa_verify_token,
        ),
        catalog=catalog,
        limits=limits,
        capabilities=gateway.capabilities,
        checkout=checkout,
        order_queries=queries,
        order_streams=OrderStreams(
            queries=queries,
            notifier=notifier,
            slots=StreamSlots(total=settings.sse_max_streams, per_client=settings.sse_max_streams_per_ip),
            max_seconds=settings.sse_max_seconds,
            ping_seconds=settings.sse_ping_seconds,
        ),
        payment_events=payment_events,
        code_recovery=code_recovery,
        refunds=RefundService(orders=orders, refunds=refunds, email_worker=email_worker, refund_worker=refund_worker),
        mural=MuralService(PostgresMuralRepository(database)),
        admin=AdminService(
            PostgresAdminRepository(database),
            order_locks=order_locks,
            orders=orders,
            gateway=gateway,
            notifier=notifier,
            email_worker=email_worker,
        ),
        admin_login=admin_login,
        buyers=BuyerService(PostgresBuyerRepository(database)),
        guests=GuestService(guest_repo, GuestSpreadsheetCodec()),
        invite=InviteService(
            guests=guest_repo,
            qr=qr,
            event_info=event_info,
            secret=settings.idempotency_secret,
            on_decline_notices=whatsapp.request_decline_alert,
        ),
        whatsapp=whatsapp,
        checkin=CheckinService(repository=PostgresCheckinRepository(database), secret=settings.idempotency_secret),
        parse_webhook=parse_webhook,
        parse_whatsapp_webhook=parse_meta_webhook,
        resolve_client_ip=_build_ip_resolver(settings),
        rate_limits=RateLimits(
            requests=ClientLimiter(
                limit=settings.rate_limit_requests, window_seconds=settings.rate_limit_requests_window_seconds
            ),
            orders=ClientLimiter(
                limit=settings.rate_limit_orders, window_seconds=settings.rate_limit_orders_window_seconds
            ),
            refunds=ClientLimiter(
                limit=settings.rate_limit_refunds, window_seconds=settings.rate_limit_refunds_window_seconds
            ),
            login=ClientLimiter(
                limit=settings.rate_limit_login, window_seconds=settings.rate_limit_login_window_seconds
            ),
            invite=ClientLimiter(
                limit=settings.rate_limit_invite, window_seconds=settings.rate_limit_invite_window_seconds
            ),
        ),
        is_ready=database.is_ready,
        lifespan=lifespan,
    )


def _build_gateway(settings: Settings, client: httpx.AsyncClient) -> PaymentGateway:
    is_mock = settings.payment_provider == "mock"
    capabilities = PaymentCapabilities(
        methods=_payment_methods(settings),
        min_charge=settings.payment_min_charge,
        min_installment=settings.payment_min_installment,
        max_installments=settings.payment_max_installments,
        max_installments_other_brands=min(settings.payment_max_installments, MAX_INSTALLMENTS_OTHER_BRANDS),
        pix_automatic_max_installments=settings.pix_automatic_max_installments,
        # Liga o botão "simular pagamento", que depende da rota de desenvolvimento e só existe com o mock.
        sandbox=is_mock,
    )
    if is_mock:
        return MockPaymentGateway(capabilities)
    return AsaasPaymentGateway(
        client=client,
        base_url=settings.asaas_base_url,
        api_key=settings.asaas_api_key or SecretStr(""),
        capabilities=capabilities,
        split=settings.asaas_split,
    )


def _payment_methods(settings: Settings) -> tuple[PaymentMethod, ...]:
    # O repasse de valor fixo é por cobrança, e com dois cartões há duas: sairia em dobro.
    has_fixed_split = any(rule.fixed_value is not None for rule in settings.asaas_split)
    # O Asaas não permite split no QR imediato do Pix Automático; e em produção precisa ser ligado explicitamente.
    pix_auto_wanted = (
        settings.pix_automatic_enabled
        if settings.pix_automatic_enabled is not None
        else settings.payment_provider == "mock"
    )
    pix_auto_ok = pix_auto_wanted and not settings.asaas_split
    return tuple(
        method
        for method in PaymentMethod
        if (method is not PaymentMethod.TWO_CARDS or not has_fixed_split)
        and (method is not PaymentMethod.PIX_AUTOMATIC or pix_auto_ok)
    )


def _build_email_service(settings: Settings, client: httpx.AsyncClient) -> EmailService:
    if settings.email_provider == "mock":
        return MockEmailService()
    return ResendEmailService(
        client=client, api_key=settings.resend_api_key or SecretStr(""), sender=settings.email_from
    )


def _build_whatsapp_gateway(settings: Settings, client: httpx.AsyncClient) -> WhatsAppGateway:
    if settings.whatsapp_provider == "mock":
        return MockWhatsAppGateway()
    return MetaWhatsAppGateway(
        client=client,
        token=settings.meta_wa_token or SecretStr(""),
        phone_id=settings.meta_wa_phone_id or "",
    )


def _build_admin_login(
    settings: Settings, *, database: Database, composer: ThemedEmailComposer, emails: EmailService
) -> AdminLoginService:
    roles = {
        **dict.fromkeys(settings.couple_emails, AdminRole.COUPLE),
        **dict.fromkeys(settings.planner_emails, AdminRole.PLANNER),
    }
    always = DEV_ADMIN_IDENTITY if settings.admin_auth_mode == "dev" else None
    return AdminLoginService(
        repository=PostgresAdminLoginRepository(database),
        composer=composer,
        emails=emails,
        roles=roles,
        secret=settings.idempotency_secret,
        always=always,
    )


def _build_ip_resolver(settings: Settings) -> ClientIpResolver:
    def resolve(peer: str | None, headers: Headers) -> str:
        return resolve_client_ip(
            peer,
            cf_connecting_ip=headers.get("cf-connecting-ip"),
            # Um cabeçalho repetido vale como lista: juntar mantém o valor do proxy mais próximo no fim.
            forwarded_for=",".join(headers.getlist("x-forwarded-for")),
            trusted=settings.trusted_proxies,
        )

    return resolve


@asynccontextmanager
async def _background(workers: Mapping[str, Callable[[], Awaitable[None]]]) -> AsyncGenerator[None]:
    tasks = [asyncio.create_task(_keep_running(name, work), name=name) for name, work in workers.items()]
    try:
        yield
    finally:
        for task in tasks:
            _ = task.cancel()
        _ = await asyncio.wait(tasks)


async def _keep_running(name: str, work: Callable[[], Awaitable[None]]) -> None:
    """Um defeito inesperado em uma rodada não pode calar a tarefa até o próximo deploy."""
    while True:
        (error,) = await asyncio.gather(work(), return_exceptions=True)
        logger.critical("background_task_crashed", exc_info=error, extra={"task": name})
        await asyncio.sleep(_RESTART_PAUSE_SECONDS)


@contextmanager
def _on_stop_signal(stop: Callable[[], None]) -> Generator[None]:
    """O uvicorn só avisa o app depois que as conexões fecham; sem isto, um SSE aberto atrasaria o desligamento."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    loop = asyncio.get_running_loop()
    previous = {number: signal.getsignal(number) for number in _STOP_SIGNALS}

    def handle(number: int, frame: FrameType | None) -> None:
        _ = loop.call_soon_threadsafe(stop)
        handler = previous[signal.Signals(number)]
        if callable(handler):
            cast("Callable[[int, FrameType | None], None]", handler)(number, frame)

    for number in _STOP_SIGNALS:
        _ = signal.signal(number, handle)
    try:
        yield
    finally:
        for number, handler in previous.items():
            _ = signal.signal(number, handler)
