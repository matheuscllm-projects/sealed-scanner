"""Acompanha palavra_que_sobra.py; IGUAL em todos os scanners."""
import pytest

from palavra_que_sobra import finishes, leftover

N = "Prismatic Evolutions 074/131"


@pytest.mark.parametrize("title,product,neutral", [
    ("Eevee 074/131", "Eevee", N), ("Pokémon Eevee (74/131) NM", "Eevee - 074/131", N), ("EEVEE Prismatic Evolutions", "Eevee", N),
    ("Eevee (Masterball)", "Eevee (Master Ball Pattern)", N), ("Eevee Pre-Release", "Eevee (Prerelease)", N),
    ("Eevee Reverse Foil", "Eevee Reverse Holofoil", N), ("Eevee 1st Ed", "Eevee 1st Edition", N), ("Eevee 1ª Edição", "Eevee First Edition", N),
    ("Eevee (Alternate Art)", "Eevee Alt Art", N), ("Brock's Onix", "Brocks Onix", N), ("Eevee V 074", "Eevee V", N),
    ("Goku FB1-1", "Goku", "FB01-001"), ("Eevee 2025", "Eevee", N), ("Eevee v2", "Eevee (Version 2)", N)])
def test_mesma_versao_nao_sobra_nada(title, product, neutral):
    assert leftover(title, product, neutral) == ([], [])


@pytest.mark.parametrize("extra", ["Master Ball", "Staff", "Gold", "Box Topper", "Championship", "#2.2", "v2", "v.2", "ver. 2", "Print 2", "1st Ed",
                                   "Play! Pokemon", "POP 5", "Full Art", "Stamped", "Red Cheeks", "Xyzzy", "Black", "4/130", "JP", "Shadowless"])
def test_palavra_de_um_lado_so_aparece_nos_dois_sentidos(extra):
    a, b = leftover(f"Eevee {extra} 074/131", "Eevee", N)
    assert a and not b
    a, b = leftover("Eevee 074/131", f"Eevee {extra}", N)
    assert b and not a


def test_carta_com_o_nome_do_padrao():
    assert leftover("Master Ball 153/162", "Master Ball", "153/162") == ([], [])
    assert leftover("Master Ball (Master Ball) 153/162", "Master Ball", "153/162") == (["masterball"], [])
    assert leftover("Master Ball 153/162", "Master Ball (Master Ball Pattern)", "153/162") == ([], ["masterball"])


@pytest.mark.parametrize("text,expected", [
    ("Rev. Foil", {"reverse"}), ("R-Holo", {"reverse"}), ("R/H", {"reverse"}), ("RevHolo", {"reverse"}), ("rev.foil", {"reverse"}), ("Rvs Holo", {"reverse"}),
    ("Reverse Holofoil", {"reverse"}), ("Holo Foil", {"holo"}), ("Nonfoil", {"nonholo"}), ("Non-Holo", {"nonholo"}), ("sem foil", {"nonholo"}),
    ("Non Rev Holo", {"nonreverse"}), ("Holographic", {"holo"}), ("Normal", {"normal"}), ("Mirror", set()), ("", set())])
def test_acabamento(text, expected):
    assert finishes(text) == expected


@pytest.mark.parametrize("title,product,sides", [
    ("Nami (Championship 2024)", "Nami (Championship 2023)", (["2024"], ["2023"])), ("CS 2024 Event Pack", "CS 2023 Event Pack", (["2024"], ["2023"])),
    ("Nami (Championship 2024)", "Nami (Championship 2024)", ([], [])), ("Nami 2024 (Championship)", "Nami (Championship)", ([], []))])
def test_ano_so_e_neutro_quando_um_lado_nao_traz(title, product, sides):
    assert leftover(title, product) == sides


ARTS = [("Umbreon VMAX 215/203", "Umbreon VMAX (Alternate Art Secret)", "215/203"), ("Goku (SPR)", "Goku (SPR) (Special Rare)", ""), ("Goku", "Goku (SPR)", ""),
        ("Mew ex", "Mew ex (Special Illustration Rare)", ""), ("Mew", "Mew (Full Art)", "")]


@pytest.mark.parametrize("title,product,neutral", ARTS)
def test_arte_que_so_o_produto_diz(title, product, neutral):
    assert leftover(title, product, neutral, only_product=True) == ([], [])
    assert leftover(title, product, neutral)[1]                                   # outro produto com o mesmo número: a conferir
    assert leftover(product, title, neutral, only_product=True)[0]                # do lado do anúncio nada muda


@pytest.mark.parametrize("extra", ["Master Ball Pattern", "Poke Ball", "Cosmos", "Stamped", "Prerelease", "Staff", "1st Edition", "Shadowless", "Gold", "Black", "Parallel", "Manga",
                                   "Xyzzy"])
def test_padrao_e_tiragem_sobram_mesmo_com_produto_unico(extra):
    assert leftover("Pikachu 1/100", f"Pikachu {extra}", "1/100", only_product=True)[1]


@pytest.mark.parametrize("said", ["[Pré-Venda] Goku", "Goku pre venda", "Goku PRÉ VENDA", "Goku Pre-Order", "Preorder Goku"])
def test_pre_venda_nao_e_versao(said):
    assert leftover(said, "Goku") == ([], []) == leftover("Goku", said)


@pytest.mark.parametrize("a,b,same", [
    ("Nidoran♀", "Nidoran ♀", True), ("Nidoran♀", "Nidoran F", True), ("Nidoran♂", "Nidoran (M)", True), ("Nidoran Fêmea", "Nidoran♀", True),
    ("Nidoran Macho", "Nidoran Male", True), ("Nidoran♀", "Nidoran♂", False), ("Nidoran F", "Nidoran M", False), ("Nidoran", "Nidoran♂", False),
    ("Nidoran♀\ufe0f", "Nidoran♀", True)])
def test_sexo_do_nidoran(a, b, same):
    assert (leftover(a, b) == ([], [])) is same
