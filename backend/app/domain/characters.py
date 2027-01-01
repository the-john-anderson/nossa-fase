"""Quais caracteres aparecem na tela e quais só atrapalham quem lê: controle, formatação e espaços disfarçados."""

import unicodedata
from typing import Final

ZWJ: Final = "\u200d"
VARIATION_SELECTORS: Final = frozenset({"\ufe0e", "\ufe0f"})
_SKIN_TONES: Final = frozenset(map(chr, range(0x1F3FB, 0x1F400)))
_ZWJ_ARROWS: Final = frozenset("↔↕")
# Letras e marcas que aparecem como espaço vazio, embora o Unicode não as classifique como formatação.
_INVISIBLE: Final = frozenset(
    "\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0\U0001d159"
) | frozenset(map(chr, [*range(0xFE00, 0xFE0E), *range(0xE0100, 0xE01F0)]))
_FORBIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})
_EMOJI_PLANE: Final = range(0x1F000, 0x1FB00)


def is_forbidden(char: str) -> bool:
    if char in _INVISIBLE:
        return True
    category = unicodedata.category(char)
    # Emojis mais novos que a tabela Unicode do Python aparecem como não atribuídos (Cn).
    return category in _FORBIDDEN_CATEGORIES or (category == "Cn" and ord(char) not in _EMOJI_PLANE)


def is_visible(text: str) -> bool:
    """Tem pelo menos uma letra, um número, uma pontuação ou um símbolo: acentos soltos não contam."""
    return any(unicodedata.category(char)[0] in "LNPS" for char in text)


def joins_emoji(text: str, index: int) -> bool:
    """Diz se o ZWJ nesta posição une dois emojis, como nos de família."""
    before = index - 1
    while before >= 0 and (text[before] in VARIATION_SELECTORS or text[before] in _SKIN_TONES):
        before -= 1
    return before >= 0 and index + 1 < len(text) and _is_emoji(text[before]) and _is_emoji(text[index + 1])


def _is_emoji(char: str) -> bool:
    return unicodedata.category(char) == "So" or char in _ZWJ_ARROWS or ord(char) in _EMOJI_PLANE
