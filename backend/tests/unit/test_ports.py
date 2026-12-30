"""Cada adaptador oferece tudo o que a porta promete, com os mesmos parâmetros."""

from annotationlib import Format
from inspect import iscoroutinefunction, signature
from typing import TYPE_CHECKING, Final, cast, get_protocol_members, is_protocol

import pytest

from app.application.email_worker import EmailOutboxWorker
from app.application.pix_automatic_worker import PixAutomaticSignal
from app.application.refund_worker import RefundWorker
from app.domain import ports
from app.infra.db.admin import PostgresAdminRepository
from app.infra.db.admin_login import PostgresAdminLoginRepository
from app.infra.db.buyers import PostgresBuyerRepository
from app.infra.db.checkin import PostgresCheckinRepository
from app.infra.db.guests import PostgresGuestRepository
from app.infra.db.mural import PostgresMuralRepository
from app.infra.db.orders import PostgresOrderRepository, PostgresPaymentEventTransaction
from app.infra.db.outbox import PostgresEmailOutbox
from app.infra.db.refunds import PostgresRefundRepository
from app.infra.db.whatsapp import PostgresWhatsAppRepository
from app.infra.email.composer import ThemedEmailComposer
from app.infra.email.services import MockEmailService, ResendEmailService
from app.infra.notifier import InProcessNotifier
from app.infra.payments.asaas import AsaasPaymentGateway
from app.infra.payments.mock import MockPaymentGateway
from app.infra.qrcode import SegnoQrCodeRenderer
from app.infra.security.rate_limit import SlidingWindowCardBrake
from app.infra.spreadsheets import GuestSpreadsheetCodec
from app.infra.whatsapp.meta import MetaWhatsAppGateway
from app.infra.whatsapp.mock import MockWhatsAppGateway

if TYPE_CHECKING:
    from collections.abc import Callable

ADAPTERS: Final[list[tuple[type, type]]] = [
    (ports.PaymentGateway, AsaasPaymentGateway),
    (ports.PaymentGateway, MockPaymentGateway),
    (ports.EmailService, ResendEmailService),
    (ports.EmailService, MockEmailService),
    (ports.PaymentEventTransaction, PostgresPaymentEventTransaction),
    (ports.OrderRepository, PostgresOrderRepository),
    (ports.RefundRepository, PostgresRefundRepository),
    (ports.MuralRepository, PostgresMuralRepository),
    (ports.AdminRepository, PostgresAdminRepository),
    (ports.AdminLoginRepository, PostgresAdminLoginRepository),
    (ports.BuyerRepository, PostgresBuyerRepository),
    (ports.GuestRepository, PostgresGuestRepository),
    (ports.SpreadsheetCodec, GuestSpreadsheetCodec),
    (ports.QrCodeRenderer, SegnoQrCodeRenderer),
    (ports.WhatsAppGateway, MetaWhatsAppGateway),
    (ports.WhatsAppGateway, MockWhatsAppGateway),
    (ports.WhatsAppRepository, PostgresWhatsAppRepository),
    (ports.CheckinRepository, PostgresCheckinRepository),
    (ports.EmailOutbox, PostgresEmailOutbox),
    (ports.OrderNotifier, InProcessNotifier),
    (ports.Wakeable, EmailOutboxWorker),
    (ports.Wakeable, PixAutomaticSignal),
    (ports.Wakeable, RefundWorker),
    (ports.EmailComposer, ThemedEmailComposer),
    (ports.LoginCodeComposer, ThemedEmailComposer),
    (ports.CardBrake, SlidingWindowCardBrake),
]


def _shape(owner: type, name: str) -> object:
    """Parâmetros e tipo de chamada; os textos das anotações ficam por conta do basedpyright."""
    member = cast("Callable[..., object] | property", getattr(owner, name))
    if isinstance(member, property):
        return property
    parameters = signature(member, annotation_format=Format.STRING).parameters.values()
    return iscoroutinefunction(member), [(parameter.name, parameter.kind) for parameter in parameters]


@pytest.mark.parametrize(("port", "adapter"), ADAPTERS)
def test_adapters_offer_the_whole_port(port: type, adapter: type) -> None:
    members = get_protocol_members(port)
    assert members
    assert {name: _shape(adapter, name) for name in members} == {name: _shape(port, name) for name in members}


def test_no_port_is_left_without_an_adapter() -> None:
    declared = {
        value
        for value in cast("dict[str, object]", vars(ports)).values()
        if isinstance(value, type) and is_protocol(value) and value.__module__ == ports.__name__
    }
    assert declared == {port for port, _ in ADAPTERS}
