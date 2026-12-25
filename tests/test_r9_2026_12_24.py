"""r9: palavra que sobra no título sai da mediana (venda) e vai a conferir (compra); neutros conhecidos seguem.
Títulos de exemplo, offline."""
from pathlib import Path

import pytest

import build_ebay_reference as BE
import sealed_arbitrage_scanner as S
from lib import sold_importers as SI

_DATA = S.load_yaml(Path(S.SCRIPT_DIR) / "sku_registry.yaml", "sku_registry.yaml")
SKUS = {s.id: s for s in S.build_registry(_DATA)}

PACK, BOX = "jtg-pack-en", "ssp-booster-box-en"


@pytest.mark.parametrize("sku,titulo", [
    (BOX, "Pokemon Surging Sparks Booster Box 1st Ed"),
    (BOX, "Pokemon Surging Sparks Booster Box JP"),
    (BOX, "Pokemon Surging Sparks Booster Box Asia"),
    (BOX, "Pokemon Surging Sparks Booster Box Unsealed"),
    (BOX, "Pokemon Surging Sparks Booster Box No Shrink"),
    (BOX, "Pokemon Surging Sparks Booster Box Repack"),
    (BOX, "Pokemon Surging Sparks Booster Box Proxy"),
    (BOX, "Pokemon Surging Sparks Booster Box Fan Made"),
    (BOX, "Pokemon Surging Sparks Booster Box Mystery"),
    (BOX, "Pokemon Surging Sparks Booster Box Break"),
    (BOX, "Pokemon Surging Sparks Booster Box Pick Your"),
    (BOX, "Yamato Surging Sparks Booster Box"),
    (PACK, "Pikachu (Journey Together Booster Pack)"),
    (PACK, "Journey Together Booster Pack SV10"),      # número de outra coleção
    (PACK, "24 Journey Together Booster Pack"),
])
def test_palavra_que_sobra_vai_a_conferir_e_nao_conta_como_venda(sku, titulo):
    assert S.title_doubt(titulo, SKUS[sku])
    assert not SI.sold_title_passes_gate(titulo, SKUS[sku])


@pytest.mark.parametrize("sku,titulo", [
    (PACK, "Journey Together Booster Pack"),
    (PACK, "Pokemon Journey Together Booster Pack Factory Sealed Free Shiping"),
    (PACK, "(ING) Booster Avulso - Escarlate e Violeta 9 - Amigos de Jornada"),
    (PACK, "Pokemon SV9 Journey Together Booster Pack"),
    (PACK, "Journey Together Single Booster Pack"),
    (PACK, "Journey Together Loose Booster Pack"),
    (BOX, "Pokemon Surging Sparks Booster Box Factory Shrink"),
    (BOX, "Pokemon Surging Sparks Booster Box Shrink Wrapped"),
    (BOX, "Pokemon SV8 Surging Sparks Booster Box"),
])
def test_titulo_limpo_conta_como_venda(sku, titulo):
    assert SI.sold_title_passes_gate(titulo, SKUS[sku])


@pytest.mark.parametrize("titulo", ["Journey Together Booster Pack Pre-Order",
                                    "Journey Together Booster Pack Pré-Venda"])
def test_pre_venda_nao_e_palavra_que_sobra_na_venda(titulo):
    sku = SKUS[PACK]
    assert not S.extra_words(titulo, sku.id, sku.name, sku.set_terms, sku.set_code)


def test_carta_avulsa_com_nome_da_colecao_lacrada_nao_vale_como_o_produto():
    data = S.load_yaml(Path(S.SCRIPT_DIR) / "sku_registry_onepiece.yaml", "sku_registry_onepiece.yaml")
    sku = next(s for s in S.build_registry(data) if s.id == "pcc-best-selection-vol-4-en")
    titulo = "Yamato (Premium Card Collection -Best Selection Vol. 4-)"
    assert "yamato" in S.title_doubt(titulo, sku)
    assert not SI.sold_title_passes_gate(titulo, sku)


def test_anuncio_ativo_recusado_so_pela_palavra_que_sobra_continua_no_log():
    titulo = "Pokemon Surging Sparks Booster Box Repack"
    assert not BE.title_passes_gate(titulo, SKUS[BOX])
    assert BE.title_passes_gate(titulo, SKUS[BOX], ignore_quantity=True)     # o laço do log usa este par
