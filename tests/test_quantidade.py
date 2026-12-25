"""Quantidade no título (24/12/2026): só uma forma de lote divide o preço. Títulos dos dois pareceres do ptbr
(pergunta 5 e os que davam errado aqui), nos três caminhos: anúncio ativo, venda nova e venda já guardada."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "scripts")]
import build_ebay_reference as BE  # noqa: E402
import sealed_arbitrage_scanner as S  # noqa: E402
from lib import sold_importers as SI  # noqa: E402
from test_precos_rodada_b_2026_12_23 import OP, RAW  # noqa: E402

REGS = {op: S.build_registry(raw) for op, raw in ((False, RAW), (True, OP))}
FOREIGN = {op: SI.build_foreign_signals(reg) for op, reg in REGS.items()}

# (título, SKU no anúncio ativo, "SKU /unidades" na venda). "/?" = lote sem contagem, fora da mediana. None = recusado.
# "OP|" = cadastro de One Piece.
TITULOS = [
    ("Surging Sparks Booster Box - Only 1 Left", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box 2 boxes left", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box 3 boxes in stock", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box 5 boxes available", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Elite Trainer Box - 3 ETBs available", "ssp-etb-en", "ssp-etb-en /1"),
    ("Surging Sparks Booster Bundle 4 bundles remaining", "ssp-bundle-en", "ssp-bundle-en /1"),
    ("Surging Sparks Booster Box - only 2 boxes", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Box Max 2 Boxes Per Customer", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box 1 of 2 boxes", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Box SV 8 Booster Boxes", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Box Series 8 Booster Boxes", None, "ssp-booster-box-en /?"),
    ("Journey Together Sleeved Booster Pack - Max 2 Packs Per Customer", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Journey Together Sleeved Booster Pack - Max Two Packs Per Customer", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Journey Together Sleeved Booster Pack only 2 packs", None, None),
    ("Journey Together Sleeved Booster Pack choose from two packs", None, "jtg-blister-1pack /?"),
    ("Journey Together Sleeved Booster Pack (1 pack)", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Journey Together Sleeved Booster Pack 1 of 4 art", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Journey Together Sleeved Booster Pack No. 8", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Journey Together Sleeved Booster Pack - 24 Packs Available", "jtg-blister-1pack", "jtg-blister-1pack /1"),
    ("Surging Sparks Booster Pack - Three Packs", None, "ssp-pack-en /?"),
    ("OP|One Piece OP-05 Booster Box 24 Packs", "op05-booster-box-en", "op05-booster-box-en /1"),
    ("OP|One Piece OP-05 Booster Box 24 Packs 6 Cards", "op05-booster-box-en", "op05-booster-box-en /1"),
    ("Surging Sparks Booster Box 36ct", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box 36 Packs", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Bundle (x6 Packs)", None, "ssp-bundle-en /1"),
    ("Surging Sparks Elite Trainer Box 9 Packs", "ssp-etb-en", "ssp-etb-en /1"),
    ("Surging Sparks Pokemon Center Elite Trainer Box 11 Packs", None, None),
    ("Surging Sparks Booster Box w/ 1 Pack Promo", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Surging Sparks Booster Box + 1 pack free", "ssp-booster-box-en", None),
    ("Surging Sparks Elite Trainer Box + 1 Promo Pack", "ssp-etb-en", None),
    ("OP|Two Legends - Booster Pack", "op08-booster-pack-en", "op08-booster-pack-en /1"),
    ("Pokemon 151 Booster Bundle", "sv151-booster-bundle-en", "sv151-booster-bundle-en /1"),
    ("Journey Together 3 Pack Blister", None, None),
    ("Journey Together Three Pack Blister", None, None),
    ("OP|One Piece Double Pack Set Vol. 2", "op05-double-pack-en", "op05-double-pack-en /1"),
    ("Surging Sparks Booster Box Vol 1/2", None, "ssp-booster-box-en /?"),
    ("Surging Sparks SV 8 Booster Box", "ssp-booster-box-en", "ssp-booster-box-en /1"),
    ("Lot of 2 Surging Sparks Booster Boxes left", None, "ssp-booster-box-en /2"),
    ("Set of 2 Surging Sparks Booster Boxes Available", None, "ssp-booster-box-en /2"),
    ("Surging Sparks Booster Box - 2 Boxes", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Box 18/36 Packs", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Box x 1 Pack", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Bundle x 6 Packs & x 6 Packs", None, None),
    ("Surging Sparks Elite Trainer Box x 36 Packs", None, "ssp-etb-en /?"),
    ("1/2 Surging Sparks Booster Box", None, "ssp-booster-box-en /?"),
    ("2x Surging Sparks Booster Box", None, "ssp-booster-box-en /2"),
    ("Journey Together 2x24 Sleeved Boosters", None, "jtg-blister-1pack /?"),
    ("2 Surging Sparks Booster Boxes", None, "ssp-booster-box-en /2"),
    ("Surging Sparks Booster Box 18 Packs", None, "ssp-booster-box-en /?"),
    ("Surging Sparks Booster Pack - Max 2 Packs Per Customer", "ssp-pack-en", "ssp-pack-en /1"),
    ("Surging Sparks Booster Pack only 2 packs", None, None),
    ("Surging Sparks Booster Pack 24 packs available", "ssp-pack-en", "ssp-pack-en /1"),
    ("Lot of 10 Surging Sparks Booster Packs", None, "ssp-pack-en /10"),
    ("10 Surging Sparks Booster Packs", None, "ssp-pack-en /10"),
    ("Surging Sparks 2 Booster Boxes", None, "ssp-booster-box-en /?"),
    ("Surging Sparks 2 Elite Trainer Boxes", None, "ssp-etb-en /?"),
    ("2 Surging Sparks Elite Trainer Boxes", None, "ssp-etb-en /2"),
    ("Surging Sparks Booster Pack x 10 Packs", None, "ssp-pack-en /10"),
    ("Surging Sparks Booster Pack - choose from two packs", None, "ssp-pack-en /?"),
    ("OP|500 Years in the Future - Booster Packs", None, None),
    ("OP|2 500 Years in the Future - Booster Packs", None, "op07-booster-pack-en /2"),
    ("OP|3x The Azure Sea's Seven Booster Boxes", None, "op14-booster-box-en /3"),
    ("OP|Lot of 2 Premium Booster Vol. 2 - Booster Packs", None, "prb02-booster-pack-en /2"),
    ("OP|Starter Deck 22: Ace & Newgate x 10 packs", None, "st22-starter-deck-en /?"),
    ("OP|One Piece Double Pack Set Vol. 2 x 10 packs", None, "op05-double-pack-en /?"),
    ("OP|One Piece Card Game Illustration Box Vol. 2 x 10 packs", None, "ilbox-vol2-en /?"),
    ("3 boxes left! Surging Sparks Booster Box", None, "ssp-booster-box-en /?"),
]


def _lido(rec):
    if not rec.get("sku_id"):
        return None
    return f"{rec['sku_id']} /" + (str(rec.get("units_in_lot") or "?") if rec.get("is_lot") else "1")


# r9 (24/12/2026): quantidade escrita que o nome do produto não traz nunca é neutra, nem o conteúdo da caixa nem o lote
# com contagem: estes saem do anúncio ativo e da mediana (a divisão por unidade deixa de valer para eles).
R9_FORA = ("only 2 boxes", "1 of 2 boxes", "8 Booster Boxes", "two packs", "1 of 4 art", "No. 8", "Three Packs",
           "Booster Box 24 Packs", "36ct", "36 Packs", "(x6 Packs)", "9 Packs", "Vol 1/2", "Booster Boxes", "- 2 Boxes", "18 Packs",
           "x 1 Pack", "1/2 Surging", "2x ", "2x24", "Elite Trainer Boxes", "10 Packs", "10 packs", "10 Surging",
           "Booster Packs", "3 boxes left!")


@pytest.mark.parametrize("title,ativo,venda", TITULOS)
def test_quantidade_nos_tres_caminhos(title, ativo, venda):
    op, title = title.startswith("OP|"), title.removeprefix("OP|")
    if any(t in title for t in R9_FORA):
        ativo = venda = None
    reg, foreign = REGS[op], FOREIGN[op]
    casam = [k.id for k in reg if BE.title_passes_gate(title, k, foreign[k.id]["terms"])]
    assert (casam[0] if len(casam) == 1 else None) == ativo
    lote, unidades = SI.detect_lot(title)
    nova = SI.match_records_to_skus([{"title": title, "is_lot": lote, "units_in_lot": unidades}], reg)[0]
    assert _lido(nova) == venda
    guardada, _ = SI.revalidate_stored_records([{"title": title, "is_lot": False, "units_in_lot": None}], reg)
    assert (_lido(guardada[0]) if guardada else None) == venda


# Sobra de quantidade (24/12/2026): no fim da leitura, quantidade diferente de 1 sem explicação vai para conferir.
SOBRA = [
    "2 Booster Box", "Booster Box 2 Booster Box", "{S} Booster Box 2 Elite Trainer Box", "{S} 2 Booster Bundle",
    "{S} Booster Box kit 2", "{S} Booster Box com 2", "{S} Booster Box duas", "{S} Booster Box 2un", "{S} Booster Box 2 und",
    "{S} Booster Box 2pcs", "{S} Booster Box Qty 2", "{S} Booster Box (2)", "{S} Booster Box - 2", "{S} Booster Box x two",
    "{S} Booster Box x dois", "Two {S} Booster Box", "Double {S} Booster Box", "{S} Booster Box pair", "{S} Booster Box duo",
    "Meia {S} Booster Box", "{S} Booster Box Half", "½ {S} Booster Box", "0.5 {S} Booster Box", "{S} Booster Box 0,5",
    "1/4 {S} Booster Box", "{S} Booster Box 1/3", "{S} Quarter Box Booster Box", "{S} Booster Box 50%",
    "Prismatic Evolutions 2 Elite Trainer Box", "{S} Elite Trainer Box 2 Pack", "{S} Booster Bundle 2-Pack", "{S} Booster Box 2ct",
    "{S} Booster Box-10", "{S} 2box", "{S} Booster Box 2boxes", "{S} 2ETB", "2x {S} Half Booster Box",
]
INTEIRO = [
    "{S} Booster Box 1/2 Price Shipping", "{S} Booster Box 1/2 off", "{S} Booster Box 50% off", "{S} Booster Box",
    "Megaevolução 3 Booster Pack", "Megaevolução 4 Caos Ascendente Booster Pack Lacrado", "Escarlate e Violeta 9 Booster Box",
    "{S} Booster Box 2025", "{S} Booster Box 36 Packs", "{S} Booster Pack Buy 2 Get 10% Off", "{S} Booster Pack Buy 2+ Save 5%",
    "{S} Booster Pack Item 5", "Double Pack Set Volume 3 9 packs", "Starter Deck 23: RED Shanks 18 packs",
    "{S} Elite Trainer Box [Evolutions 02] 10 cards per pack", "Premium Card Collection -6 assort vol.1-",
    "Double Pack Set Vol.3 - DP-03", "{S} 10-Card Booster Pack", "{S} Box Coleção Parceiro Inicial - Serie 2", "{S} Booster Box 1/2 dias", "{S} 3 Pack Blister Charmeleon 079 Promo", "{S} Booster Pack Sealed 22.03g 3.75mm", "{S} Booster Pack Ready to ship 2 you", "{S} Booster Pack Frete Gratis acima de 200",
]


@pytest.mark.parametrize("title", SOBRA)
def test_quantidade_que_sobra_nao_leva_preco_cheio(title):
    lote, unidades = SI.detect_lot(title.replace("{S}", "Surging Sparks"))
    assert lote and unidades != 1


@pytest.mark.parametrize("title", INTEIRO)
def test_numero_explicado_continua_com_preco(title):
    assert SI.detect_lot(title.replace("{S}", "Surging Sparks")) == (False, None)


@pytest.mark.parametrize("title", [
    "Meia Journey Together Booster Box", "Journey Together Booster Box Half", "Journey Together ½ Booster Box",
    "Journey Together Booster Box 0,5", "0.5 Journey Together Booster Box", "1/4 Journey Together Booster Box",
    "Journey Together Booster Box 1/3", "Journey Together Quarter Box",
])
def test_parte_da_caixa_na_compra(title):
    assert S.fake_or_partial(title)[0] == "parte_do_produto"


@pytest.mark.parametrize("title", ["Booster Box Journey Together 1/2 Price Shipping", "Booster Box 1/2 off",
                                   "Booster Box Half Price Shipping", "Booster Box Meia Noite",
                                   "(PT-BR) Blister Lycanroc Meia-Noite",
                                   "Booster Box 1/2 dias", "Caixa completa, não vendo metade"])
def test_meia_de_frete_ou_nome_nao_e_meia_caixa(title):
    assert S.fake_or_partial(title) is None


def test_oferta_ativa_recusada_por_quantidade_aparece_no_log(capsys):
    sku = next(k for k in REGS[False] if k.id == "ssp-booster-box-en")
    item = {"title": "Surging Sparks 2 Booster Box", "price": {"value": "200.00"},
            "itemWebUrl": "https://www.ebay.com/itm/123456789012"}

    class Cliente:
        def search(self, *a, **k):
            return [item, {**item, "title": "Surging Sparks 2 Booster Box PSA"}]

    entries, _ = BE.build_reference([sku], {}, Cliente(), "pokemon")
    out = capsys.readouterr().out
    assert entries[sku.id]["status"] != "ok" and "lotes_a_conferir" not in entries[sku.id]
    assert out.count("conferir:") == 1 and "Surging Sparks 2 Booster Box https://www.ebay.com/itm/123456789012" in out


@pytest.mark.parametrize("set_name", sorted({e["set"] for e in yaml.safe_load(
    (Path(__file__).resolve().parents[1] / "sku_registry.yaml").read_text(encoding="utf-8"))["skus"] if e.get("set")}))
def test_quantidade_que_sobra_vale_para_todo_set(set_name):
    for title in SOBRA:
        real = title.replace("{S}", set_name)
        lido = SI.detect_lot(real)
        assert lido[0] and lido[1] != 1, real


@pytest.mark.parametrize("title", ["Surging Sparks 2 Booster Box", "Surging Sparks Booster Box Qty 2", "Double Surging Sparks Booster Box",
                                   "Surging Sparks Booster Box 50%"])
def test_quantidade_que_sobra_na_compra_vai_para_conferir(title):
    assert S.title_doubt(title, next(k for k in REGS[False] if k.id == "ssp-booster-box-en"))


# Parecer do 3b54947: número de coleção ou de prazo não é quantidade; cada isenção tem o lote parecido ao lado.
ISENTO = [
    "{S} Scarlet & Violet 9 Booster Box", "Scarlet & Violet 9 {S} Booster Box", "Sword & Shield 9 {S} Elite Trainer Box",
    "Sun & Moon 9 {S} Booster Bundle", "Mega Evolution 2 {S} Booster Box", "{S} Booster Box 2 Day Shipping",
    "{S} Booster Box Ships in 1-2 Business Days", "{S} Booster Box Free 3 Day Shipping", "{S} Booster Box within 24 hours",
    "{S} Booster Box Envio em 2 dias", "{S} Booster Box 30 Day Returns", "{S} Booster Box 1-3 Day Delivery",
    "{S} Booster Box 24 Hour Dispatch", "{S} Booster Box Released March 28", "{S} Booster Box Over 500 sold",
    "{S} Booster Box 100% Authentic", "{S} Booster Box 100% Original", "{S} Booster Box 100% positive",
    "{S} Booster Box 079 Promo",
    "Scarlet & Violet 9 Journey Together Booster Box", "{S} Booster Box Mar 28 Release", "{S} Booster Box Release 3/28",
    "{S} Blister Duplo", "Duplo Blister {S}",
]
LOTE_PARECIDO = [
    "Scarlet & Violet 2 Booster Boxes {S}", "Sword & Shield 3 Booster Boxes {S}", "Mega Evolution 2 Booster Boxes {S}",
    "{S} 2 Day Shipping - 3 Booster Boxes", "{S} Booster Box x3 ships within 24 hours", "{S} Booster Box Released March 28 qty 2",
    "{S} Booster Box 500 sold 2 Booster Box", "{S} 100% Authentic 2 Booster Box", "{S} 50% Booster Box", "{S} Booster Box 100%",
    "{S} Booster Box 02 unidades", "{S} 02 caixas Booster Box", "{S} 02 Booster Box", "{S} Booster Box Kit 02",
    "{S} Booster Box dupla", "{S} Booster Box trio", "{S} par de Booster Box",
    "Mega Evolution 2 Booster Box", "Violet 2 Elite Trainer Box {S}", "Shield 3 Booster Box {S}", "{S} Booster Box 2x36 packs",
    "{S} Booster Box 12ct", "{S} Booster Box 2 sold per listing", "{S} 2 Blister Duplo",
    "{S} Booster Box 2 - 3 Day Shipping", "{S} Booster Box 2 sold together", "{S} Booster Box releases May 2 Booster Boxes",
]


@pytest.mark.parametrize("title", ISENTO)
def test_colecao_e_prazo_nao_sao_quantidade(title):
    title = title.replace("{S}", "Surging Sparks")
    assert SI.detect_lot(title) == (False, None)
    assert not SI.leftover_quantity(SI.drop_neutral(title))


@pytest.mark.parametrize("title", LOTE_PARECIDO)
def test_lote_parecido_com_a_isencao_nao_leva_preco_cheio(title):
    lote, unidades = SI.detect_lot(title.replace("{S}", "Surging Sparks"))
    assert lote and unidades != 1
