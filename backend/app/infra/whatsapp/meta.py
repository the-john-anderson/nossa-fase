"""Cliente HTTP para a WhatsApp Cloud API da Meta."""

import logging
from typing import TYPE_CHECKING, Final

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from app.domain.errors import WhatsAppDeliveryError
from app.domain.whatsapp import WhatsAppSendRequest, WhatsAppSendResult
from app.infra.json_body import encode_json

if TYPE_CHECKING:
    from pydantic import SecretStr

logger = logging.getLogger(__name__)

_GRAPH_BASE_URL: Final = "https://graph.facebook.com/v21.0"
_USER_AGENT: Final = "nossa-fase/1.0"
_TIMEOUT: Final = httpx.Timeout(15.0, connect=5.0)
_LANGUAGE_CODE: Final = "pt_BR"


class _MetaMessageId(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    id: str


class _MetaSendResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    messages: tuple[_MetaMessageId, ...] = ()


class _MetaMediaResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    id: str


class _MetaErrorDetail(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    code: int | None = None


class _MetaErrorBody(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    error: _MetaErrorDetail | None = None


_send_response: TypeAdapter[_MetaSendResponse] = TypeAdapter(_MetaSendResponse)
_media_response: TypeAdapter[_MetaMediaResponse] = TypeAdapter(_MetaMediaResponse)
_error_body: TypeAdapter[_MetaErrorBody] = TypeAdapter(_MetaErrorBody)


class MetaWhatsAppGateway:
    def __init__(self, *, client: httpx.AsyncClient, token: SecretStr, phone_id: str) -> None:
        self._client: httpx.AsyncClient = client
        self._token: SecretStr = token
        self._phone_id: str = phone_id

    async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
        media_id: str | None = None
        if request.header_image_png is not None:
            media_id = await self._upload_qr_png(request.header_image_png)
        components = _build_components(request, media_id=media_id)
        payload: dict[str, object] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": f"55{request.phone}",
            "type": "template",
            # Volta em cada aviso de entrega desta mensagem.
            "biz_opaque_callback_data": str(request.message_id),
            "template": {
                "name": request.template_name.value,
                "language": {"code": _LANGUAGE_CODE},
                "components": components,
            },
        }
        headers = {
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        }
        url = f"{_GRAPH_BASE_URL}/{self._phone_id}/messages"
        try:
            response = await self._client.post(url, content=encode_json(payload), headers=headers, timeout=_TIMEOUT)
        except httpx.RequestError as exc:
            logger.warning("meta_whatsapp_request_failed", extra={"error": type(exc).__name__})
            raise WhatsAppDeliveryError(type(exc).__name__) from exc
        if not response.is_success:
            reason = _error_reason(response)
            logger.warning("meta_whatsapp_rejected", extra={"status": response.status_code, "reason": reason})
            raise WhatsAppDeliveryError(reason)
        return _parse_send_result(response.content)

    async def _upload_qr_png(self, png_bytes: bytes) -> str:
        url = f"{_GRAPH_BASE_URL}/{self._phone_id}/media"
        headers = {
            "Authorization": f"Bearer {self._token.get_secret_value()}",
            "User-Agent": _USER_AGENT,
        }
        try:
            response = await self._client.post(
                url,
                data={"messaging_product": "whatsapp", "type": "image/png"},
                files={"file": ("qrcode.png", png_bytes, "image/png")},
                headers=headers,
                timeout=_TIMEOUT,
            )
        except httpx.RequestError as exc:
            logger.warning("meta_whatsapp_media_failed", extra={"error": type(exc).__name__})
            reason = f"media_{type(exc).__name__}"
            raise WhatsAppDeliveryError(reason) from exc
        if not response.is_success:
            reason = _error_reason(response)
            logger.warning("meta_whatsapp_media_rejected", extra={"status": response.status_code, "reason": reason})
            media_reason = f"media_{reason}"
            raise WhatsAppDeliveryError(media_reason)
        try:
            parsed = _media_response.validate_json(response.content)
        except ValidationError as exc:
            reason = "invalid_media_response"
            raise WhatsAppDeliveryError(reason) from exc
        if not parsed.id:
            reason = "empty_media_id"
            raise WhatsAppDeliveryError(reason)
        return parsed.id


def _build_components(request: WhatsAppSendRequest, *, media_id: str | None) -> list[dict[str, object]]:
    components: list[dict[str, object]] = []
    if media_id is not None:
        components.append({"type": "header", "parameters": [{"type": "image", "image": {"id": media_id}}]})
    body_params = [{"type": "text", "text": value} for value in request.body_parameters]
    if body_params:
        components.append({"type": "body", "parameters": body_params})
    return components


def _error_reason(response: httpx.Response) -> str:
    try:
        parsed = _error_body.validate_json(response.content)
    except ValidationError:
        return f"http_{response.status_code}"
    if parsed.error is not None and parsed.error.code is not None:
        return f"http_{response.status_code}_meta_{parsed.error.code}"
    return f"http_{response.status_code}"


def _parse_send_result(content: bytes) -> WhatsAppSendResult:
    try:
        parsed = _send_response.validate_json(content)
    except ValidationError as exc:
        reason = "invalid_response"
        raise WhatsAppDeliveryError(reason) from exc
    if not parsed.messages or not parsed.messages[0].id:
        reason = "missing_message_id"
        raise WhatsAppDeliveryError(reason)
    return WhatsAppSendResult(meta_message_id=parsed.messages[0].id[:160])
