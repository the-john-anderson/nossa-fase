"""O recibo do convidado, em clima de festa. Os outros e-mails usam a forma sóbria de `layout`.

São dois, com a mesma forma: o da lojinha, com os presentes e o recado, e o do Quadro dos Apoiadores, com o nome que
vai para a parede no lugar deles.

Nada vem de fora: a cena do cabeçalho é feita de células coloridas, e continua lá quando o leitor bloqueia imagens. O
que o Outlook do Windows exige à parte (largura fixa e botão em VML) fica em comentários que só ele lê.
"""

from html import escape
from itertools import groupby
from typing import Final, NamedTuple

from app.infra.email.layout import (
    BRAND,
    COUPLE,
    HEAD_META,
    MONO,
    SANS,
    TABLE,
    WEDDING_DAY,
    Row,
    hidden_preview,
    multiline,
)


class Contact(NamedTuple):
    site_url: str | None = None
    email: str | None = None
    phone: str | None = None


class Message(NamedTuple):
    text: str
    signature: str


class Plan(NamedTuple):
    rows: tuple[Row, ...]
    note: str | None


class Frame(NamedTuple):
    """O lugar do convidado no quadro físico da casa."""

    # Nada de nome quando ele ficou em branco ou traz um endereço de site. O nome do pagador nunca entra no lugar.
    name: str | None


class Receipt(NamedTuple):
    subject: str
    # Nada de nome quando ele traz um endereço de site.
    first_name: str | None
    order_id: str
    details: tuple[Row, ...]
    items: tuple[Row, ...]
    total: str
    contact: Contact
    plan: Plan | None = None
    message: Message | None = None
    # Só no recibo do Quadro dos Apoiadores.
    frame: Frame | None = None


class _Link(NamedTuple):
    label: str
    url: str


class _Wording(NamedTuple):
    """O que muda de um recibo para o outro."""

    title: str
    tagline: str
    thanks_title: str
    thanks: str
    legal: str
    # Uma letra por bloco, 50 por linha: cada bloco ocupa 2% da largura.
    scene: tuple[str, ...]


_RECEIPT_TITLE: Final = "Seu comprovante"
_TOTAL: Final = "Total do seu presente"
_MESSAGE_TITLE: Final = "Seu recado já está no mural"
_WALL: Final = "Ver o mural de recados"
_FRAME_TITLE: Final = "Seu lugar no quadro"
_FRAME_NAMED: Final = "Este é o texto exato que reservamos para o quadro da nossa casa:"
_FRAME_BLANK: Final = "Pode comemorar: seu nome já está garantido no quadro da nossa casa."
_MY_FRAME: Final = "Ver o meu quadro"
# A credencial do pedido fica só no navegador que pagou: este e-mail vai para um endereço que ninguém conferiu.
_MY_FRAME_NOTE: Final = "O quadro abre no mesmo navegador em que você fez o presente, por até 7 dias."
_QUESTIONS: Final = "Ficou com alguma dúvida? Fale com a gente:"

_NIGHT: Final = "#1c1838"
_PURPLE: Final = "#5c2f86"
_MEADOW: Final = "#56b34a"
_LIGHT: Final = "#ffedbf"
_DUSK: Final = (
    (_PURPLE, 10),
    ("#b0447f", 10),
    ("#f0705a", 10),
    ("#ffb14d", 10),
    ("#ffe08a", 20),
    ("#ffb14d", 10),
    ("#f0705a", 10),
    ("#b0447f", 10),
    (_PURPLE, 10),
)
_PIXELS: Final = {
    ".": None,
    "R": "#e0483e",
    "S": "#3f6fd8",
    "W": "#fff1d6",
    "D": "#8a5230",
    "H": "#ff5d6c",
    "Y": "#ffc24b",
    "P": "#8a4fd0",
    "G": "#8fdb7c",
    "K": "#ff93b4",
    "B": "#7fb2ff",
}
_GIFT_SCENE: Final = (
    "..............G...................Y...............",
    ".......Y..............HH..HH..............B.......",
    ".....K...K...........HWHHHHHH...........G...G.....",
    "....Y..W..Y..........HHHHHHHH..........B..W..B....",
    ".....K...K......B.....HHHHHH............G...G.....",
    ".......Y...............HHHH......K........B.......",
    "........................HH........................",
    ".............Y....................................",
    "..................YYYYYYWWYYYYYY....G.............",
    ".......R..........YYYYYYWWYYYYYY..........S.......",
    "......RRR......K...PPPPPYYPPPPP..........SSS......",
    ".....RRRRR.........PPPPPYYPPPPP...B.....SSSSS.....",
    "....RRRRRRR........PPPPPYYPPPPP........SSSSSSS....",
    ".....WWDWW.........PPPPPYYPPPPP.........WWDWW.....",
    ".....WWDWW.........PPPPPYYPPPPP.........WWDWW.....",
)
# O quadro na parede: a moldura de madeira, os nomes e, no meio, o coração.
_FRAME_SCENE: Final = (
    ".......G..................................Y.......",
    "...Y......DDDDDDDDDDDDDDDDDDDDDDDDDDDDDD......K...",
    "..........DDDDDDDDDDDDDDDDDDDDDDDDDDDDDD..........",
    "....K.....DDWWWWWWWWWWWWWWWWWWWWWWWWWWDD.....B....",
    "..K.W.K...DDWSSSWGGGGWWHHWWHHWWRRRWSSWDD...B.W.B..",
    "....K.....DDWWWWWWWWWWHWHHHHHHWWWWWWWWDD.....B....",
    "..........DDWPPPPWKKWWHHHHHHHHWWGGGGWWDD..........",
    ".......B..DDWWWWWWWWWWWHHHHHHWWWWWWWWWDD..Y.......",
    "..........DDWGGWRRRRWWWWHHHHWWWWKKKKWWDD..........",
    "...G......DDWWWWWWWWWWWWWHHWWWWWWWWWWWDD......R...",
    "..........DDWKKKWSSSWPPPWWRRRRWGGWSSSWDD..........",
    "......R...DDWWWWWWWWWWWWWWWWWWWWWWWWWWDD....G.....",
    "..........DDDDDDDDDDDDDDDDDDDDDDDDDDDDDD..........",
    "....Y.....DDDDDDDDDDDDDDDDDDDDDDDDDDDDDD.....K....",
    "..................................................",
)
_SHOP: Final = _Wording(
    title="Fase concluída!",
    tagline="O seu presente chegou até nós, e a festa já começou por aqui.",
    thanks_title="Obrigado",
    thanks=(
        "O pagamento foi confirmado e nós estamos comemorando. Você acaba de ajudar a construir a próxima fase da "
        "nossa história, e ela fica muito mais divertida com você no time."
    ),
    legal=(
        f"Este comprovante confirma uma contribuição simbólica em dinheiro para {COUPLE}. Os presentes da lista são "
        "ilustrativos: não há venda nem entrega de produtos. Este comprovante não é documento fiscal."
    ),
    scene=_GIFT_SCENE,
)
_QUADRO: Final = _Wording(
    title="Você está no quadro!",
    tagline="O seu presente chegou até nós, e o seu lugar na nossa parede está guardado.",
    thanks_title="Obrigado por celebrar este dia com a gente",
    thanks=(
        "Ter você na nossa festa já era um presente, e você ainda deu outro. O pagamento foi confirmado, e ele já faz "
        "parte da história da nossa casa."
    ),
    legal=(
        f"Este comprovante confirma uma contribuição simbólica em dinheiro para {COUPLE}: não há venda nem entrega de "
        "produtos, e o quadro fica na casa dos dois. Este comprovante não é documento fiscal."
    ),
    scene=_FRAME_SCENE,
)

_STYLE: Final = (
    "body{margin:0;padding:0;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%}"
    "table{border-collapse:separate;mso-table-lspace:0pt;mso-table-rspace:0pt}"
    "@media only screen and (max-width:520px){"
    ".px td{height:7px!important}"
    ".stack{display:block!important;width:auto!important}"
    ".title{font-size:31px!important;line-height:38px!important}"
    "}"
)
_BREAK: Final = "word-wrap:break-word;word-break:break-word"
_LINK: Final = f"color:{_LIGHT};text-decoration:underline"


def to_text(receipt: Receipt) -> str:
    wording = _wording(receipt)
    blocks: list[tuple[str, ...]] = [
        (f"{BRAND.upper()} | {COUPLE}",),
        (wording.title.upper(), wording.tagline),
        (_thanks_title(receipt), wording.thanks),
        (_RECEIPT_TITLE.upper(), *_lines(receipt.details)),
        _lines(receipt.items),
    ]
    if receipt.plan is not None:
        blocks.append((*_lines(receipt.plan.rows), *(() if receipt.plan.note is None else (receipt.plan.note,))))
    blocks.append(_lines(((_TOTAL, receipt.total),)))
    if receipt.message is not None:
        blocks.append((_MESSAGE_TITLE.upper(), receipt.message.text, _signed(receipt.message)))
    if receipt.frame is not None:
        blocks.append((_FRAME_TITLE.upper(), *_frame_lines(receipt.frame)))
    channels = _channels(receipt.contact)
    if channels:
        blocks.append((_QUESTIONS, *(channel.label for channel in channels)))
    main_link, note = _main_link(receipt), _main_link_note(receipt)
    links = (
        *(() if main_link is None else _lines((main_link,))),
        *(() if note is None else (note,)),
        *_lines(_site_links(receipt)),
    )
    blocks += [links, (wording.legal,), (COUPLE, WEDDING_DAY)]
    return "\n\n".join("\n".join(block) for block in blocks if block)


def to_html(receipt: Receipt) -> str:
    return (
        '<!DOCTYPE html><html lang="pt-BR" dir="ltr" xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:o="urn:schemas-microsoft-com:office:office"><head>'
        f'{HEAD_META}<meta name="x-apple-disable-message-reformatting">'
        f"<title>{escape(receipt.subject)}</title>"
        "<!--[if mso]><xml><o:OfficeDocumentSettings><o:AllowPNG/><o:PixelsPerInch>96</o:PixelsPerInch>"
        "</o:OfficeDocumentSettings></xml><![endif]-->"
        f"<style>{_STYLE}</style></head>"
        '<body bgcolor="#e9e3f3" style="margin:0;padding:0;background-color:#e9e3f3">'
        f'{hidden_preview(_preview(receipt))}<div lang="pt-BR" dir="ltr">'
        f'{TABLE} bgcolor="#e9e3f3" style="background-color:#e9e3f3"><tr><td align="center" style="padding:20px 8px">'
        # O Outlook do Windows não entende max-width.
        '<!--[if mso]><table role="presentation" width="600" align="center" cellpadding="0" cellspacing="0" '
        'border="0"><tr><td width="600"><![endif]-->'
        f'{TABLE} bgcolor="#ffffff" style="width:100%;max-width:600px;margin:0 auto;background-color:#ffffff">'
        f"{_header(_wording(receipt))}{_thanks(receipt)}{_card(receipt)}{_message(receipt.message)}"
        f"{_frame(receipt.frame)}{_button(_main_link(receipt), _main_link_note(receipt))}{_footer(receipt)}"
        "</table><!--[if mso]></td></tr></table><![endif]-->"
        "</td></tr></table></div></body></html>"
    )


def _wording(receipt: Receipt) -> _Wording:
    return _SHOP if receipt.frame is None else _QUADRO


def _lines(rows: tuple[Row | _Link, ...]) -> tuple[str, ...]:
    return tuple(f"{label}: {value}" for label, value in rows)


def _preview(receipt: Receipt) -> str:
    greeting = "Deu tudo certo!" if receipt.first_name is None else f"Deu tudo certo, {receipt.first_name}!"
    return f"{greeting} Recebemos o seu presente e o comprovante está aqui."


def _thanks_title(receipt: Receipt) -> str:
    thanks = _wording(receipt).thanks_title
    return f"{thanks}!" if receipt.first_name is None else f"{thanks}, {receipt.first_name}!"


def _signed(message: Message) -> str:
    return f"Assinado por {message.signature}"


def _frame_lines(frame: Frame) -> tuple[str, ...]:
    return (_FRAME_BLANK,) if frame.name is None else (_FRAME_NAMED, frame.name)


def _main_link(receipt: Receipt) -> _Link | None:
    site = receipt.contact.site_url
    if site is None:
        return None
    if receipt.frame is None:
        return _Link(_WALL, f"{site}/mural")
    return _Link(_MY_FRAME, f"{site}/quadro/pedido/{receipt.order_id}")


def _main_link_note(receipt: Receipt) -> str | None:
    return None if receipt.frame is None or receipt.contact.site_url is None else _MY_FRAME_NOTE


def _site_links(receipt: Receipt) -> tuple[_Link, ...]:
    site = receipt.contact.site_url
    if site is None:
        return ()
    return (
        _Link("Visitar o site", site),
        _Link("Política de Privacidade", f"{site}/privacidade"),
        # Depois do "#", o código não chega ao servidor nem aos registros de acesso.
        _Link("Pedir devolução", f"{site}/devolucao#{receipt.order_id}"),
    )


def _channels(contact: Contact) -> tuple[_Link, ...]:
    channels: list[_Link] = []
    if contact.email is not None:
        channels.append(_Link(contact.email, f"mailto:{contact.email}"))
    if contact.phone is not None:
        digits = "".join(filter(str.isdigit, contact.phone))
        channels.append(_Link(contact.phone, f"https://wa.me/55{digits}"))
    return tuple(channels)


def _pixels(cells: tuple[tuple[str | None, int], ...], *, height: int) -> str:
    """Uma linha de blocos. O `&nbsp;` de 1px impede que o Outlook dê à célula vazia a altura de uma linha de texto."""
    row = "".join(
        f'<td width="{width}%" height="{height}"{"" if color is None else f' bgcolor="{color}"'} '
        'style="font-size:1px;line-height:1px">&nbsp;</td>'
        for color, width in cells
    )
    return f'{TABLE} class="px" style="table-layout:fixed"><tr>{row}</tr></table>'


def _scene_row(row: str) -> str:
    """Os vizinhos da mesma cor viram uma célula só. A altura de 12px é exata em pontos, a unidade do Outlook."""
    share = 100 // len(row)
    return _pixels(tuple((_PIXELS[pixel], share * len(list(run))) for pixel, run in groupby(row)), height=12)


def _decoration(content: str) -> str:
    return (
        f'<tr><td bgcolor="{_NIGHT}" style="background-color:{_NIGHT};font-size:1px;line-height:1px">'
        f'<div aria-hidden="true">{content}</div></td></tr>'
    )


# Linha de tabela, e não borda: o Outlook corta as bordas em 8px.
_GRASS: Final = (
    f'<tr><td height="12" bgcolor="{_MEADOW}" style="background-color:{_MEADOW};font-size:1px;line-height:1px">'
    "&nbsp;</td></tr>"
)


def _header(wording: _Wording) -> str:
    return (
        f"{_decoration(_pixels(_DUSK, height=8))}"
        f'<tr><td align="center" bgcolor="{_NIGHT}" style="padding:26px 20px 22px;background-color:{_NIGHT}">'
        f'<p style="margin:0 0 18px;{MONO};font-size:17px;line-height:24px;font-weight:bold;letter-spacing:2px;'
        f'color:{_LIGHT}">{BRAND}</p>'
        f'<h1 class="title" style="margin:0 0 10px;{MONO};font-size:40px;line-height:48px;font-weight:bold;'
        f'color:#ffffff">{wording.title}</h1>'
        f'<p style="margin:0;{SANS};font-size:19px;line-height:28px;color:#fcf1de">{wording.tagline}</p></td></tr>'
        f"{_decoration(''.join(map(_scene_row, wording.scene)))}{_GRASS}"
    )


def _thanks(receipt: Receipt) -> str:
    return (
        '<tr><td align="left" style="padding:32px 20px 24px">'
        f'<h2 style="margin:0 0 10px;{SANS};font-size:26px;line-height:34px;font-weight:bold;color:{_PURPLE};{_BREAK}">'
        f"{escape(_thanks_title(receipt))}</h2>"
        f'<p style="margin:0;{SANS};font-size:17px;line-height:27px;color:#1a1a23">{_wording(receipt).thanks}</p>'
        "</td></tr>"
    )


def _card(receipt: Receipt) -> str:
    return (
        '<tr><td style="padding:0 20px 28px">'
        f'{TABLE} bgcolor="#fff6e0" style="background-color:#fff6e0;border:3px solid {_NIGHT}">'
        f'<tr><td align="left" bgcolor="{_NIGHT}" style="padding:12px 18px 14px;background-color:{_NIGHT}">'
        f'<h2 style="margin:0;{MONO};font-size:19px;line-height:26px;font-weight:bold;color:{_LIGHT}">'
        f"{_RECEIPT_TITLE}</h2></td></tr>"
        f'<tr><td style="padding:10px 6px 6px">{_details(receipt.details)}</td></tr>'
        f"{_items(receipt.items)}{_plan(receipt.plan)}"
        f'<tr><td align="center" bgcolor="{_PURPLE}" style="padding:20px 18px 22px;background-color:{_PURPLE};'
        'border-top:6px solid #ffc24b">'
        f'<p style="margin:0;{SANS};font-size:17px;line-height:24px;font-weight:bold;color:#ffffff">{_TOTAL}</p>'
        f'<p style="margin:0;{SANS};font-size:36px;line-height:44px;font-weight:bold;color:#ffffff">'
        f"{_unbroken(receipt.total)}</p></td></tr></table></td></tr>"
    )


def _details(rows: tuple[Row, ...]) -> str:
    """Dois por linha. No celular, um embaixo do outro."""
    cells = [
        f'<td class="stack" align="left" width="50%" valign="top" style="padding:8px 12px;{SANS}">'
        f'<p style="margin:0;font-size:14px;line-height:20px;color:#5a4a34">{escape(label)}</p>'
        f'<p style="margin:0;font-size:17px;line-height:24px;font-weight:bold;color:#1a1a23;{_BREAK}">'
        f"{escape(value)}</p></td>"
        for label, value in rows
    ]
    if len(cells) % 2:
        cells.append('<td class="stack" width="50%"></td>')
    pairs = zip(cells[::2], cells[1::2], strict=True)
    return f"{TABLE}>{''.join(f'<tr>{left}{right}</tr>' for left, right in pairs)}</table>"


def _items(rows: tuple[Row, ...]) -> str:
    """É uma tabela de dados, e o leitor de tela precisa saber: por isso não leva role="presentation"."""
    if not rows:
        return ""
    head = f"{SANS};font-size:14px;line-height:20px;font-weight:normal;color:#5a4a34"
    cell = f"{SANS};font-size:17px;line-height:24px;color:#1a1a23"
    lines = "".join(
        f'<tr><td align="left" valign="top" style="padding:6px 12px 6px 0;{cell};{_BREAK}">{escape(name)}</td>'
        f'<td align="right" nowrap valign="top" style="padding:6px 0;{cell};font-weight:bold;white-space:nowrap">'
        f"{_unbroken(price)}</td></tr>"
        for name, price in rows
    )
    return (
        '<tr><td style="padding:0 18px 18px">'
        '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-top:2px dashed #b99a5e">'
        f'<tr><th scope="col" align="left" style="padding:10px 12px 8px 0;{head}">Presente</th>'
        f'<th scope="col" align="right" style="padding:10px 0 8px;{head}">Valor</th></tr>{lines}</table></td></tr>'
    )


def _unbroken(price: str) -> str:
    return escape(price).replace(" ", "&nbsp;")


def _plan(plan: Plan | None) -> str:
    if plan is None:
        return ""
    lines = [
        # O "R$" não se separa do valor na quebra de linha.
        f"<strong>{escape(label)}:</strong> {escape(value).replace('R$ ', 'R$&nbsp;')}"
        for label, value in plan.rows
    ]
    if plan.note is not None:
        lines.append(escape(plan.note))
    paragraphs = "".join(
        f'<p style="margin:0 0 6px;{SANS};font-size:15px;line-height:23px;color:#1a1a23">{line}</p>' for line in lines
    )
    return f'<tr><td align="left" style="padding:0 18px 12px">{paragraphs}</td></tr>'


def _message(message: Message | None) -> str:
    if message is None:
        return ""
    ink = f"{SANS};color:#560f2d"
    return (
        '<tr><td style="padding:0 20px 28px">'
        f'{TABLE} bgcolor="#ffdae5" style="background-color:#ffdae5;border-radius:14px">'
        '<tr><td align="left" style="padding:20px 22px">'
        f'<h2 style="margin:0 0 8px;{ink};font-size:19px;line-height:26px;font-weight:bold">{_MESSAGE_TITLE}</h2>'
        f'<p style="margin:0 0 8px;{ink};font-size:19px;line-height:29px;{_BREAK}">{multiline(message.text)}</p>'
        f'<p style="margin:0;{ink};font-size:15px;line-height:22px;{_BREAK}">{escape(_signed(message))}</p>'
        "</td></tr></table></td></tr>"
    )


def _frame(frame: Frame | None) -> str:
    """O nome dentro de uma moldura, feita com o fundo da célula: o Outlook corta as bordas em 8px."""
    if frame is None:
        return ""
    ink = f"{SANS};font-size:17px;line-height:27px;color:#1a1a23"
    content = (
        f'<p style="margin:0;{ink}">{_FRAME_BLANK}</p>'
        if frame.name is None
        else f'<p style="margin:0 0 14px;{ink}">{_FRAME_NAMED}</p>'
        f'{TABLE} bgcolor="#8a5230" style="background-color:#8a5230"><tr><td style="padding:12px">'
        f'{TABLE} bgcolor="#fff1d6" style="background-color:#fff1d6"><tr><td align="center" style="padding:28px 14px;'
        f'{MONO};font-size:30px;line-height:38px;font-weight:bold;color:#560f2d;{_BREAK}">{escape(frame.name)}</td>'
        "</tr></table></td></tr></table>"
    )
    return (
        '<tr><td align="left" style="padding:0 20px 28px">'
        f'<h2 style="margin:0 0 8px;{SANS};font-size:22px;line-height:30px;font-weight:bold;color:{_PURPLE}">'
        f"{_FRAME_TITLE}</h2>{content}</td></tr>"
    )


def _button(link: _Link | None, note: str | None) -> str:
    if link is None:
        return ""
    url, label = escape(link.url), escape(link.label)
    small_print = (
        ""
        if note is None
        else f'<p style="margin:12px 0 0;{SANS};font-size:14px;line-height:21px;color:#5a4a34">{note}</p>'
    )
    return (
        '<tr><td align="center" style="padding:0 20px 36px">'
        '<!--[if mso]><v:roundrect xmlns:v="urn:schemas-microsoft-com:vml" '
        f'xmlns:w="urn:schemas-microsoft-com:office:word" href="{url}" '
        'style="height:54px;v-text-anchor:middle;width:290px" arcsize="22%" stroke="f" '
        f'fillcolor="{_PURPLE}"><w:anchorlock/><center style="color:#ffffff;{SANS};font-size:18px;font-weight:bold">'
        f"{label}</center></v:roundrect><![endif]--><!--[if !mso]><!-->"
        '<table role="presentation" align="center" cellpadding="0" cellspacing="0" border="0">'
        f'<tr><td align="center" bgcolor="{_PURPLE}" style="background:{_PURPLE};border-radius:12px">'
        f'<a href="{url}" style="display:inline-block;padding:14px 34px;border:1px solid {_PURPLE};'
        f"border-radius:12px;background-color:{_PURPLE};{SANS};font-size:18px;line-height:24px;font-weight:bold;"
        f'color:#ffffff;text-decoration:none">{label}</a></td></tr></table><!--<![endif]-->{small_print}</td></tr>'
    )


def _footer(receipt: Receipt) -> str:
    base = f"{SANS};font-size:15px;color:#fcf1de"
    # Um e-mail longo precisa quebrar; um telefone partido em duas linhas fica difícil de ler.
    channels = " ou ".join(
        _anchor(link, _BREAK if link.url.startswith("mailto:") else "white-space:nowrap")
        for link in _channels(receipt.contact)
    )
    questions = (
        f'<p style="margin:0 0 4px;{base};line-height:24px">{_QUESTIONS}</p>'
        f'<p style="margin:0 0 18px;{base};line-height:24px;{_BREAK}">{channels}</p>'
        if channels
        else ""
    )
    links = " &nbsp;&nbsp; ".join(_anchor(link, "white-space:nowrap") for link in _site_links(receipt))
    site = f'<p style="margin:0 0 20px;{base};line-height:30px">{links}</p>' if links else ""
    return (
        f'{_GRASS}<tr><td align="center" bgcolor="{_NIGHT}" style="padding:28px 20px 30px;background-color:{_NIGHT}">'
        f'<p style="margin:0 0 4px;{SANS};font-size:20px;line-height:28px;font-weight:bold;color:{_LIGHT}">'
        f"{escape(COUPLE)}</p>"
        f'<p style="margin:0 0 18px;{SANS};font-size:16px;line-height:24px;color:#fcf1de">{WEDDING_DAY}</p>'
        f"{questions}{site}"
        f'<p style="margin:0;{SANS};font-size:14px;line-height:21px;color:#d2c8e8">'
        f"{escape(_wording(receipt).legal)}</p>"
        "</td></tr>"
    )


def _anchor(link: _Link, wrapping: str) -> str:
    return f'<a href="{escape(link.url)}" style="{_LINK};{wrapping}">{escape(link.label)}</a>'
