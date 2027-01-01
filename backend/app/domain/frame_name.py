"""O nome que o casal vai imprimir no quadro físico da casa.

Ele não passa pela moderação do mural: nunca é publicado no site, e quem monta o quadro é o casal. Daqui só saem o que
não se imprime e os espaços que sobram. A saída é texto puro: quem exibe (Angular ou e-mail HTML) faz o escape.
"""

import unicodedata
from typing import Final

from app.domain.characters import ZWJ, is_forbidden, is_visible, joins_emoji
from app.domain.errors import FieldError, InvalidInputError
from app.domain.models import FRAME_NAME_MAX_LENGTH

# Ocupam lugar na linha sem mostrar nada: quem os usou queria um espaço.
_BLANKS: Final = str.maketrans(dict.fromkeys("\u2800\u3164\uffa0", " "))


def clean_frame_name(raw: str) -> str | None:
    """O nome é opcional: em branco, ou só com o que não se vê, vale como ausente."""
    # Primeiro os espaços: apagada como caractere de controle, a quebra de linha grudaria duas palavras.
    spaced = " ".join(unicodedata.normalize("NFC", raw).translate(_BLANKS).split())
    kept = "".join(char for char in spaced if char == ZWJ or not is_forbidden(char))
    joined = "".join(char for index, char in enumerate(kept) if char != ZWJ or joins_emoji(kept, index))
    text = unicodedata.normalize("NFC", " ".join(joined.split()))
    if not is_visible(text):
        return None
    if len(text) > FRAME_NAME_MAX_LENGTH:
        message = f"Use no máximo {FRAME_NAME_MAX_LENGTH} caracteres."
        raise InvalidInputError(errors=(FieldError("frame_name", message),))
    return text
