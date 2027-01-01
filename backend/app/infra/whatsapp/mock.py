"""Gateway simulado do WhatsApp para desenvolvimento e testes sem chamadas externas."""

import logging

from app.domain.whatsapp import WhatsAppSendRequest, WhatsAppSendResult

logger = logging.getLogger(__name__)


class MockWhatsAppGateway:
    async def send_template(self, request: WhatsAppSendRequest) -> WhatsAppSendResult:
        meta_id = f"wamid.mock.{request.message_id.hex}"
        logger.info(
            "whatsapp_simulated",
            extra={
                "message_id": str(request.message_id),
                "template": request.template_name.value,
                "has_qr_header": request.header_image_png is not None,
                "meta_message_id": meta_id,
            },
        )
        return WhatsAppSendResult(meta_message_id=meta_id)
