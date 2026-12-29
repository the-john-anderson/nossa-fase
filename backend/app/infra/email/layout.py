"""Forma dos e-mails, em HTML e em texto puro. Tudo passa por escape aqui, inclusive o que o convidado escreveu.

O HTML é de tabelas com estilo embutido, que é o que o Outlook, o Gmail e o celular entendem, e não busca nada fora:
nem imagem, nem fonte, nem rastreador. As cores são as do site: a folha clara do pagamento e, no modo escuro, a noite.
"""

import re
from html import escape
from itertools import groupby
from typing import Final, NamedTuple

type Row = tuple[str, str]


class Tone(NamedTuple):
    ink: str
    paper: str
    edge: str


class Section(NamedTuple):
    title: str
    rows: tuple[Row, ...]
    # Valores em dinheiro ficam alinhados à direita.
    priced: bool = False


class Quote(NamedTuple):
    title: str
    text: str
    caption: str


class Letter(NamedTuple):
    subject: str
    # O resumo que a caixa de entrada mostra ao lado do assunto.
    preview: str
    tone: Tone
    label: str
    title: str
    intro: tuple[str, ...]
    highlights: tuple[Row, ...]
    details: Section
    code: Row | None = None
    items: Section | None = None
    quote: Quote | None = None
    notes: tuple[str, ...] = ()


DONE: Final = Tone(ink="#0c3d20", paper="#dcf3e2", edge="#1d6b3c")
WAITING: Final = Tone(ink="#5b3a00", paper="#ffe9bf", edge="#d99a1c")
PROBLEM: Final = Tone(ink="#5a120d", paper="#fce4e1", edge="#b3261e")

BRAND: Final = "Nossa Fase"
COUPLE: Final = "John & Laila"
WEDDING_DAY: Final = "29 de maio de 2027"
_SIGNATURE: Final = f"{COUPLE}, {WEDDING_DAY}"
_URL: Final = re.compile(r"https?://\S+")

SANS: Final = "font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO: Final = "font-family:Consolas,Menlo,'Courier New',Courier,monospace"
TABLE: Final = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
_NIGHT: Final = "#1c1838"

_DUSK: Final = (
    "#5c2f86",
    "#b0447f",
    "#f0705a",
    "#ffb14d",
    "#ffe08a",
    "#ffe08a",
    "#ffb14d",
    "#f0705a",
    "#b0447f",
    "#5c2f86",
)
_PIXELS: Final = {
    ".": _NIGHT,
    "R": "#e0483e",
    "S": "#3f6fd8",
    "W": "#fff1d6",
    "L": "#ffd166",
    "D": "#8a5230",
    "G": "#56b34a",
    "T": "#8a5230",
    "H": "#ff5d6c",
    "g": "#3f8a45",
    "k": "#d4945a",
    "d": "#a5683a",
}
# Uma letra por bloco, 50 por linha: cada bloco ocupa 2% da largura.
_SCENE: Final = (
    ".......R..............HH..HH..............S.......",
    "......RRR............HHHHHHHH............SSS......",
    ".....RRRRR.....GG....HHHHHHHH....GG.....SSSSS.....",
    "....RRRRRRR...GGGG....HHHHHH....GGGG...SSSSSSS....",
    ".....WLWDW....GGGG.....HHHH.....GGGG....WDWLW.....",
    ".....WWWDW.....TT.......HH.......TT.....WDWWW.....",
    "gggggggggggggggggggggggggggggggggggggggggggggggggg",
    "kkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkk",
    "kdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkdkkkd",
)

HEAD_META: Final = (
    '<meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width,initial-scale=1">'
    '<meta name="color-scheme" content="light dark">'
    '<meta name="supported-color-schemes" content="light dark">'
    # Sem isto, o celular transforma a linha digitável e o código do pedido em telefone.
    '<meta name="format-detection" content="telephone=no,date=no,address=no,email=no,url=no">'
)

# As classes só servem ao modo escuro: sem suporte a <style>, o e-mail fica como na folha clara.
_STYLE: Final = (
    ":root{color-scheme:light dark;supported-color-schemes:light dark}"
    "a{color:#2c3f94}"
    "@media (prefers-color-scheme:dark){"
    ".page{background-color:#151130!important}"
    ".card{background-color:#231e45!important}"
    ".box{background-color:#352e61!important}"
    ".line{border-color:#574e86!important}"
    ".ink{color:#fcf1de!important}"
    ".soft{color:#d2c8e8!important}"
    ".accent,a{color:#ffc24b!important}"
    "}"
)
# Preenche o resto da prévia, para a caixa de entrada não emendar nela o começo da carta.
_PREVIEW_PADDING: Final = "&#847;&zwnj;&nbsp;" * 60


def to_text(letter: Letter) -> str:
    blocks: list[tuple[str, ...]] = [
        (f"{BRAND.upper()} | {COUPLE}",),
        (letter.label.upper(), letter.title),
        letter.intro,
    ]
    if letter.code is not None:
        blocks.append(_lines((letter.code,)))
    blocks.append(_lines(letter.highlights))
    if letter.items is not None:
        blocks.append((letter.items.title.upper(), *_lines(letter.items.rows)))
    if letter.quote is not None:
        blocks.append((letter.quote.title.upper(), letter.quote.text, letter.quote.caption))
    blocks += [(letter.details.title.upper(), *_lines(letter.details.rows)), letter.notes, (_SIGNATURE,)]
    return "\n\n".join("\n".join(block) for block in blocks if block)


def _lines(rows: tuple[Row, ...]) -> tuple[str, ...]:
    return tuple(f"{label}: {value}" for label, value in rows)


def to_html(letter: Letter) -> str:
    return (
        f'<!DOCTYPE html><html lang="pt-BR"><head>{HEAD_META}'
        f"<title>{escape(letter.subject)}</title><style>{_STYLE}</style></head>"
        '<body class="page" style="margin:0;padding:0;background-color:#e7e7f1">'
        f"{hidden_preview(letter.preview)}"
        f'{TABLE} class="page" style="background-color:#e7e7f1"><tr><td align="center" style="padding:16px 8px">'
        # O Outlook do Windows não entende max-width.
        '<!--[if mso]><table role="presentation" width="600" align="center"><tr><td><![endif]-->'
        f'{TABLE} class="card" style="max-width:600px;margin:0 auto;background-color:#ffffff;text-align:left">'
        f"<tr><td>{_HEADER}</td></tr>"
        f'<tr><td class="ink" style="padding:28px 24px;{SANS};font-size:16px;line-height:24px;color:#1a1a23">'
        f"{_body(letter)}</td></tr></table>"
        "<!--[if mso]></td></tr></table><![endif]-->"
        "</td></tr></table></body></html>"
    )


def hidden_preview(text: str) -> str:
    return (
        '<div style="display:none;max-height:0;overflow:hidden;opacity:0;font-size:1px;line-height:1px;mso-hide:all">'
        f"{escape(text)}{_PREVIEW_PADDING}</div>"
    )


def _strip(colors: tuple[str, ...], *, height: int) -> str:
    """Uma linha de blocos. Os vizinhos da mesma cor viram uma célula só."""
    share = 100 // len(colors)
    cells = "".join(
        f'<td width="{share * len(list(run))}%" height="{height}" '
        f'style="background-color:{color};height:{height}px;font-size:0;line-height:0"></td>'
        for color, run in groupby(colors)
    )
    return f'{TABLE} style="table-layout:fixed"><tr>{cells}</tr></table>'


_HEADER: Final = (
    f'<div aria-hidden="true">{_strip(_DUSK, height=8)}</div>'
    f'{TABLE} style="background-color:{_NIGHT}"><tr>'
    f'<td align="center" style="padding:24px 16px 20px;background-color:{_NIGHT}">'
    f'<p style="margin:0;{MONO};font-size:30px;line-height:36px;font-weight:bold;letter-spacing:3px;color:#ffc24b">'
    f"{BRAND}</p>"
    f'<p style="margin:4px 0 0;{SANS};font-size:16px;line-height:24px;color:#fcf1de">{escape(COUPLE)}</p>'
    "</td></tr></table>"
    '<div aria-hidden="true">'
    f"{''.join(_strip(tuple(_PIXELS[pixel] for pixel in row), height=10) for row in _SCENE)}</div>"
)


def _body(letter: Letter) -> str:
    status = (
        '<p style="margin:0 0 12px"><span style="display:inline-block;padding:4px 12px;font-size:14px;'
        f"line-height:20px;font-weight:bold;background-color:{letter.tone.paper};color:{letter.tone.ink};"
        f'border-left:6px solid {letter.tone.edge}">{escape(letter.label)}</span></p>'
        '<h1 class="ink" style="margin:0 0 16px;font-size:26px;line-height:32px;font-weight:bold;color:#1a1a23">'
        f"{escape(letter.title)}</h1>"
    )
    intro = (f'<p style="margin:0 0 12px;word-break:break-word">{escape(line)}</p>' for line in letter.intro)
    parts = [status, *intro]
    if letter.code is not None:
        parts.append(_code(letter.code))
    parts.append(_highlights(letter.highlights, letter.tone))
    if letter.items is not None:
        parts.append(_section(letter.items))
    if letter.quote is not None:
        parts.append(_quote(letter.quote))
    parts += [_section(letter.details), _closing(letter.notes)]
    return "".join(parts)


def _code(code: Row) -> str:
    label, value = code
    return (
        f'{TABLE} style="margin:20px 0 0"><tr>'
        '<td class="box line" style="padding:16px;background-color:#f6f6fb;border:2px dashed #6c6e80">'
        f'<p class="soft" style="margin:0 0 8px;font-size:14px;line-height:20px;color:#454754">{escape(label)}</p>'
        f'<p class="ink" style="margin:0;{MONO};font-size:19px;line-height:30px;font-weight:bold;color:#1a1a23;'
        f'word-break:break-word">{escape(value)}</p></td></tr></table>'
    )


def _highlights(rows: tuple[Row, ...], tone: Tone) -> str:
    lines = "".join(
        f'<p class="soft" style="margin:0;font-size:14px;line-height:20px;color:#454754">{escape(label)}</p>'
        '<p class="ink" style="margin:0 0 6px;font-size:30px;line-height:38px;font-weight:bold;color:#1a1a23">'
        f"{escape(value)}</p>"
        for label, value in rows
    )
    return (
        f'{TABLE} style="margin:20px 0 0"><tr><td class="box" style="padding:14px 16px 8px;background-color:#f0f0f7;'
        f'border-left:6px solid {tone.edge}">{lines}</td></tr></table>'
    )


def _heading(title: str) -> str:
    return (
        '<h2 class="accent" style="margin:28px 0 8px;font-size:18px;line-height:24px;font-weight:bold;color:#2c3f94">'
        f"{escape(title)}</h2>"
    )


def _section(section: Section) -> str:
    label_cell, value_cell = ("", ' align="right" nowrap') if section.priced else (' width="34%"', "")
    value_style = "white-space:nowrap" if section.priced else "word-break:break-word"
    rows = "".join(
        f'<tr><td class="soft line"{label_cell} valign="top" style="padding:8px 12px 8px 0;'
        f'border-top:1px solid #c9c9d6;font-size:16px;line-height:24px;color:#454754">{escape(label)}</td>'
        f'<td class="ink line"{value_cell} valign="top" style="padding:8px 0;border-top:1px solid #c9c9d6;'
        f'font-size:16px;line-height:24px;font-weight:bold;color:#1a1a23;{value_style}">'
        f"{_value(value, priced=section.priced)}</td></tr>"
        for label, value in section.rows
    )
    return f"{_heading(section.title)}{TABLE}>{rows}</table>"


def _value(value: str, *, priced: bool) -> str:
    rendered = multiline(value)
    return rendered.replace(" ", "&nbsp;") if priced else rendered


def _quote(quote: Quote) -> str:
    return (
        f"{_heading(quote.title)}{TABLE}><tr>"
        '<td class="box ink" style="padding:14px 16px;background-color:#f6f6fb;border-left:6px solid #ff93b4;'
        f'font-size:16px;line-height:24px;color:#1a1a23;word-break:break-word">{multiline(quote.text)}</td></tr></table>'
        '<p class="soft" style="margin:8px 0 0;font-size:14px;line-height:20px;color:#454754;word-break:break-word">'
        f"{escape(quote.caption)}</p>"
    )


def _closing(notes: tuple[str, ...]) -> str:
    small_print = "".join(
        '<p class="soft" style="margin:0 0 10px;font-size:14px;line-height:21px;color:#454754;word-break:break-word">'
        f"{_linked(note)}</p>"
        for note in notes
    )
    return (
        f'{TABLE} style="margin:28px 0 0"><tr><td class="line" style="padding:20px 0 0;border-top:2px solid #c9c9d6">'
        f'{small_print}<p class="ink" style="margin:6px 0 0;font-size:16px;line-height:24px;font-weight:bold;'
        f'color:#1a1a23">{escape(_SIGNATURE)}</p></td></tr></table>'
    )


def multiline(value: str) -> str:
    return escape(value).replace("\n", "<br>")


def _linked(note: str) -> str:
    """Só para as notas, que são textos nossos: um endereço escrito pelo convidado nunca vira link."""
    return _URL.sub(r'<a href="\g<0>">\g<0></a>', escape(note))
