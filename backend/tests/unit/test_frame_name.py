"""O nome do quadro: some só o que não se imprime, e o resto fica como a pessoa escreveu."""

import re
import unicodedata
from typing import Final

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.domain.errors import InvalidInputError, MessageRejectedError
from app.domain.frame_name import clean_frame_name
from app.domain.moderation import clean_nickname

NAME: Final = "Tio Carlos e Tia Ana"
SPACED: Final = [
    "  Tio Carlos   e  Tia Ana ",
    "Tio Carlos\ne\nTia Ana",
    "\tTio Carlos\r\n\r\ne Tia\tAna\r\n",
    "Tio Carlos\x0be\x0cTia\x85Ana",
    "Tio Carlos\u2028e\u2029Tia Ana",
    "Tio\u00a0Carlos\u2003e\u202fTia\u3000Ana",
    # Para o Unicode são letra e símbolo, mas na tela são um espaço.
    "Tio\u3164Carlos\u2800e\uffa0Tia Ana",
]
UNPRINTABLE: Final = [
    "Tio\x00 Carlos e\x1b Tia Ana\x7f",
    "\ufeffTio Car\u200blos e\u2060 Tia\u00ad Ana",
    "\u202eTio Carlos\u202c e \u2066Tia Ana\u2069\u200f",
    "Tio Carlos\ue000 e Tia\ufdd0 Ana",
    # Entre dois espaços: some o invisível, e sobra um espaço só.
    "Tio \u200b Carlos e \u3164 Tia Ana \u2800",
]
# Misturados, os casos que o texto aleatório quase nunca junta.
AWKWARD: Final = "aé1< \n\t\x00\u00a0\u00ad\u0301\u200b\u200d\u202e\u2028\u2066\u2800\u3164\ue000\ufe0f\ufeff❤↔🇧👩🏽"
# O Hypothesis prefere textos curtos: sem o mínimo, o limite de 60 quase nunca seria alcançado.
TYPED: Final = st.one_of(st.text(), st.text(AWKWARD), st.text(AWKWARD, min_size=60))
NOT_PRINTED: Final = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"})
LOOSE_JOINER: Final = re.compile(r"(?:^|[\w\s])\u200d|\u200d(?:[\w\s]|$)")


@pytest.mark.parametrize("raw", [NAME, *SPACED, *UNPRINTABLE])
def test_only_what_is_not_printed_goes_away(raw: str) -> None:
    """A quebra de linha vira espaço em vez de sumir: apagada, ela grudaria duas palavras."""
    assert clean_frame_name(raw) == NAME


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "\n\r\n\t", "\u00a0\u3000", "\x00\x1b", "\u200b\u200d\ufeff", "\u202e\u202c", "\u3164\u2800", "\u0301"],
)
def test_a_blank_name_counts_as_absent(raw: str) -> None:
    assert clean_frame_name(raw) is None


@pytest.mark.parametrize("blank", ["\u2800", "\u3164"])
def test_a_blank_that_is_not_a_space_still_separates_words(blank: str) -> None:
    """O Unicode os chama de símbolo e de letra. Apagados, grudariam o nome do casal."""
    assert clean_frame_name(f"Ana{blank}Bia") == "Ana Bia"
    assert clean_frame_name(f"{blank}Ana{blank}{blank}Bia{blank}") == "Ana Bia"


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        # Só depois de sair o invisível do meio é que a letra e o acento se juntam.
        ("Jose\u200b\u0301", "José"),
        ("A\u00ad\u0302ngela", "Ângela"),
        ("\u1112\u200b\u1161\u11ab", "\ud55c"),
        ("Jose\u200d\u0301", "José"),
    ],
)
def test_cleaning_twice_changes_nothing(raw: str, cleaned: str) -> None:
    assert clean_frame_name(raw) == cleaned
    assert clean_frame_name(cleaned) == cleaned


def test_accents_are_composed() -> None:
    assert clean_frame_name("Jose\u0301 e A\u0302ngela") == "José e Ângela"


@pytest.mark.parametrize("raw", ["a" * 60, "e\u0301" * 60, f" {'a' * 29}\r\n{'b' * 30}\u200b "])
def test_sixty_characters_fit(raw: str) -> None:
    """Conta o que vai para a parede, e não o que foi digitado."""
    name = clean_frame_name(raw)
    assert name is not None
    assert len(name) == 60


@pytest.mark.parametrize("raw", ["a" * 61, "e\u0301" * 61, f"{'a' * 30} {'b' * 30}"])
def test_sixty_one_do_not(raw: str) -> None:
    with pytest.raises(InvalidInputError) as caught:
        _ = clean_frame_name(raw)
    assert caught.value.errors == (("frame_name", "Use no máximo 60 caracteres."),)


@pytest.mark.parametrize(
    "name",
    [
        "Família Silva 👨‍👩‍👧‍👦",
        "Os primos do Brasil 🇧🇷",
        "Bia e Duda 🏳️‍🌈",
        "Rafa 👩🏽‍🤝‍👨🏿 Léo",
        "Time 1️⃣ ❤️‍🔥",
        "🙂‍↔️",
    ],
)
def test_whole_emoji_survive(name: str) -> None:
    assert clean_frame_name(name) == name


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("Tia\u200d Ana", "Tia Ana"),
        ("T\u200dia Ana\u200d", "Tia Ana"),
        ("\u200d👩 Ana", "👩 Ana"),
        ("👩\u200d Ana", "👩 Ana"),
        ("Ana\u200d👩", "Ana👩"),
        ("👩\u200d\u200d👧", "👩👧"),
        # A nota musical só vira duas peças na normalização.
        ("\U0001d15e\u200d👩", "\U0001d157\U0001d165👩"),
    ],
)
def test_a_joiner_that_joins_nothing_goes_away(raw: str, cleaned: str) -> None:
    assert clean_frame_name(raw) == cleaned


@pytest.mark.parametrize(
    "name",
    ["tiocarlos.com.br", "https://golpe.com", "tio@example.com", "<b>Tio Carlos</b>", "A\u0335\u0335\u0335na"],
)
def test_what_the_mural_refuses_is_only_text_here(name: str) -> None:
    """O nome não vai para o site: quem lê é o casal, e quem o exibe faz o escape."""
    with pytest.raises(MessageRejectedError):
        _ = clean_nickname(name, max_length=60)
    assert clean_frame_name(name) == name


@given(TYPED)
def test_whatever_is_typed_comes_out_ready_to_print(raw: str) -> None:
    try:
        name = clean_frame_name(raw)
    except InvalidInputError:
        assert len(unicodedata.normalize("NFC", raw)) > 60
        return
    if name is None:
        assert not re.search(r"[a-zA-Z0-9]", raw)
        return
    assert 1 <= len(name) <= 60
    assert name == " ".join(name.split())
    assert unicodedata.is_normalized("NFC", name)
    assert not LOOSE_JOINER.search(name)
    # O Unicode chama estes dois de símbolo e de letra, mas na parede eles seriam um vazio.
    assert not {"\u2800", "\u3164"} & set(name)
    leftovers = {char for char in name if unicodedata.category(char) in NOT_PRINTED} - {"\u200d"}
    # Emojis mais novos que a tabela Unicode do Python aparecem como não atribuídos.
    assert not {char for char in leftovers if not "\U0001f000" <= char <= "\U0001faff"}
    assert clean_frame_name(name) == name
