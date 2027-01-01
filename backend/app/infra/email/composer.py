"""Textos dos e-mails, em tom sóbrio. A forma e o escape do que vem do convidado ficam em `layout`.

O recibo do convidado é a exceção: comemora, com texto e forma próprios em `receipt`. No Quadro dos Apoiadores, nenhum
e-mail ao convidado traz o nome de quem pagou: só o que a pessoa escreveu para o quadro.
"""

from datetime import timedelta
from typing import TYPE_CHECKING, Final

from app.domain.models import (
    ANONYMOUS_NICKNAME,
    CARD_METHODS,
    EmailKind,
    EmailMessage,
    ImmortalTier,
    Order,
    OrderInstallment,
    OrderOrigin,
    OrderStatus,
    OutboxEmail,
    OutboxId,
    PaymentMethod,
    PixAutoAuthStatus,
    RefundReason,
)
from app.domain.moderation import contains_link
from app.domain.money import format_money
from app.infra.email import receipt
from app.infra.email.layout import DONE, PROBLEM, WAITING, Letter, Quote, Row, Section, to_html, to_text
from app.infra.payments.dates import SAO_PAULO

if TYPE_CHECKING:
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID

_ILLUSTRATIVE: Final = "Os presentes da lista são ilustrativos: não há venda nem entrega de produtos."
_BOLETO_UNPAID: Final = (
    "Se o boleto vencer sem pagamento, nada é cobrado. O banco ainda pode aceitá-lo por alguns dias, e o presente vale "
    "se ele for pago. Se fizer um novo pedido, não pague este boleto."
)
_BOLETO_UNKNOWN: Final = "Se você não fez este pedido, ignore este e-mail e não pague o boleto."
_PIX_AUTO_CANCEL_NOTE: Final = (
    "As próximas parcelas do Pix Automático saem direto da sua conta nas datas combinadas. "
    "Você pode cancelar a autorização quando quiser pelo aplicativo do seu banco."
)
_PIX_AUTO_PANEL: Final = "Os detalhes do Pix Automático ficam no painel /admin."
_MODERATION: Final = "Para ocultar o recado do mural, use o painel /admin."
_REFUND_PANEL: Final = "Os pedidos de devolução ficam no painel /admin, na aba Devoluções."
_ANONYMIZED: Final = "Um presente foi confirmado. Os dados pessoais deste pedido já tinham sido apagados."
_NAME_WITH_LINK: Final = "Alguém que pôs um endereço de site no lugar do nome"
_QUADRO: Final = "Quadro dos Apoiadores"
_NO_FRAME_NAME: Final = "Em branco. O site avisou, antes do pagamento, que vocês podem usar o nome de quem pagou."
_FRAME_NAME_WITH_LINK: Final = "O texto parece trazer um endereço de site. Leiam no painel /admin."
_TIER_NAMES: Final = {
    ImmortalTier.COMMON: "Recado Comum",
    ImmortalTier.GOLD: "Recado Imortal Dourado",
    ImmortalTier.LEGENDARY: "Modo Lendário",
}
_REFUND_REASONS: Final = {
    RefundReason.DUPLICATE: "Pagamento em duplicidade",
    RefundReason.WRONG_AMOUNT: "Valor digitado errado",
    RefundReason.SITE_FAILURE: "Falha do site ou do pagamento",
    RefundReason.UNRECOGNIZED: "Não reconhece a cobrança",
    RefundReason.CHANGED_MIND: "Desistência",
    RefundReason.OTHER: "Outro motivo",
}
_COMMENT_WITH_LINK: Final = "O comentário traz um endereço de site. Leiam no painel, com cuidado ao abrir."
# O prazo que os Termos de Uso prometem.
_REFUND_ANSWER_TIME: Final = timedelta(days=15)
_BOLETO_LINE_LENGTH: Final = 47


class ThemedEmailComposer:
    def __init__(
        self,
        *,
        couple_emails: tuple[str, ...],
        site_url: str | None = None,
        contact_email: str | None = None,
        contact_phone: str | None = None,
    ) -> None:
        self._couple_emails: tuple[str, ...] = couple_emails
        self._contact: receipt.Contact = receipt.Contact(site_url, contact_email, contact_phone)
        self._contact_notes: tuple[str, ...] = tuple(_contact_notes(site_url, contact_email))

    def compose(self, email: OutboxEmail, order: Order) -> EmailMessage | None:
        if (for_couple := _FOR_COUPLE.get(email.kind)) is not None:
            return for_couple(email, order, self._couple_emails) if self._couple_emails else None
        if email.kind is EmailKind.GUEST_RECEIPT:
            return _receipt(email, order, self._contact)
        if (for_guest := _FOR_GUEST.get(email.kind)) is not None:
            return for_guest(email, order, self._contact_notes)
        return None

    def compose_login_code(self, challenge: UUID, email: str, code: str, *, valid_for: timedelta) -> EmailMessage:
        minutes = max(1, int(valid_for.total_seconds() // 60))
        letter = Letter(
            subject="Código de entrada no painel: Nossa Fase",
            preview=f"Seu código é {code}. Vale por {minutes} minutos.",
            tone=WAITING,
            label="Acesso ao painel",
            title="Seu código de entrada",
            intro=(
                "Digite os seis números abaixo para entrar no painel do Nossa Fase.",
                f"Ele vale por {minutes} minutos e funciona apenas no navegador em que foi pedido.",
            ),
            highlights=(("Validade", f"{minutes} minutos"),),
            details=Section(
                title="Detalhes do acesso",
                rows=(("E-mail", email), ("Validade", f"{minutes} minutos")),
            ),
            code=("Código de 6 dígitos", code),
            notes=("Se você não pediu este código, ignore este e-mail. Ninguém entra sem estes seis números.",),
        )
        return EmailMessage(
            id=OutboxId(challenge),
            kind=EmailKind.ADMIN_LOGIN_CODE,
            to=(email,),
            subject=letter.subject,
            html=to_html(letter),
            text=to_text(letter),
        )


def _contact_notes(site_url: str | None, contact_email: str | None) -> list[str]:
    notes: list[str] = []
    if contact_email is not None:
        notes.append(f"Dúvidas sobre o pagamento ou sobre os seus dados pessoais: {contact_email}")
    if site_url is not None:
        notes.append(f"Política de Privacidade: {site_url}/privacidade")
    return notes


def _receipt(email: OutboxEmail, order: Order, contact: receipt.Contact) -> EmailMessage | None:
    if order.payer_name is None or order.payer_email is None or order.status is OrderStatus.REFUNDED:
        # Preso na fila até depois da devolução, ele comemoraria um presente que já voltou e um recado fora do mural.
        return None
    # "Recibo" é o nome que o site usa ao mandar procurar este e-mail.
    if order.origin is OrderOrigin.QUADRO:
        content = receipt.Receipt(
            subject="Obrigado pela presença e pelo presente! Recibo do quadro de John & Laila",
            first_name=None,
            order_id=str(order.id),
            details=_receipt_details(order),
            items=(),
            total=_brl(order.total),
            contact=contact,
            frame=receipt.Frame(None if contains_link(order.frame_name or "") else order.frame_name),
        )
    else:
        content = receipt.Receipt(
            subject="Fase concluída! Recibo do seu presente para John & Laila",
            first_name=_first_name(order.payer_name),
            order_id=str(order.id),
            details=_receipt_details(order),
            items=_gifts(order).rows,
            total=_brl(order.total),
            contact=contact,
            plan=_receipt_plan(order),
            message=None if order.message is None else receipt.Message(order.message, _signature(order)),
        )
    return EmailMessage(
        id=email.id,
        kind=email.kind,
        to=(order.payer_email,),
        subject=content.subject,
        html=receipt.to_html(content),
        text=receipt.to_text(content),
    )


def _first_name(name: str) -> str | None:
    first = name.split(maxsplit=1)[0]
    # "golpe.me Silva" passa inteiro, porque "me" também é palavra, mas sozinho "golpe.me" é um endereço.
    return None if contains_link(name) or contains_link(first) else first


def _receipt_details(order: Order) -> tuple[Row, ...]:
    paid_at = () if order.paid_at is None else (("Data do pagamento", _moment(order.paid_at)),)
    return (
        ("Número do pedido", str(order.id)),
        *paid_at,
        ("Forma de pagamento", _method_label(order)),
        ("Valor pago", _brl(order.paid_amount)),
        *_card_rows(order),
    )


def _receipt_plan(order: Order) -> receipt.Plan | None:
    plan = order.pix_automatic
    if plan is None:
        return None
    has_debits_ahead = plan.status in {PixAutoAuthStatus.CREATED, PixAutoAuthStatus.ACTIVE}
    return receipt.Plan(tuple(_pix_auto_rows(order)), _PIX_AUTO_CANCEL_NOTE if has_debits_ahead else None)


def _boleto_issued(email: OutboxEmail, order: Order, notes: tuple[str, ...]) -> EmailMessage | None:
    """Quando o boleto já foi pago ou venceu, a linha digitável já saiu do pedido e não há o que enviar.

    Sai antes de qualquer pagamento, para um endereço que ninguém conferiu: por isso não repete o nome nem o recado,
    que são texto livre de quem fez o pedido.
    """
    if order.payer_name is None or order.payer_email is None or order.boleto is None:
        return None
    due_date = order.boleto.due_date.strftime("%d/%m/%Y")
    letter = Letter(
        subject="Boleto do seu presente para John & Laila",
        preview=f"{_brl(order.total)}, com vencimento em {due_date}. A linha digitável está neste e-mail.",
        tone=WAITING,
        label="Boleto",
        title="Falta pagar o boleto",
        intro=(
            "Olá.",
            f"O boleto do seu presente vence em {due_date}. Para pagar, cole a linha digitável no aplicativo do banco.",
            "Depois do pagamento, o banco leva até 3 dias úteis para confirmar. Você recebe o recibo por e-mail.",
        ),
        code=("Linha digitável", _digitable_line(order.boleto.digitable_line)),
        highlights=(("Valor", _brl(order.total)), ("Vencimento", due_date)),
        items=_gifts(order),
        details=_details(order),
        notes=(_BOLETO_UNPAID, _BOLETO_UNKNOWN, _ILLUSTRATIVE, *notes),
    )
    return _message(email, (order.payer_email,), letter)


def _payment_undone(email: OutboxEmail, order: Order, notes: tuple[str, ...]) -> EmailMessage | None:
    if order.payer_name is None or order.payer_email is None or order.status is not OrderStatus.DECLINED:
        return None
    undone = "Um dos dois cartões não concluiu a cobrança, então desfizemos o pagamento inteiro."
    letter = Letter(
        subject="O pagamento do seu presente não foi concluído",
        preview=f"{undone} Nada ficou cobrado.",
        tone=PROBLEM,
        label="Pagamento desfeito",
        title="O pagamento não foi concluído",
        intro=(
            _greeting(order),
            f"{undone} Nada ficou cobrado em nenhum deles.",
            "Se o valor ainda aparecer no extrato, o banco o retira em alguns dias.",
            "Para presentear, faça um novo pedido no site com outro cartão, Pix ou boleto.",
        ),
        highlights=(("Valor", _brl(order.total)),),
        items=_gifts(order),
        details=_details(order),
        notes=notes,
    )
    return _message(email, (order.payer_email,), letter)


def _pix_auto_stopped(email: OutboxEmail, order: Order, notes: tuple[str, ...]) -> EmailMessage | None:
    if order.payer_name is None or order.payer_email is None:
        return None
    plan = order.pix_automatic
    status = None if plan is None else plan.status
    paid_amount = plan.paid_amount if plan is not None else order.total
    if status is PixAutoAuthStatus.REFUSED:
        subject = "O Pix Automático do seu presente não foi ativado"
        title = "Autorização não ativada"
        lead = (
            "A primeira parcela foi paga, mas o banco recusou a autorização das parcelas seguintes. "
            "Nenhuma outra cobrança será feita."
        )
    elif status is PixAutoAuthStatus.EXPIRED:
        subject = "O Pix Automático do seu presente terminou"
        title = "Pix Automático encerrado"
        lead = "O prazo do Pix Automático terminou, e as parcelas que faltavam não serão mais cobradas."
    else:
        subject = "O Pix Automático do seu presente foi cancelado"
        title = "Cobranças futuras canceladas"
        lead = "A autorização do Pix Automático foi cancelada e nenhuma nova parcela será cobrada."
    letter = Letter(
        subject=subject,
        preview=lead,
        tone=WAITING,
        label="Pix Automático",
        title=title,
        intro=(_greeting(order), lead, "O presente continua valendo com o valor já pago."),
        highlights=(("Pago até agora", _brl(paid_amount)), ("Total do pedido", _brl(order.total))),
        details=_details(order),
        notes=notes,
    )
    return _message(email, (order.payer_email,), letter)


def _installment_rows(installments: tuple[OrderInstallment, ...], problem: str) -> tuple[Row, ...]:
    return tuple(
        (f"{inst.number}ª parcela", f"{problem} ({inst.due_date.strftime('%d/%m/%Y')})") for inst in installments
    )


def _pix_auto_alert(email: OutboxEmail, order: Order, recipients: tuple[str, ...]) -> EmailMessage | None:
    plan = order.pix_automatic
    if order.status is OrderStatus.REFUNDED and not order.paid_amount:
        # O problema que pôs este aviso na fila acabou com a devolução.
        return None
    missed: tuple[Row, ...] = ()
    if order.status is OrderStatus.REFUNDED:
        reason = (
            "Uma parcela foi debitada depois da devolução deste presente. Pelos Termos do site, ela também é "
            "devolvida: façam o estorno dela no painel do Asaas."
        )
    elif plan is not None and plan.status is PixAutoAuthStatus.REFUSED:
        reason = (
            "A primeira parcela caiu, mas o banco recusou a autorização do Pix Automático. "
            "As demais parcelas não serão cobradas."
        )
    elif plan is not None and plan.status is PixAutoAuthStatus.CANCELLED:
        reason = (
            "A autorização do Pix Automático foi cancelada antes da última parcela. "
            "As cobranças seguintes foram encerradas."
        )
    elif plan is not None and plan.status is PixAutoAuthStatus.EXPIRED:
        reason = (
            "O prazo do Pix Automático terminou com parcelas em aberto, e elas não serão mais cobradas. O presente "
            "vale com o que foi pago."
        )
    elif plan is not None and plan.stuck:
        reason = (
            "O vencimento de uma parcela do Pix Automático chegou, e o site não conseguiu criá-la no Asaas. Confiram "
            "se a chave de API continua válida. O site segue tentando."
        )
        missed = (*_installment_rows(plan.stuck, "não foi criada"), *_installment_rows(plan.missed, "não foi paga"))
    else:
        reason = (
            "Uma parcela do Pix Automático não foi paga: o banco ou o Asaas a recusou, ou o convidado cancelou o "
            "débito. As outras seguem nas datas combinadas."
        )
        missed = _installment_rows(() if plan is None else plan.missed, "não foi paga")
    highlights: tuple[Row, ...] = (
        (("Pago até agora", _brl(plan.paid_amount)), ("Total do pedido", _brl(order.total)))
        if plan is not None
        else (("Total do pedido", _brl(order.total)),)
    )
    payer_row: tuple[Row, ...] = (
        ()
        if order.payer_name is None
        else (("Quem pagou", _NAME_WITH_LINK if contains_link(order.payer_name) else order.payer_name),)
    )
    letter = Letter(
        subject=f"Aviso no Pix Automático: {_brl(order.total)}",
        preview=reason,
        tone=PROBLEM,
        label="Pix Automático",
        title="Mudança no Pix Automático",
        intro=(reason,),
        highlights=highlights,
        details=_details(order, *payer_row, *missed),
        notes=(_PIX_AUTO_PANEL,),
    )
    return _message(email, recipients, letter)


def _digitable_line(line: str) -> str:
    """Nos grupos em que os bancos a imprimem, para conferir no olho."""
    if len(line) != _BOLETO_LINE_LENGTH:
        return line
    fields = (line[:5], line[5:10], line[10:15], line[15:21], line[21:26], line[26:32], line[32], line[33:])
    first, first_end, second, second_end, third, third_end, check, value = fields
    return f"{first}.{first_end} {second}.{second_end} {third}.{third_end} {check} {value}"


def _couple_alert(email: OutboxEmail, order: Order, recipients: tuple[str, ...]) -> EmailMessage:
    from_quadro = order.origin is OrderOrigin.QUADRO
    subject = f"{'Novo presente no quadro' if from_quadro else 'Novo presente'}: {_brl(order.total)}"
    if order.payer_name is None:
        intro = _ANONYMIZED
    else:
        # O nome não passa pela moderação do mural, e o recibo vai para um endereço que ninguém conferiu.
        payer = _NAME_WITH_LINK if contains_link(order.payer_name) else order.payer_name
        subject += f" de {order.nickname or payer}"
        intro = f"{payer} enviou um presente para vocês{f' pelo {_QUADRO}' if from_quadro else ''}."
    signature = f"Assinatura no mural: {_signature(order)}"
    letter = Letter(
        subject=subject,
        preview=intro,
        tone=DONE,
        label="Novo presente",
        title="Vocês ganharam um presente",
        intro=(intro,),
        highlights=(("Total", _brl(order.total)),),
        items=None if from_quadro else _gifts(order),
        quote=None if order.message is None else Quote("Recado", order.message, signature),
        details=_details(order, *_quadro_rows(order)),
        notes=() if order.message is None else (_MODERATION,),
    )
    return _message(email, recipients, letter)


def _quadro_rows(order: Order) -> tuple[Row, ...]:
    if order.origin is not OrderOrigin.QUADRO or order.payer_name is None:
        return ()
    if order.frame_name is None:
        name = _NO_FRAME_NAME
    else:
        name = _FRAME_NAME_WITH_LINK if contains_link(order.frame_name) else order.frame_name
    return (("Nome no quadro", name),)


def _greeting(order: Order) -> str:
    name = order.payer_name
    if name is None or order.origin is OrderOrigin.QUADRO or contains_link(name):
        return "Olá."
    return f"Olá, {name}."


def _refund_received(email: OutboxEmail, order: Order, notes: tuple[str, ...]) -> EmailMessage | None:
    if order.payer_name is None or order.payer_email is None or order.refund is None:
        return None
    if order.method in CARD_METHODS:
        next_step = (
            "O estorno no cartão é automático. Assim que ele for confirmado, você recebe outro e-mail. Se algo impedir "
            "o estorno, John e Laila cuidam dele e respondem em até 15 dias."
        )
    elif order.method is PaymentMethod.PIX_AUTOMATIC:
        next_step = (
            f"John e Laila respondem até {_answer_deadline(order.refund.requested_at)}. "
            "Se ainda houver parcelas futuras do Pix Automático, você também pode cancelar a autorização no banco."
        )
    else:
        next_step = f"John e Laila respondem até {_answer_deadline(order.refund.requested_at)}."
    letter = Letter(
        subject="Recebemos o seu pedido de devolução",
        preview=next_step,
        tone=WAITING,
        label="Devolução em andamento",
        title="Pedido de devolução recebido",
        intro=(_greeting(order), "Recebemos o seu pedido de devolução.", next_step),
        highlights=(("Valor pago", _brl(order.paid_amount)),),
        details=_details(order),
        notes=notes,
    )
    return _message(email, (order.payer_email,), letter)


def _refund_done(email: OutboxEmail, order: Order, notes: tuple[str, ...]) -> EmailMessage | None:
    if order.payer_name is None or order.payer_email is None:
        return None
    amount = order.total if order.pix_automatic is None else order.pix_automatic.returned_amount
    returned = f"O valor de {_brl(amount)} foi devolvido."
    if order.method in CARD_METHODS:
        where = "O crédito aparece na fatura do cartão no prazo da operadora, que pode chegar a 10 dias úteis."
    elif order.method is PaymentMethod.BOLETO:
        where = "O dinheiro foi para a conta que você informou para a devolução."
    else:
        where = "O Pix voltou para a conta que fez o pagamento."
    removed = () if order.message is None else ("O seu recado saiu do mural do site.",)
    letter = Letter(
        subject="O valor do seu presente foi devolvido",
        preview=f"{returned} {where}",
        tone=DONE,
        label="Devolução concluída",
        title="Valor devolvido",
        intro=(_greeting(order), returned, where, *removed),
        highlights=(("Valor devolvido", _brl(amount)),),
        details=_details(order),
        notes=notes,
    )
    return _message(email, (order.payer_email,), letter)


def _refund_alert(email: OutboxEmail, order: Order, recipients: tuple[str, ...]) -> EmailMessage | None:
    if order.refund is None:
        return None
    if order.method in CARD_METHODS:
        next_step = (
            "O pagamento foi no cartão: o site pede o estorno ao Asaas sozinho, e vocês não precisam fazer nada. "
            "Se o estorno falhar, outro e-mail avisa."
        )
    elif order.method is PaymentMethod.BOLETO:
        next_step = (
            "O pagamento foi por boleto: a decisão é de vocês. Para devolver, peçam o estorno da cobrança no painel do "
            "Asaas, que gera uma página em que o convidado informa a conta. Confiram se o link chegou ao convidado e, "
            "se não chegou, mandem vocês. "
            f"Respondam até {_answer_deadline(order.refund.requested_at)}."
        )
    elif order.method is PaymentMethod.PIX_AUTOMATIC:
        next_step = (
            "O pagamento foi por Pix Automático: a decisão é de vocês. Para devolver, estornem as parcelas pagas no "
            "painel do Asaas. Se não forem devolver já, cancelem as próximas parcelas pelo painel /admin. "
            f"Respondam até {_answer_deadline(order.refund.requested_at)}."
        )
    else:
        next_step = (
            "O pagamento foi por Pix: a decisão é de vocês. Para devolver, estornem a cobrança no painel do Asaas e "
            f"autorizem com o código. Respondam até {_answer_deadline(order.refund.requested_at)}."
        )
    letter = Letter(
        subject=f"Pedido de devolução: {_brl(order.paid_amount)}",
        preview=next_step,
        tone=WAITING,
        label="Pedido de devolução",
        title="Um convidado pediu a devolução",
        intro=("Um convidado pediu a devolução de um presente.", next_step),
        highlights=(("Valor pago", _brl(order.paid_amount)),),
        details=_details(order, *_refund_rows(order)),
        notes=(_REFUND_PANEL,),
    )
    return _message(email, recipients, letter)


def _refund_failed(email: OutboxEmail, order: Order, recipients: tuple[str, ...]) -> EmailMessage | None:
    if order.refund is None:
        return None
    letter = Letter(
        subject=f"O estorno precisa de vocês: {_brl(order.total)}",
        preview="O estorno automático não foi concluído. Vejam o que fazer.",
        tone=PROBLEM,
        label="Precisa de vocês",
        title="Estorno não concluído",
        intro=(
            "O estorno automático de um pagamento no cartão não foi concluído.",
            "Abram a cobrança no painel do Asaas. Se ela já aparece estornada, não façam nada.",
            "Se não, confiram se há saldo na conta e estornem por lá.",
            f"Respondam ao convidado até {_answer_deadline(order.refund.requested_at)}.",
        ),
        highlights=(("Valor", _brl(order.total)),),
        details=_details(order, *_refund_rows(order)),
        notes=(_REFUND_PANEL,),
    )
    return _message(email, recipients, letter)


def _answer_deadline(requested_at: datetime) -> str:
    return (requested_at + _REFUND_ANSWER_TIME).astimezone(SAO_PAULO).strftime("%d/%m/%Y")


def _refund_rows(order: Order) -> list[Row]:
    rows: list[Row] = []
    if order.payer_name is not None:
        rows.append(("Quem pagou", _NAME_WITH_LINK if contains_link(order.payer_name) else order.payer_name))
    if order.refund is not None and order.refund.reason is not None:
        rows.append(("Motivo", _REFUND_REASONS[order.refund.reason]))
    if order.refund is not None and order.refund.comment is not None:
        comment = order.refund.comment
        rows.append(("Comentário", _COMMENT_WITH_LINK if contains_link(comment) else comment))
    return rows


def _signature(order: Order) -> str:
    return order.nickname or ANONYMOUS_NICKNAME


def _gifts(order: Order) -> Section:
    rows = [(line.name, _brl(line.amount)) for line in order.lines]
    if order.immortal_tier in _TIER_NAMES:
        rows.append((_TIER_NAMES[order.immortal_tier], _brl(order.immortal_total)))
    return Section("Presentes", tuple(rows), priced=True)


def _details(order: Order, *first: Row) -> Section:
    return Section("Detalhes", (*first, *_payment_rows(order), ("Pedido", str(order.id))))


def _payment_rows(order: Order) -> list[Row]:
    label = _method_label(order)
    if order.paid_at is not None:
        label += f", {_moment(order.paid_at)}"
    return [("Pagamento", label), *_card_rows(order), *_pix_auto_rows(order)]


def _method_label(order: Order) -> str:
    match order.method:
        case PaymentMethod.PIX:
            return "Pix"
        case PaymentMethod.BOLETO:
            return "Boleto"
        case PaymentMethod.TWO_CARDS:
            return "Dois cartões de crédito"
        case PaymentMethod.CREDIT_CARD:
            return f"Cartão de crédito {_times(order.installments)}"
        case PaymentMethod.PIX_AUTOMATIC:
            return f"Pix Automático {_times(order.installments)}"


def _moment(when: datetime) -> str:
    return when.astimezone(SAO_PAULO).strftime("%d/%m/%Y às %H:%M")


def _card_rows(order: Order) -> list[Row]:
    return [(f"Cartão {card.position}", f"{_brl(card.amount)} {_times(card.installments)}") for card in order.cards]


def _pix_auto_rows(order: Order) -> list[Row]:
    plan = order.pix_automatic
    if plan is None:
        return []
    if plan.first_amount == plan.installment_amount:
        breakdown = f"{order.installments}x de {_brl(plan.installment_amount)}"
    else:
        breakdown = f"1ª de {_brl(plan.first_amount)} e {order.installments - 1}x de {_brl(plan.installment_amount)}"
    rows: list[Row] = [("Parcelas", breakdown)]
    if plan.paid_count > 0:
        rows.append(("Pagas até agora", f"{plan.paid_count} de {order.installments} ({_brl(plan.paid_amount)})"))
    return rows


def _times(installments: int) -> str:
    return f"em {installments}x" if installments > 1 else "à vista"


def _brl(value: Decimal) -> str:
    whole, cents = format_money(value).split(".")
    return f"R$ {int(whole):,}".replace(",", ".") + f",{cents}"


def _message(email: OutboxEmail, recipients: tuple[str, ...], letter: Letter) -> EmailMessage:
    return EmailMessage(
        id=email.id,
        kind=email.kind,
        to=recipients,
        subject=letter.subject,
        html=to_html(letter),
        text=to_text(letter),
    )


_FOR_GUEST: Final = {
    EmailKind.BOLETO_ISSUED: _boleto_issued,
    EmailKind.PAYMENT_UNDONE: _payment_undone,
    EmailKind.PIX_AUTO_STOPPED: _pix_auto_stopped,
    EmailKind.REFUND_RECEIVED: _refund_received,
    EmailKind.REFUND_DONE: _refund_done,
}
_FOR_COUPLE: Final = {
    EmailKind.COUPLE_ALERT: _couple_alert,
    EmailKind.PIX_AUTO_ALERT: _pix_auto_alert,
    EmailKind.REFUND_ALERT: _refund_alert,
    EmailKind.REFUND_FAILED: _refund_failed,
}
