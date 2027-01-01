"""Validação HMAC (X-Hub-Signature-256) e parser do webhook da Meta WhatsApp Cloud API."""

import hashlib
import hmac
import logging
import re
from typing import Annotated, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.domain.errors import InvalidInputError
from app.domain.whatsapp import (
    WhatsAppMessageId,
    WhatsAppMessageStatus,
    WhatsAppStatusUpdate,
    WhatsAppWebhookPayload,
)

logger = logging.getLogger(__name__)

_SIGNATURE_PREFIX: Final = "sha256="
_NON_DIGITS: Final = re.compile(r"\D+")
_OPT_OUT_RE: Final = re.compile(r"(?:^|\b)(?:PARAR|STOP|CANCELAR\s+MENSAGENS)(?:\b|$)", re.IGNORECASE)
_STATUS_MAP: Final[dict[str, WhatsAppMessageStatus]] = {
    "sent": WhatsAppMessageStatus.SENT,
    "delivered": WhatsAppMessageStatus.DELIVERED,
    "read": WhatsAppMessageStatus.READ,
    "failed": WhatsAppMessageStatus.FAILED,
}
_BR_COUNTRY: Final = "55"
_BR_LOCAL_LENGTHS: Final = frozenset({10, 11})
_BR_E164_LENGTHS: Final = frozenset({12, 13})
_BR_TEN_DIGITS: Final = 10
_BR_ELEVEN_DIGITS: Final = 11


class _MetaModel(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
        json_schema_extra={"additionalProperties": False},
    )


# Os modelos do parser não limitam textos nem listas: a validação vale para o lote inteiro, então um limite estourado
# descartaria também o PARAR que veio junto. O tamanho já foi limitado pelo middleware e a assinatura, conferida.
class _WebhookError(_MetaModel):
    code: int | None = None


class _WebhookStatus(_MetaModel):
    id: str
    status: str
    biz_opaque_callback_data: str | None = None
    errors: tuple[_WebhookError, ...] = ()


class _WebhookText(_MetaModel):
    body: str = ""


class _WebhookButton(_MetaModel):
    text: str = ""


class _WebhookButtonReply(_MetaModel):
    title: str = ""


class _WebhookInteractive(_MetaModel):
    button_reply: _WebhookButtonReply | None = None


class _WebhookMessage(_MetaModel):
    sender: Annotated[str, Field(default="", alias="from")]
    text: _WebhookText | None = None
    button: _WebhookButton | None = None
    interactive: _WebhookInteractive | None = None


class _WebhookValue(_MetaModel):
    statuses: tuple[_WebhookStatus, ...] = ()
    messages: tuple[_WebhookMessage, ...] = ()


class _WebhookChange(_MetaModel):
    value: _WebhookValue | None = None


class _WebhookEntry(_MetaModel):
    changes: tuple[_WebhookChange, ...] = ()


class _OpenApiChange(_MetaModel):
    field: Annotated[str, Field(max_length=32)] = ""


class _OpenApiEntry(_MetaModel):
    id: Annotated[str, Field(max_length=64)] = ""
    changes: Annotated[tuple[_OpenApiChange, ...], Field(max_length=2)] = ()


class MetaWhatsAppWebhookEnvelope(_MetaModel):
    """Envelope publicado no OpenAPI; o parser valida toda a árvore `value.statuses`/`value.messages` em runtime."""

    object: Annotated[str, Field(max_length=64)] = ""
    entry: Annotated[tuple[_OpenApiEntry, ...], Field(max_length=2)] = ()


class MetaWhatsAppWebhook(_MetaModel):
    object: str = ""
    entry: tuple[_WebhookEntry, ...] = ()


_adapter: TypeAdapter[MetaWhatsAppWebhook] = TypeAdapter(MetaWhatsAppWebhook)


def verify_meta_signature(body: bytes, signature_header: str | None, *, app_secret: bytes) -> bool:
    """Confere `X-Hub-Signature-256: sha256=<hex>` em tempo constante."""
    if not app_secret or not signature_header or not signature_header.startswith(_SIGNATURE_PREFIX):
        return False
    given = signature_header.removeprefix(_SIGNATURE_PREFIX)
    expected = hmac.new(app_secret, body, hashlib.sha256).hexdigest()
    # Em bytes: com texto fora do ASCII, `compare_digest` levanta TypeError.
    return hmac.compare_digest(given.encode(), expected.encode())


def parse_meta_webhook(body: bytes) -> WhatsAppWebhookPayload:
    try:
        parsed = _adapter.validate_json(body)
    except ValidationError as exc:
        fields = [".".join(map(str, error["loc"])) for error in exc.errors(include_input=False, include_url=False)]
        logger.warning("whatsapp_webhook_unreadable", extra={"fields": fields})
        raise InvalidInputError from exc

    statuses: list[WhatsAppStatusUpdate] = []
    opt_out_phones: list[str] = []
    seen_phones: set[str] = set()

    for entry in parsed.entry:
        for change in entry.changes:
            if change.value is None:
                continue
            _collect_statuses(change.value.statuses, statuses)
            _collect_opt_outs(change.value.messages, opt_out_phones, seen_phones)

    return WhatsAppWebhookPayload(status_updates=tuple(statuses), opt_out_phones=tuple(opt_out_phones))


def _collect_statuses(items: tuple[_WebhookStatus, ...], target: list[WhatsAppStatusUpdate]) -> None:
    for item in items:
        mapped = _STATUS_MAP.get(item.status.lower())
        if mapped is None or not item.id:
            continue
        detail = _format_status_error(item.errors) if mapped is WhatsAppMessageStatus.FAILED else None
        target.append(
            WhatsAppStatusUpdate(
                meta_message_id=item.id[:160],
                message_id=_our_message_id(item.biz_opaque_callback_data),
                status=mapped,
                error_detail=detail,
            )
        )


def _our_message_id(callback_data: str | None) -> WhatsAppMessageId | None:
    try:
        return WhatsAppMessageId(UUID(callback_data)) if callback_data else None
    except ValueError:
        return None


def _format_status_error(errors: tuple[_WebhookError, ...]) -> str | None:
    if not errors:
        return "delivery_failed"
    first = errors[0]
    if first.code is not None:
        return f"meta_error_{first.code}"
    return "delivery_failed"


def _collect_opt_outs(items: tuple[_WebhookMessage, ...], target: list[str], seen: set[str]) -> None:
    for message in items:
        text = _extract_message_text(message)
        if not text or not _OPT_OUT_RE.search(text):
            continue
        for candidate in _br_phone_candidates(message.sender):
            if candidate not in seen:
                seen.add(candidate)
                target.append(candidate)


def _extract_message_text(message: _WebhookMessage) -> str:
    if message.text is not None and message.text.body:
        return message.text.body.strip()
    if message.button is not None and message.button.text:
        return message.button.text.strip()
    if (
        message.interactive is not None
        and message.interactive.button_reply is not None
        and message.interactive.button_reply.title
    ):
        return message.interactive.button_reply.title.strip()
    return ""


def _br_phone_candidates(raw_phone: str) -> tuple[str, ...]:
    digits = _NON_DIGITS.sub("", raw_phone)
    if digits.startswith(_BR_COUNTRY) and len(digits) in _BR_E164_LENGTHS:
        local = digits[2:]
    elif len(digits) in _BR_LOCAL_LENGTHS:
        local = digits
    else:
        return ()
    if len(local) == _BR_TEN_DIGITS:
        return (local, f"{local[:2]}9{local[2:]}")
    if len(local) == _BR_ELEVEN_DIGITS and local[2] == "9":
        return (local, f"{local[:2]}{local[3:]}")
    return (local,)
