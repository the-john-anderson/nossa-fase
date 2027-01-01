"""Geração de QR Code opaco (PNG e SVG) para a tela do convidado."""

from io import BytesIO

import segno


class SegnoQrCodeRenderer:
    def render_png(self, payload: str) -> bytes:
        buffer = BytesIO()
        qr = segno.make(payload, error="m")
        qr.save(buffer, kind="png", scale=8, border=4)
        return buffer.getvalue()

    def render_svg(self, payload: str) -> bytes:
        buffer = BytesIO()
        qr = segno.make(payload, error="m")
        qr.save(buffer, kind="svg", scale=6, border=4, xmldecl=False)
        return buffer.getvalue()
