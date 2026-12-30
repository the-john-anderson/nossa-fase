from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final

from fastapi import FastAPI

from app.api.middleware import (
    BodyLimitMiddleware,
    RateLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from app.api.openapi import complete_openapi
from app.api.problems import install_error_handlers
from app.api.routers.admin import build_admin_router
from app.api.routers.admin_auth import build_admin_auth_router
from app.api.routers.buyers import build_admin_buyers_router
from app.api.routers.checkin import build_admin_checkin_router, build_checkin_router
from app.api.routers.guests import build_admin_guests_router
from app.api.routers.invite import build_invite_router
from app.api.routers.orders import build_dev_router, build_orders_router
from app.api.routers.public import build_public_router
from app.api.routers.refunds import build_admin_refunds_router, build_refunds_router
from app.api.routers.whatsapp import build_admin_whatsapp_router, build_whatsapp_webhook_router

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from app.api.services import Services

# A Meta junta avisos em lotes de até 3 MB. Recusar um por tamanho perderia todos os avisos dele, inclusive um PARAR.
_MAX_WHATSAPP_WEBHOOK_BYTES: Final = 3 * 1024 * 1024


def create_app(services: Services) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        async with services.lifespan():
            yield

    options = services.options
    app = FastAPI(
        title="Nossa Fase",
        version="1.0.0",
        lifespan=lifespan,
        openapi_url="/api/openapi.json" if options.docs_enabled else None,
        docs_url="/api/docs" if options.docs_enabled else None,
        redoc_url=None,
        redirect_slashes=False,
        # A telemetria embutida exportaria mensagens de exceção sem passar pela nossa redação.
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    install_error_handlers(app)
    app.include_router(build_public_router(services), prefix="/api")
    app.include_router(build_orders_router(services), prefix="/api")
    app.include_router(build_refunds_router(services), prefix="/api")
    app.include_router(build_invite_router(services), prefix="/api")
    app.include_router(build_checkin_router(services), prefix="/api")
    app.include_router(build_admin_auth_router(services), prefix="/api")
    app.include_router(build_admin_router(services), prefix="/api")
    app.include_router(build_admin_buyers_router(services), prefix="/api")
    app.include_router(build_admin_guests_router(services), prefix="/api")
    app.include_router(build_admin_whatsapp_router(services), prefix="/api")
    app.include_router(build_admin_checkin_router(services), prefix="/api")
    app.include_router(build_admin_refunds_router(services), prefix="/api")
    app.include_router(build_whatsapp_webhook_router(services), prefix="/api")
    if options.dev_routes_enabled:
        app.include_router(build_dev_router(services), prefix="/api")
    if options.docs_enabled:
        complete_openapi(app)
    # O último adicionado é o mais externo.
    app.add_middleware(
        BodyLimitMiddleware,
        max_bytes=options.max_body_bytes,
        path_limits={
            "/api/admin/guests/import/preview": options.max_import_bytes,
            "/api/admin/guests/import/commit": options.max_import_bytes,
            "/api/webhooks/whatsapp": _MAX_WHATSAPP_WEBHOOK_BYTES,
        },
    )
    app.add_middleware(
        RateLimitMiddleware, limits=services.rate_limits, is_known_uncharged=services.checkout.is_known_uncharged
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware, resolve_client_ip=services.resolve_client_ip)
    return app
