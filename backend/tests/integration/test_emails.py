import logging
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser
from typing import override
from uuid import uuid7

import httpx
import pytest
from pydantic import SecretStr

from app.domain.errors import EmailDeliveryError
from app.domain.models import (
    CARD_METHODS,
    PAYMENT_EMAILS,
    Boleto,
    EmailKind,
    EmailMessage,
    ImmortalTier,
    InstallmentStatus,
    Order,
    OrderCard,
    OrderId,
    OrderInstallment,
    OrderStatus,
    OutboxEmail,
    OutboxId,
    PaymentMethod,
    PixAutoAuthStatus,
    PixAutomaticPlan,
    RefundReason,
    RefundRequest,
    RefundState,
)
from app.infra.email.composer import ThemedEmailComposer
from app.infra.email.services import MockEmailService, ResendEmailService
from tests.adversarial.production import running_production
from tests.adversarial.support import order_id_of
from tests.factories import OrderFactory, QuadroOrderFactory
from tests.fake_http import FakeHttp, Reply, body_of, reply

pytestmark = pytest.mark.anyio

ROUTE = "POST /emails"
COUPLE = ("john@example.com", "laila@example.com")
COMPOSER = ThemedEmailComposer(couple_emails=COUPLE)
SITE = "https://casamento.example.com"
BOLETO_LINE = "00190000090312345678901234567891800000000032100"


def _queued(kind: EmailKind) -> OutboxEmail:
    return OutboxEmail(
        id=OutboxId(uuid7()), order_id=OrderId(uuid7()), kind=kind, attempts=0, created_at=datetime.now(UTC)
    )


def _message() -> EmailMessage:
    message = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), OrderFactory.build())
    assert message is not None
    return message


def test_receipt_celebrates_and_stays_symbolic_and_not_fiscal() -> None:
    composer = ThemedEmailComposer(
        couple_emails=COUPLE,
        site_url="https://casamento.example.com",
        contact_email="privacidade@casamento.example.com",
    )
    order = OrderFactory.build(
        immortal_tier=ImmortalTier.GOLD,
        immortal_total=Decimal("50.00"),
        gifts_total=Decimal("1234.50"),
        method=PaymentMethod.CREDIT_CARD,
        installments=3,
        paid_at=datetime(2027, 5, 2, 1, 5, tzinfo=UTC),
    )
    receipt = composer.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert receipt is not None
    assert receipt.to == ("maria@example.com",)
    assert "Recibo" in receipt.subject
    assert "Nota Fiscal" not in receipt.subject
    assert "R$&nbsp;1.284,50" in receipt.html
    for body in (receipt.html, receipt.text):
        assert "Nota Fiscal" not in body
        assert "contribuição simbólica em dinheiro" in body
        assert "não é documento fiscal" in body
        assert "privacidade@casamento.example.com" in body
        assert "https://casamento.example.com/privacidade" in body
        assert "Sofá da Soneca Lendária" in body
        assert "Recado Imortal Dourado" in body
        assert "R$ 1.284,50" in body
        assert "Fase concluída!".casefold() in body.casefold()
        assert "Obrigado, Maria!" in body
        assert "Cartão de crédito em 3x" in body
        assert "01/05/2027 às 22:05" in body
        assert str(order.id) in body


@pytest.mark.parametrize(
    ("tier", "name", "price"),
    [
        (ImmortalTier.COMMON, "Recado Comum", "1,00"),
        (ImmortalTier.GOLD, "Recado Imortal Dourado", "50,00"),
        (ImmortalTier.LEGENDARY, "Modo Lendário", "100,00"),
    ],
)
def test_both_emails_name_the_message_level(tier: ImmortalTier, name: str, price: str) -> None:
    total = Decimal(price.replace(",", "."))
    order = OrderFactory.build(immortal_tier=tier, immortal_total=total)
    for kind in PAYMENT_EMAILS:
        email = COMPOSER.compose(_queued(kind), order)
        assert email is not None
        assert f"{name}: R$ {price}" in email.text
        label = "Total do seu presente" if kind is EmailKind.GUEST_RECEIPT else "Total"
        assert f"\n{label}: R$ {320 + int(total)},00" in email.text
        assert "Tia do Pavê" in email.text


def test_the_receipt_only_links_to_the_configured_address() -> None:
    """O que o convidado digita nunca vira link, e sem configuração o recibo não promete contato nenhum."""
    order = OrderFactory.build(payer_name="Maria https://golpe.example")
    plain = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert plain is not None
    assert "<a " not in plain.html
    for absent in ("dúvida", "Política", "None"):
        assert absent not in plain.text
        assert absent not in plain.html
    composer = ThemedEmailComposer(couple_emails=COUPLE, site_url="https://casamento.example.com")
    linked = composer.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert linked is not None
    assert _links(linked.html) == [
        # O botão, em VML para o Outlook e em HTML para os outros.
        f"{SITE}/mural",
        f"{SITE}/mural",
        SITE,
        f"{SITE}/privacidade",
        f"{SITE}/devolucao#{order.id}",
    ]


def _links(html: str) -> list[str]:
    links: list[str] = re.findall(r'href="([^"]*)"', html)
    return links


def test_the_receipt_offers_only_the_channels_that_exist() -> None:
    email, phone = "contato@casamento.example.com", "(21) 91234-5678"
    mailto, whatsapp = f"mailto:{email}", "https://wa.me/5521912345678"
    for contact, links in (
        ({"contact_email": email}, [mailto]),
        ({"contact_phone": phone}, [whatsapp]),
        ({"contact_email": email, "contact_phone": phone}, [mailto, whatsapp]),
    ):
        composer = ThemedEmailComposer(couple_emails=COUPLE, **contact)
        receipt = composer.compose(_queued(EmailKind.GUEST_RECEIPT), OrderFactory.build())
        assert receipt is not None
        assert _links(receipt.html) == links
        assert ("</a> ou <a " in receipt.html) is (len(links) == 2)
        for body in (receipt.html, receipt.text):
            assert "Ficou com alguma dúvida?" in body
            assert (email in body) is ("contact_email" in contact)
            assert (phone in body) is ("contact_phone" in contact)


def test_the_receipt_escapes_everything_the_guest_wrote() -> None:
    order = OrderFactory.build(
        payer_name="<b>Maria</b> da Silva", nickname='<i>"Tia"</i>', message="linha 1\n<script>alert(1)</script>"
    )
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert receipt is not None
    assert "Obrigado, &lt;b&gt;Maria&lt;/b&gt;!" in receipt.html
    assert "Deu tudo certo, &lt;b&gt;Maria&lt;/b&gt;!" in receipt.html
    assert "linha 1<br>&lt;script&gt;alert(1)&lt;/script&gt;" in receipt.html
    assert "Assinado por &lt;i&gt;&quot;Tia&quot;&lt;/i&gt;" in receipt.html
    for raw in ("<b>", "<i>", "<script"):
        assert raw not in receipt.html


async def test_the_configured_contact_reaches_the_guest(database_url: SecretStr) -> None:
    contact = {
        "site_url": "https://casamento.example.com/",
        "contact_email": "privacidade@casamento.example.com",
        "contact_phone": "21912345678",
    }
    async with running_production(database_url, **contact) as shop:
        _ = await shop.webhook("PAYMENT_CONFIRMED", order_id_of(await shop.order()))
        bodies = [body_of(await shop.next_email()) for _ in PAYMENT_EMAILS]
    (receipt,) = [body for body in bodies if body["to"] == ["maria@example.com"]]
    for text in (
        "https://casamento.example.com/privacidade",
        "privacidade@casamento.example.com",
        "(21) 91234-5678",
    ):
        assert text in str(receipt["text"])
        assert text in str(receipt["html"])
    assert 'href="https://wa.me/5521912345678"' in str(receipt["html"])


@pytest.mark.parametrize("name", ["golpe.me Silva", "golpe.vc Silva"])
def test_the_receipt_never_singles_out_an_address(name: str) -> None:
    """O filtro deixa passar o nome inteiro, mas a primeira palavra sozinha é um endereço."""
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), OrderFactory.build(payer_name=name))
    assert receipt is not None
    assert "\nObrigado!\n" in receipt.text
    assert "golpe" not in receipt.subject + receipt.text + receipt.html


@pytest.mark.parametrize("method", PaymentMethod)
def test_no_receipt_celebrates_a_returned_gift(method: PaymentMethod) -> None:
    """O envio pode falhar por dias, e a devolução sair antes da nova tentativa."""
    for factory in (OrderFactory, QuadroOrderFactory):
        order = factory.build(method=method, status=OrderStatus.REFUNDED)
        assert COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order) is None


@pytest.mark.parametrize("name", ["Ganhou acesse golpe.com", "https://golpe.example Maria", "Pix: bit.ly/abc"])
def test_a_payer_name_never_carries_an_address(name: str) -> None:
    """O recibo sai do domínio do casal para um endereço que ninguém conferiu: seria isca perfeita de golpe."""
    order = OrderFactory.build(payer_name=name, nickname=None, message=None, immortal_tier=ImmortalTier.NONE)
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), order)
    assert receipt is not None
    assert alert is not None
    for text in (receipt.subject, receipt.text, receipt.html, alert.subject, alert.text, alert.html):
        assert not re.search(r"golpe|bit\.ly|https?://", text)
    assert "\nObrigado!\n" in receipt.text
    assert "Deu tudo certo! Recebemos" in receipt.html
    assert "Alguém que pôs um endereço de site no lugar do nome enviou um presente" in alert.text


def _quadro_receipt(frame_name: str | None) -> EmailMessage:
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), QuadroOrderFactory.build(frame_name=frame_name))
    assert receipt is not None
    return receipt


# Tudo o que identifica quem pagou no pedido de teste. O recibo do quadro não pode trazer nada disto.
CIVIL_NAME = re.compile("Maria|Silva", re.IGNORECASE)


@pytest.mark.parametrize(
    ("method", "installments", "label"),
    [(PaymentMethod.PIX, 1, "Pix"), (PaymentMethod.CREDIT_CARD, 3, "Cartão de crédito em 3x")],
)
def test_the_quadro_receipt_thanks_and_confirms_the_exact_text(
    method: PaymentMethod, installments: int, label: str
) -> None:
    order = QuadroOrderFactory.build(
        gifts_total=Decimal("1234.50"),
        method=method,
        installments=installments,
        paid_at=datetime(2027, 5, 30, 1, 5, tzinfo=UTC),
    )
    composer = ThemedEmailComposer(couple_emails=COUPLE, site_url=SITE, contact_email="contato@casamento.example.com")
    receipt = composer.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert receipt is not None
    assert receipt.to == ("maria@example.com",)
    # Agradece a presença e o presente, e guarda a palavra que o site usa ao mandar procurar este e-mail.
    assert receipt.subject == "Obrigado pela presença e pelo presente! Recibo do quadro de John & Laila"
    for body in (receipt.html, receipt.text):
        assert "Obrigado por celebrar este dia com a gente!" in body
        assert "Este é o texto exato que reservamos para o quadro da nossa casa:" in body
        assert "Tio Carlos e Tia Ana" in body
        assert "R$ 1.234,50" in body
        assert label in body
        assert "29/05/2027 às 22:05" in body
        assert str(order.id) in body
        assert "contribuição simbólica em dinheiro" in body
        assert "não é documento fiscal" in body
        assert "contato@casamento.example.com" in body
        # Nada da lojinha: nem itens, nem recado, nem mural.
        for absent in ("lista", "Recado", "recado", "mural", "Fase concluída"):
            assert absent.casefold() not in body.casefold()
    assert "<th " not in receipt.html
    assert not CIVIL_NAME.search(receipt.subject + receipt.html.replace("maria@", "") + receipt.text)


def test_a_blank_quadro_name_never_falls_back_to_the_payer() -> None:
    receipt = _quadro_receipt(None)
    for body in (receipt.html, receipt.text):
        assert "seu nome já está garantido no quadro da nossa casa" in body
        assert "texto exato" not in body
        assert "None" not in body
        assert not CIVIL_NAME.search(body)
    assert not CIVIL_NAME.search(receipt.subject)


def test_the_quadro_receipt_leads_back_to_the_order_without_the_credential() -> None:
    """O endereço do e-mail ninguém conferiu: o acompanhamento só abre no navegador que pagou, e o e-mail avisa."""
    composer = ThemedEmailComposer(couple_emails=COUPLE, site_url=SITE)
    order = QuadroOrderFactory.build()
    receipt = composer.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert receipt is not None
    page = f"{SITE}/quadro/pedido/{order.id}"
    assert _links(receipt.html) == [page, page, SITE, f"{SITE}/privacidade", f"{SITE}/devolucao#{order.id}"]
    note = "O quadro abre no mesmo navegador em que você fez o presente, por até 7 dias."
    assert f"Ver o meu quadro: {page}\n{note}\n" in receipt.text
    assert note in receipt.html
    # Sem o endereço do site não há botão, e a observação ficaria solta.
    plain = _quadro_receipt("Tio Carlos e Tia Ana")
    for absent in ("Ver o meu quadro", note, "<a "):
        assert absent not in plain.html
        assert absent not in plain.text


def test_the_quadro_receipt_escapes_the_name() -> None:
    receipt = _quadro_receipt('<b>Tio</b> & "Ana" <img src=x onerror=alert(1)>')
    assert "&lt;b&gt;Tio&lt;/b&gt; &amp; &quot;Ana&quot; &lt;img src=x onerror=alert(1)&gt;" in receipt.html
    assert "<b>" not in receipt.html
    assert "<img" not in receipt.html
    assert '\n<b>Tio</b> & "Ana" <img src=x onerror=alert(1)>\n' in receipt.text


@pytest.mark.parametrize("name", ["Ganhou! acesse golpe.com", "https://golpe.example", "Pix em bit.ly/abc"])
def test_a_quadro_name_never_carries_an_address(name: str) -> None:
    """Vale o mesmo que para o nome de quem pagou: o recibo sairia do domínio do casal com a isca de um golpe."""
    receipt = _quadro_receipt(name)
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), QuadroOrderFactory.build(frame_name=name))
    assert alert is not None
    for text in (receipt.subject, receipt.text, receipt.html, alert.subject, alert.text, alert.html):
        assert not re.search(r"golpe|bit\.ly|https?://", text)
    assert "seu nome já está garantido no quadro da nossa casa" in receipt.text
    assert "Nome no quadro: O texto parece trazer um endereço de site. Leiam no painel /admin." in alert.text


@pytest.mark.parametrize(
    ("frame_name", "shown"),
    [
        ("Tio Carlos e Tia Ana", "Tio Carlos e Tia Ana"),
        (None, "Em branco. O site avisou, antes do pagamento, que vocês podem usar o nome de quem pagou."),
    ],
)
def test_the_couple_learns_what_to_write_on_the_quadro(frame_name: str | None, shown: str) -> None:
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), QuadroOrderFactory.build(frame_name=frame_name))
    assert alert is not None
    assert alert.to == COUPLE
    assert alert.subject == "Novo presente no quadro: R$ 150,00 de Maria da Silva"
    assert "Maria da Silva enviou um presente para vocês pelo Quadro dos Apoiadores." in alert.text
    assert f"\nNome no quadro: {shown}\n" in alert.text
    for absent in ("PRESENTES", "RECADO", "mural"):
        assert absent not in alert.text


def test_an_erased_quadro_order_has_no_receipt_and_no_name() -> None:
    erased = QuadroOrderFactory.build(
        payer_name=None, payer_email=None, frame_name=None, anonymized_at=datetime(2027, 6, 2, 12, 0, tzinfo=UTC)
    )
    assert COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), erased) is None
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), erased)
    assert alert is not None
    assert alert.subject == "Novo presente no quadro: R$ 150,00"
    assert "já tinham sido apagados" in alert.text
    assert "Nome no quadro" not in alert.text


def test_emails_handle_without_message_anonymous_and_anonymized_orders() -> None:
    without_message = OrderFactory.build(
        immortal_tier=ImmortalTier.NONE, immortal_total=Decimal("0.00"), nickname=None, message=None
    )
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), without_message)
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), without_message)
    assert receipt is not None
    assert alert is not None
    assert "mural" not in receipt.text
    assert "Recado" not in receipt.text
    assert alert.subject == "Novo presente: R$ 320,00 de Maria da Silva"
    assert "/admin" not in alert.text

    anonymous = OrderFactory.build(immortal_tier=ImmortalTier.COMMON, immortal_total=Decimal("1.00"), nickname=None)
    anon_receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), anonymous)
    anon_alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), anonymous)
    assert anon_receipt is not None
    assert anon_alert is not None
    assert "Assinado por Anônimo" in anon_receipt.text
    assert "Recado Comum: R$ 1,00" in anon_receipt.text
    assert "Assinatura no mural: Anônimo" in anon_alert.text

    anonymized = OrderFactory.build(
        payer_name=None,
        payer_email=None,
        nickname=None,
        message=None,
        anonymized_at=datetime(2027, 5, 2, 12, 0, tzinfo=UTC),
    )
    assert COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), anonymized) is None
    scrubbed_alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), anonymized)
    assert scrubbed_alert is not None
    assert scrubbed_alert.subject == "Novo presente: R$ 321,00"
    assert "já tinham sido apagados" in scrubbed_alert.text
    assert "Maria" not in scrubbed_alert.text


@pytest.mark.parametrize(
    ("method", "label"),
    [
        (PaymentMethod.PIX, "Pix"),
        (PaymentMethod.CREDIT_CARD, "Cartão de crédito à vista"),
        (PaymentMethod.BOLETO, "Boleto"),
        (PaymentMethod.TWO_CARDS, "Dois cartões de crédito"),
        (PaymentMethod.PIX_AUTOMATIC, "Pix Automático à vista"),
    ],
)
def test_payment_labels(method: PaymentMethod, label: str) -> None:
    order = OrderFactory.build(message=None, method=method)
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), order)
    assert receipt is not None
    assert alert is not None
    assert f"\nForma de pagamento: {label}\n" in receipt.text
    assert f"\nPagamento: {label}" in alert.text
    assert "mural" not in receipt.text


def test_priced_item_cells_keep_currency_and_amount_together_in_html() -> None:
    """No Outlook Webmail escuro, `white-space:nowrap` sozinho quebrava `R$` do valor sem `nowrap` + `&nbsp;`."""
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), OrderFactory.build())
    assert receipt is not None
    assert 'align="right" nowrap' in receipt.html
    assert "R$&nbsp;320,00" in receipt.html
    assert "R$&nbsp;1,00" in receipt.html
    assert "Sofá da Soneca Lendária: R$ 320,00" in receipt.text
    assert "&nbsp;" not in receipt.text


def _pix_auto_plan(status: PixAutoAuthStatus = PixAutoAuthStatus.ACTIVE) -> PixAutomaticPlan:
    return PixAutomaticPlan(
        authorization_id="auth_1",
        status=status,
        conciliation_id="conc_1",
        customer_id="cus_1",
        start_date=date(2027, 6, 1),
        finish_date=date(2027, 8, 11),
        first_amount=Decimal("107.01"),
        installment_amount=Decimal("107.00"),
        installments=(
            OrderInstallment(
                number=1,
                amount=Decimal("107.01"),
                due_date=date(2027, 5, 1),
                status=InstallmentStatus.PAID,
                payment_id="pay_1",
                paid_at=datetime(2027, 5, 1, 12, 5, tzinfo=UTC),
            ),
            OrderInstallment(
                number=2,
                amount=Decimal("107.00"),
                due_date=date(2027, 6, 1),
                status=InstallmentStatus.SCHEDULED,
            ),
            OrderInstallment(
                number=3,
                amount=Decimal("107.00"),
                due_date=date(2027, 7, 1),
                status=InstallmentStatus.SCHEDULED,
            ),
        ),
    )


def test_pix_automatic_emails_cover_receipt_stopped_and_couple_alert() -> None:
    order = OrderFactory.build(
        method=PaymentMethod.PIX_AUTOMATIC,
        installments=3,
        gifts_total=Decimal("320.01"),
        immortal_total=Decimal("1.00"),
        pix_automatic=_pix_auto_plan(PixAutoAuthStatus.ACTIVE),
        paid_at=datetime(2027, 5, 2, 1, 5, tzinfo=UTC),
    )
    receipt = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), order)
    assert receipt is not None
    assert "Data do pagamento: 01/05/2027 às 22:05\nForma de pagamento: Pix Automático em 3x" in receipt.text
    # Só a primeira parcela saiu da conta: o recibo não pode dizer que o total foi pago.
    assert "Valor pago: R$ 107,01" in receipt.text
    assert "Total do seu presente: R$ 321,01" in receipt.text
    assert "Parcelas: 1ª de R$ 107,01 e 2x de R$ 107,00" in receipt.text
    assert "Pagas até agora: 1 de 3 (R$ 107,01)" in receipt.text
    assert "cancelar a autorização quando quiser pelo aplicativo do seu banco" in receipt.text
    assert "<strong>Parcelas:</strong> 1ª de R$&nbsp;107,01 e 2x de R$&nbsp;107,00<" in receipt.html
    assert "<strong>Pagas até agora:</strong> 1 de 3 (R$&nbsp;107,01)<" in receipt.html
    assert "cancelar a autorização quando quiser pelo aplicativo do seu banco" in receipt.html
    _assert_well_formed(receipt.html)

    refused = order.model_copy(update={"pix_automatic": _pix_auto_plan(PixAutoAuthStatus.REFUSED)})
    stopped = COMPOSER.compose(_queued(EmailKind.PIX_AUTO_STOPPED), refused)
    alert = COMPOSER.compose(_queued(EmailKind.PIX_AUTO_ALERT), refused)
    assert stopped is not None
    assert alert is not None
    assert stopped.to == ("maria@example.com",)
    assert alert.to == COUPLE
    assert "recusou a autorização" in stopped.text
    assert "R$ 107,01" in stopped.text
    assert "recusou a autorização" in alert.text

    cancelled = order.model_copy(update={"pix_automatic": _pix_auto_plan(PixAutoAuthStatus.CANCELLED)})
    stopped_cancel = COMPOSER.compose(_queued(EmailKind.PIX_AUTO_STOPPED), cancelled)
    alert_cancel = COMPOSER.compose(_queued(EmailKind.PIX_AUTO_ALERT), cancelled)
    assert stopped_cancel is not None
    assert alert_cancel is not None
    assert "cancelada" in stopped_cancel.text
    assert "cancelada" in alert_cancel.text

    erased = refused.model_copy(update={"payer_name": None, "payer_email": None})
    assert COMPOSER.compose(_queued(EmailKind.PIX_AUTO_STOPPED), erased) is None
    assert COMPOSER.compose(_queued(EmailKind.PIX_AUTO_ALERT), erased) is not None


def test_pix_automatic_emails_tell_what_was_missed_and_promise_no_debit_that_ended() -> None:
    order = OrderFactory.build(
        method=PaymentMethod.PIX_AUTOMATIC,
        installments=3,
        gifts_total=Decimal("320.01"),
        immortal_total=Decimal("1.00"),
        pix_automatic=_pix_auto_plan(PixAutoAuthStatus.ACTIVE),
        paid_at=datetime(2027, 5, 2, 1, 5, tzinfo=UTC),
    )
    cancelled = order.model_copy(update={"pix_automatic": _pix_auto_plan(PixAutoAuthStatus.CANCELLED)})
    ended = COMPOSER.compose(_queued(EmailKind.GUEST_RECEIPT), cancelled)
    assert ended is not None
    assert "cancelar a autorização quando quiser" not in ended.text
    assert "cancelar a autorização quando quiser" not in ended.html
    assert "Pagas até agora: 1 de 3" in ended.text

    plan = _pix_auto_plan(PixAutoAuthStatus.ACTIVE)
    second = plan.installments[1].model_copy(update={"status": InstallmentStatus.REFUSED})
    missed = plan.model_copy(update={"installments": (plan.installments[0], second, *plan.installments[2:])})
    alert_missed = COMPOSER.compose(
        _queued(EmailKind.PIX_AUTO_ALERT), order.model_copy(update={"pix_automatic": missed})
    )
    assert alert_missed is not None
    assert "Uma parcela do Pix Automático não foi paga" in alert_missed.text
    assert f"2ª parcela: não foi paga ({second.due_date.strftime('%d/%m/%Y')})" in alert_missed.text
    assert "3ª parcela" not in alert_missed.text

    late = order.model_copy(update={"status": OrderStatus.REFUNDED})
    alert_late = COMPOSER.compose(_queued(EmailKind.PIX_AUTO_ALERT), late)
    assert alert_late is not None
    assert "debitada depois da devolução" in alert_late.text


def test_two_cards_show_the_amount_and_installments_of_each_one() -> None:
    order = OrderFactory.build(
        method=PaymentMethod.TWO_CARDS,
        cards=(
            OrderCard(position=1, amount=Decimal("200.00"), installments=3),
            OrderCard(position=2, amount=Decimal("121.00"), installments=1),
        ),
        paid_at=datetime(2027, 5, 2, 1, 5, tzinfo=UTC),
    )
    for kind in PAYMENT_EMAILS:
        email = COMPOSER.compose(_queued(kind), order)
        assert email is not None
        payment = (
            "Data do pagamento: 01/05/2027 às 22:05\nForma de pagamento: Dois cartões de crédito\n"
            if kind is EmailKind.GUEST_RECEIPT
            else "Pagamento: Dois cartões de crédito, 01/05/2027 às 22:05\n"
        )
        assert payment in email.text
        assert "Cartão 1: R$ 200,00 em 3x\nCartão 2: R$ 121,00 à vista" in email.text
        assert "R$ 200,00 em 3x" in email.html
        assert "R$ 121,00 à vista" in email.html


def _boleto_order(**changes: object) -> Order:
    boleto = Boleto(digitable_line=BOLETO_LINE, barcode="0" * 44, due_date=date(2027, 5, 4))
    return OrderFactory.build(method=PaymentMethod.BOLETO, boleto=boleto).model_copy(update=changes)


def test_the_boleto_email_brings_all_it_takes_to_pay() -> None:
    order = _boleto_order(payer_name="Zenobia Quintaneiro")
    email = COMPOSER.compose(_queued(EmailKind.BOLETO_ISSUED), order)
    assert email is not None
    assert email.to == ("maria@example.com",)
    assert email.subject == "Boleto do seu presente para John & Laila"
    for body in (email.text, email.html):
        # Nos grupos do banco: é nos espaços entre eles que a linha quebra no celular.
        assert "00190.00009 03123.456789 01234.567891 8 00000000032100" in body
        for text in (
            "Olá.",
            "04/05/2027",
            "R$ 321,00",
            "até 3 dias úteis",
            "Sofá da Soneca Lendária",
            "O banco ainda pode aceitá-lo por alguns dias",
            str(order.id),
        ):
            assert text in body
        # Sai antes de qualquer pagamento, para um endereço que ninguém conferiu: sem nome nem recado.
        assert "Zenobia" not in body
        assert "Quintaneiro" not in body
        assert "Olá," not in body
        assert "Felicidades!" not in body
        assert "foi confirmado" not in body
        assert "não pague o boleto" in body
    assert "Zenobia" not in email.subject


def test_the_undone_payment_email_says_that_nothing_was_charged() -> None:
    queued = _queued(EmailKind.PAYMENT_UNDONE)
    order = OrderFactory.build(method=PaymentMethod.TWO_CARDS, status=OrderStatus.DECLINED)
    email = COMPOSER.compose(queued, order)
    assert email is not None
    assert email.to == ("maria@example.com",)
    for body in (email.text, email.html):
        assert "Nada ficou cobrado" in body
        assert "Felicidades!" not in body
    assert COMPOSER.compose(queued, order.model_copy(update={"payer_name": None, "payer_email": None})) is None
    # Se o pedido acabou pago por outro caminho, o aviso seria mentira.
    assert COMPOSER.compose(queued, order.model_copy(update={"status": OrderStatus.PAID})) is None


def test_an_unusual_digitable_line_is_kept_as_it_came() -> None:
    line = "836200000005667800481000180975657313001589636081"
    boleto = Boleto(digitable_line=line, barcode="0" * 44, due_date=date(2027, 5, 4))
    email = COMPOSER.compose(_queued(EmailKind.BOLETO_ISSUED), _boleto_order(boleto=boleto))
    assert email is not None
    assert f"Linha digitável: {line}" in email.text


def test_the_boleto_email_needs_a_boleto_and_a_recipient_and_never_carries_an_address() -> None:
    queued = _queued(EmailKind.BOLETO_ISSUED)
    assert COMPOSER.compose(queued, _boleto_order(boleto=None)) is None
    assert COMPOSER.compose(queued, _boleto_order(payer_name=None, payer_email=None)) is None
    bait = COMPOSER.compose(queued, _boleto_order(payer_name="Ganhou acesse golpe.com"))
    assert bait is not None
    assert "golpe" not in bait.subject + bait.text + bait.html
    assert "Olá." in bait.text


def _every_email() -> list[EmailMessage]:
    composer = ThemedEmailComposer(
        couple_emails=COUPLE,
        site_url=SITE,
        contact_email="privacidade@casamento.example.com",
        contact_phone="(21) 91234-5678",
    )
    order = _boleto_order(message="linha 1\nlinha 2", refund=_refund(), status=OrderStatus.DECLINED)
    emails = [composer.compose(_queued(kind), order) for kind in EmailKind]
    emails.append(composer.compose_login_code(uuid7(), "john@example.com", "654321", valid_for=timedelta(minutes=10)))
    return [email for email in emails if email is not None]


def test_the_layout_fetches_nothing_and_runs_nothing() -> None:
    emails = _every_email()
    assert {email.kind for email in emails} == set(EmailKind)
    for email in emails:
        assert re.match(r'<!DOCTYPE html><html lang="pt-BR"[ >]', email.html)
        assert '<meta name="color-scheme" content="light dark">' in email.html
        assert not re.search(
            r"(?i)<(?:script|img|link|iframe|object|form|svg)\b|\bsrc=|url\(|@import|\son\w+=", email.html
        )
        # Fora dos links para o site e o WhatsApp configurados, não sobra endereço nenhum.
        links = re.compile(rf'<a href="({re.escape(SITE)}/[^"]+)">\1</a>')
        if email.kind is EmailKind.GUEST_RECEIPT:
            links = re.compile(rf'href="(?:{re.escape(SITE)}(?:/[^"]+)?|https://wa\.me/5521912345678)"')
        assert "://" not in links.sub("", email.html)


def test_the_hidden_preview_comes_first() -> None:
    """É a linha que a caixa de entrada mostra ao lado do assunto."""
    for email in _every_email():
        body = email.html.partition("<body")[2].partition(">")[2]
        assert re.match(r'<div style="display:none;[^"]*mso-hide:all">[^<&]{20,}', body)


def test_the_pixel_rows_fill_the_whole_width() -> None:
    for email in _every_email():
        rows: list[str] = re.findall(r'table-layout:fixed"><tr>(.*?)</tr>', email.html)
        assert len(rows) == (16 if email.kind is EmailKind.GUEST_RECEIPT else 10)
        for row in rows:
            widths: list[str] = re.findall(r'width="(\d+)%"', row)
            assert sum(map(int, widths)) == 100


def test_the_receipt_opens_and_closes_every_tag() -> None:
    (receipt,) = [email.html for email in _every_email() if email.kind is EmailKind.GUEST_RECEIPT]
    assert len(receipt.encode()) < 100_000, "o Gmail corta a mensagem em 102 KB"
    _assert_well_formed(receipt)


class _TagBalance(HTMLParser):
    """Garante que toda tag aberta feche na ordem inversa (exceto vazias e auto-fechadas)."""

    _VOID = frozenset({"meta", "br"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.opened: list[str] = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        assert all(name for name, _ in attrs)
        if tag not in self._VOID:
            self.opened.append(tag)

    @override
    def handle_endtag(self, tag: str) -> None:
        assert self.opened.pop() == tag


def _outlook_view(receipt: str) -> str:
    """O que o Outlook do Windows lê: ignora blocos `!mso` e abre os blocos `if mso`."""
    parts: list[str] = []
    rest = receipt
    while True:
        before, marker, after = rest.partition("<!--[if !mso]><!-->")
        parts.append(before)
        if not marker:
            break
        _, end_marker, rest = after.partition("<!--<![endif]-->")
        assert end_marker, "bloco condicional !mso sem fechamento"
    return "".join(parts).replace("<!--[if mso]>", "").replace("<![endif]-->", "")


def _assert_well_formed(receipt: str) -> None:
    """Uma célula sem fechar passa no navegador e desmonta a tabela no Outlook. Vale também para o que só ele lê."""
    for html in (receipt, _outlook_view(receipt)):
        parser = _TagBalance()
        parser.feed(html)
        parser.close()
        assert parser.opened == []


def test_the_plain_text_says_the_same_as_the_html() -> None:
    for email in _every_email():
        # No recibo, o endereço fica no link, e o texto puro o escreve por extenso.
        shown = f"{re.sub(r'<[^>]+>', ' ', email.html)} {' '.join(_links(email.html))}"
        visible = unescape(shown).casefold()
        words: list[str] = re.findall(r"[^\s:|]+", email.text.casefold())
        assert [word for word in words if word not in visible] == []


def test_couple_alert_escapes_everything_the_guest_wrote() -> None:
    order = OrderFactory.build(
        nickname="<b>Tia</b>", payer_name='"Maria" & <i>Cia</i>', message="linha 1\n<script>alert(1)</script>"
    )
    alert = COMPOSER.compose(_queued(EmailKind.COUPLE_ALERT), order)
    assert alert is not None
    assert alert.to == COUPLE
    assert alert.subject == "Novo presente: R$ 321,00 de <b>Tia</b>"
    assert "linha 1<br>&lt;script&gt;alert(1)&lt;/script&gt;" in alert.html
    assert "&lt;b&gt;Tia&lt;/b&gt;" in alert.html
    assert "&quot;Maria&quot; &amp; &lt;i&gt;Cia&lt;/i&gt;" in alert.html
    for raw in ("<b>", "<i>", "<script"):
        assert raw not in alert.html
    assert "<script>alert(1)</script>" in alert.text


def test_no_alert_without_recipients() -> None:
    composer = ThemedEmailComposer(couple_emails=())
    assert composer.compose(_queued(EmailKind.COUPLE_ALERT), OrderFactory.build()) is None


def test_composed_emails_respect_editorial_rules() -> None:
    """Nenhum e-mail gerado pelo site pode mencionar divórcio, separação, ex, pensão, avó nem nota fiscal."""
    forbidden = re.compile(
        r"(?i)(?<!\w)(?:div[oó]rci\w*|separaç\w+|separad\w+|separar\w*|ex|pens(?:ão|ões)"
        r"|(?:bis)?av[óô]s?|v[óô]|vov[óô]s?|vovozinh\w+|nota\s+fiscal)(?!\w)"
    )
    composer = ThemedEmailComposer(
        couple_emails=COUPLE,
        site_url="https://casamento.example.com",
        contact_email="privacidade@casamento.example.com",
    )
    orders = (
        OrderFactory.build(
            immortal_tier=ImmortalTier.NONE, immortal_total=Decimal("0.00"), nickname=None, message=None
        ),
        OrderFactory.build(immortal_tier=ImmortalTier.COMMON, immortal_total=Decimal("1.00"), nickname=None),
        OrderFactory.build(immortal_tier=ImmortalTier.GOLD, immortal_total=Decimal("50.00")),
        OrderFactory.build(immortal_tier=ImmortalTier.LEGENDARY, immortal_total=Decimal("100.00")),
        OrderFactory.build(
            payer_name=None,
            payer_email=None,
            nickname=None,
            message=None,
            anonymized_at=datetime(2027, 5, 2, 12, 0, tzinfo=UTC),
        ),
        *(OrderFactory.build(method=method, refund=_refund()) for method in PaymentMethod),
        _boleto_order(),
    )
    for order in orders:
        for kind in EmailKind:
            composed = composer.compose(_queued(kind), order)
            if composed is None:
                continue
            for part in (composed.subject, composed.text, composed.html):
                assert forbidden.findall(part) == []


def _refund(comment: str | None = "Digitei errado") -> RefundRequest:
    return RefundRequest(
        state=RefundState.AWAITING_COUPLE,
        reason=RefundReason.WRONG_AMOUNT,
        comment=comment,
        requested_at=datetime(2027, 6, 1, 1, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize("method", PaymentMethod)
def test_refund_emails_say_what_happens_next(method: PaymentMethod) -> None:
    order = OrderFactory.build(method=method, status=OrderStatus.PAID, refund=_refund())
    texts: dict[EmailKind, str] = {}
    for kind in (EmailKind.REFUND_ALERT, EmailKind.REFUND_RECEIVED, EmailKind.REFUND_FAILED, EmailKind.REFUND_DONE):
        email = COMPOSER.compose(_queued(kind), order)
        assert email is not None
        is_for_couple = kind in {EmailKind.REFUND_ALERT, EmailKind.REFUND_FAILED}
        assert email.to == (COUPLE if is_for_couple else ("maria@example.com",))
        assert str(order.id) in email.text
        assert "R$ 321,00" in email.text
        assert ("Digitei errado" in email.text) is is_for_couple
        texts[kind] = email.text
    automatic = method in CARD_METHODS
    assert ("não precisam fazer nada" in texts[EmailKind.REFUND_ALERT]) is automatic
    # 22h do dia 31 em São Paulo: o prazo conta de lá, e não do dia seguinte em UTC.
    assert ("15/06/2027" in texts[EmailKind.REFUND_ALERT]) is not automatic
    assert ("é automático" in texts[EmailKind.REFUND_RECEIVED]) is automatic
    assert ("fatura" in texts[EmailKind.REFUND_DONE]) is automatic
    assert ("página em que o convidado informa a conta" in texts[EmailKind.REFUND_ALERT]) is (
        method is PaymentMethod.BOLETO
    )
    assert ("conta que você informou para a devolução" in texts[EmailKind.REFUND_DONE]) is (
        method is PaymentMethod.BOLETO
    )
    assert "O seu recado saiu do mural" in texts[EmailKind.REFUND_DONE]


@pytest.mark.parametrize("frame_name", ["Tio Carlos e Tia Ana", None])
def test_the_refund_emails_of_the_quadro_do_not_name_the_payer(frame_name: str | None) -> None:
    """Como no recibo: ao convidado do quadro, o nome civil não aparece em e-mail nenhum."""
    order = QuadroOrderFactory.build(frame_name=frame_name, status=OrderStatus.PAID, refund=_refund())
    shop = OrderFactory.build(status=OrderStatus.PAID, refund=_refund())
    for kind in (EmailKind.REFUND_RECEIVED, EmailKind.REFUND_DONE):
        email = COMPOSER.compose(_queued(kind), order)
        assert email is not None
        assert email.to == ("maria@example.com",)
        for body in (email.text, email.html):
            assert "Olá." in body
            assert "R$ 150,00" in body
            assert "mural" not in body
            assert not CIVIL_NAME.search(body)
        greeted = COMPOSER.compose(_queued(kind), shop)
        assert greeted is not None
        assert "Olá, Maria da Silva." in greeted.text


def test_a_link_in_the_comment_or_in_the_name_stays_out_of_the_couple_mailbox() -> None:
    order = OrderFactory.build(payer_name="Veja golpe.com", refund=_refund("Entre em https://golpe.example agora"))
    for kind in (EmailKind.REFUND_ALERT, EmailKind.REFUND_FAILED):
        email = COMPOSER.compose(_queued(kind), order)
        assert email is not None
        assert "golpe" not in email.html + email.text


def test_refund_emails_need_a_request_and_a_recipient() -> None:
    without_request = OrderFactory.build()
    for kind in (EmailKind.REFUND_ALERT, EmailKind.REFUND_FAILED, EmailKind.REFUND_RECEIVED):
        assert COMPOSER.compose(_queued(kind), without_request) is None
    erased = OrderFactory.build(payer_name=None, payer_email=None, refund=_refund())
    for kind in (EmailKind.REFUND_RECEIVED, EmailKind.REFUND_DONE):
        assert COMPOSER.compose(_queued(kind), erased) is None


async def test_resend_request() -> None:
    api = FakeHttp({ROUTE: [reply(200, {"id": "email_1"})]})
    message = _message()
    service = ResendEmailService(client=api.client(), api_key=SecretStr("re_chave"), sender="Loja <a@example.com>")
    await service.send(message)
    (request,) = api.requests
    assert str(request.url) == "https://api.resend.com/emails"
    assert request.headers["authorization"] == "Bearer re_chave"
    assert request.headers["idempotency-key"] == str(message.id)
    assert body_of(request) == {
        "from": "Loja <a@example.com>",
        "to": ["maria@example.com"],
        "subject": message.subject,
        "html": message.html,
        "text": message.text,
    }


@pytest.mark.parametrize(
    ("answer", "retryable"),
    [
        (httpx.ConnectError("sem rede"), True),
        (httpx.ReadTimeout("demorou"), True),
        (reply(429), True),
        (reply(409), True),
        (reply(500), True),
        # Chave trocada ou domínio por verificar: o defeito é da conta, e a mensagem sai depois do conserto.
        (reply(401), True),
        (reply(403), True),
        (reply(422), False),
    ],
)
async def test_resend_failures(answer: Reply, *, retryable: bool) -> None:
    api = FakeHttp({ROUTE: [answer]})
    service = ResendEmailService(client=api.client(), api_key=SecretStr("re_chave"), sender="a@example.com")
    with pytest.raises(EmailDeliveryError) as caught:
        await service.send(_message())
    assert caught.value.retryable is retryable


async def test_mock_logs_only_kind_and_id(caplog: pytest.LogCaptureFixture) -> None:
    message = _message()
    with caplog.at_level(logging.INFO):
        await MockEmailService().send(message)
    (record,) = caplog.records
    logged = str(vars(record))
    assert str(message.id) in logged
    assert "maria@example.com" not in logged
    assert "Maria" not in logged


async def test_login_code_email_and_mock_console_log(caplog: pytest.LogCaptureFixture) -> None:
    code_email = COMPOSER.compose_login_code(uuid7(), "john@example.com", "482910", valid_for=timedelta(minutes=10))
    assert code_email.kind is EmailKind.ADMIN_LOGIN_CODE
    assert code_email.to == ("john@example.com",)
    assert "482910" in code_email.text
    assert "482910" in code_email.html
    assert "10 minutos" in code_email.text
    _assert_well_formed(code_email.html)
    with caplog.at_level(logging.INFO):
        await MockEmailService().send(code_email)
    (record,) = caplog.records
    logged = str(vars(record))
    assert "482910" in logged
    assert "john@example.com" not in logged
