"""O que o FastAPI não deduz sozinho para o OpenAPI: erros RFC 9457, corpos lidos crus e credenciais."""

from typing import TYPE_CHECKING, Final, cast

from app.api.problems import PROBLEM_MEDIA_TYPE, STATUS_BY_SLUG, TITLES
from app.api.schemas import CloseRefund, HideEntry
from app.domain.checkin import CreateCheckinPin, SyncCheckinBatch, VerifyCheckinPin
from app.domain.guests import (
    CreateGuestFamily,
    CreateGuestMember,
    CreateRsvpRound,
    InviteEnter,
    PromoteBuyer,
    SubmitRsvp,
    UpdateEventSettings,
    UpdateGuestFamily,
    UpdateGuestMember,
)
from app.domain.models import AskRefund, PlaceOrder, PlaceQuadroOrder, RequestLoginCode, UpdateBuyer, VerifyLoginCode
from app.domain.whatsapp import DispatchWhatsAppCampaign
from app.infra.payments.asaas_schemas import AsaasWebhook
from app.infra.whatsapp.webhook import MetaWhatsAppWebhookEnvelope

if TYPE_CHECKING:
    from fastapi import FastAPI

type JsonObject = dict[str, object]
type Responses = dict[int | str, JsonObject]
type Paths = dict[str, dict[str, JsonObject]]

ADMIN: Final = "admin"
CHECKIN_SESSION: Final = "checkin_session"
GUEST_SESSION: Final = "guest_session"
ORDER_TOKEN: Final = "order_token"  # noqa: S105 - nome do esquema de segurança, não uma credencial
WEBHOOK_TOKEN: Final = "webhook_token"  # noqa: S105 - nome do esquema de segurança, não uma credencial
WHATSAPP_SIGNATURE: Final = "whatsapp_signature"

_SECURITY_SCHEMES: Final[JsonObject] = {
    ADMIN: {"type": "apiKey", "in": "cookie", "name": "nossafase_admin_session"},
    CHECKIN_SESSION: {"type": "apiKey", "in": "cookie", "name": "nossafase_checkin_session"},
    GUEST_SESSION: {"type": "apiKey", "in": "cookie", "name": "nossafase_guest_session"},
    ORDER_TOKEN: {"type": "apiKey", "in": "cookie", "name": "order_token"},
    WEBHOOK_TOKEN: {"type": "apiKey", "in": "header", "name": "asaas-access-token"},
    WHATSAPP_SIGNATURE: {"type": "apiKey", "in": "header", "name": "x-hub-signature-256"},
}
_TEXT: Final[JsonObject] = {"type": "string"}
_PROBLEM_FIELDS: Final[JsonObject] = {
    "type": {"type": "string", "pattern": "^urn:nossafase:error:[a-z-]+$"},
    "title": _TEXT,
    "status": {"type": "integer", "minimum": 400, "maximum": 599},
    "detail": _TEXT,
    "instance": _TEXT,
    "request_id": _TEXT,
    "trace_id": _TEXT,
}
_PROBLEM: Final[JsonObject] = {
    "type": "object",
    "additionalProperties": False,
    "required": list(_PROBLEM_FIELDS),
    "properties": _PROBLEM_FIELDS
    | {
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["field", "message"],
                "properties": {"field": _TEXT, "message": _TEXT},
            },
        },
        "not_charged": {"type": "boolean", "const": True},
    },
}
_IDEMPOTENCY_KEY: Final[list[JsonObject]] = [
    {"name": "Idempotency-Key", "in": "header", "required": True, "schema": {"type": "string", "format": "uuid"}}
]
_JSON_BODIES: Final = (
    ("/api/orders", "post", PlaceOrder),
    ("/api/orders/quadro", "post", PlaceQuadroOrder),
    ("/api/refund-requests", "post", AskRefund),
    ("/api/invite/enter", "post", InviteEnter),
    ("/api/invite/rsvp", "put", SubmitRsvp),
    ("/api/admin/auth/request-code", "post", RequestLoginCode),
    ("/api/admin/auth/verify-code", "post", VerifyLoginCode),
    ("/api/admin/buyers/{buyer_id}", "patch", UpdateBuyer),
    ("/api/admin/buyers/{buyer_id}/promote", "post", PromoteBuyer),
    ("/api/admin/event-settings", "patch", UpdateEventSettings),
    ("/api/admin/rsvp-rounds", "post", CreateRsvpRound),
    ("/api/admin/guests/families", "post", CreateGuestFamily),
    ("/api/admin/guests/families/{family_id}", "patch", UpdateGuestFamily),
    ("/api/admin/guests/families/{family_id}/members", "post", CreateGuestMember),
    ("/api/admin/guests/members/{member_id}", "patch", UpdateGuestMember),
    ("/api/admin/mural/{entry_id}", "patch", HideEntry),
    ("/api/admin/refunds/{order_id}", "patch", CloseRefund),
    ("/api/admin/whatsapp/dispatch", "post", DispatchWhatsAppCampaign),
    ("/api/admin/checkin/pins", "post", CreateCheckinPin),
    ("/api/checkin/auth", "post", VerifyCheckinPin),
    ("/api/checkin/sync", "post", SyncCheckinBatch),
    ("/api/webhooks/asaas", "post", AsaasWebhook),
    ("/api/webhooks/whatsapp", "post", MetaWhatsAppWebhookEnvelope),
)
_BINARY_BODIES: Final = (
    "/api/admin/guests/import/preview",
    "/api/admin/guests/import/commit",
)


def problem(description: str) -> dict[str, object]:
    return {
        "description": description,
        "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }


def problems(*slugs: str) -> Responses:
    titles: dict[int, list[str]] = {}
    for slug in slugs:
        titles.setdefault(int(STATUS_BY_SLUG[slug]), []).append(TITLES[slug])
    return {status: problem(" / ".join(names)) for status, names in titles.items()}


def requires(scheme: str) -> dict[str, object]:
    return {"security": [{scheme: []}]}


def complete_openapi(app: FastAPI) -> None:
    schema = app.openapi()
    paths = cast("Paths", schema["paths"])
    components = cast("dict[str, JsonObject]", schema["components"])
    components["securitySchemes"] = _SECURITY_SCHEMES
    models = components["schemas"]
    models["Problem"] = _PROBLEM
    for path, method, model in _JSON_BODIES:
        body = cast("JsonObject", model.model_json_schema(ref_template="#/components/schemas/{model}"))
        models |= cast("JsonObject", body.pop("$defs", {}))
        models[model.__name__] = body
        reference = {"$ref": f"#/components/schemas/{model.__name__}"}
        paths[path][method]["requestBody"] = {"required": True, "content": {"application/json": {"schema": reference}}}
    for path in _BINARY_BODIES:
        paths[path]["post"]["requestBody"] = {
            "required": True,
            "content": {
                "text/csv": {"schema": {"type": "string", "format": "binary"}},
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                },
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    # Na rota ele é opcional só para que a falta dele responda 400 com o nosso erro.
    for path in ("/api/orders", "/api/orders/quadro"):
        paths[path]["post"]["parameters"] = _IDEMPOTENCY_KEY
    _drop_default_validation_error(paths, models)


def _drop_default_validation_error(paths: Paths, models: JsonObject) -> None:
    """O FastAPI anuncia um formato de 422 que esta API nunca devolve."""
    for operations in paths.values():
        for operation in operations.values():
            responses = cast("JsonObject", operation["responses"])
            if "HTTPValidationError" in str(responses.get("422")):
                del responses["422"]
    for name in ("HTTPValidationError", "ValidationError"):
        _ = models.pop(name, None)
