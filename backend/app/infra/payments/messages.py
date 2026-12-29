"""Textos de recusa que o gateway real e o simulado precisam dar iguais."""

from typing import Final

_ONE_DECLINED: Final = (
    "O primeiro cartão não foi aprovado. Nada foi cobrado em nenhum dos dois. Confira os dados ou use outro cartão.",
    "O segundo cartão não foi aprovado. Nada foi cobrado em nenhum dos dois. Confira os dados ou use outro cartão.",
)
_BOTH_DECLINED: Final = (
    "Os dois cartões não foram aprovados e nada foi cobrado. Confira os dados, use outros cartões ou pague com Pix."
)


def two_cards_declined(*, first: bool, second: bool) -> str:
    if first and second:
        return _BOTH_DECLINED
    return _ONE_DECLINED[0 if first else 1]
