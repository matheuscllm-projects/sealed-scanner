"""Quantidade no título (24/12/2026): só uma forma de lote divide o preço. Títulos dos dois pareceres do ptbr
(pergunta 5 e os que davam errado aqui), nos três caminhos: anúncio ativo, venda nova e venda já guardada."""
import sys
from pathlib import Path

import pytest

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


@pytest.mark.parametrize("title,ativo,venda", TITULOS)
def test_quantidade_nos_tres_caminhos(title, ativo, venda):
    op, title = title.startswith("OP|"), title.removeprefix("OP|")
    reg, foreign = REGS[op], FOREIGN[op]
    casam = [k.id for k in reg if BE.title_passes_gate(title, k, foreign[k.id]["terms"])]
    assert (casam[0] if len(casam) == 1 else None) == ativo
    lote, unidades = SI.detect_lot(title)
    nova = SI.match_records_to_skus([{"title": title, "is_lot": lote, "units_in_lot": unidades}], reg)[0]
    assert _lido(nova) == venda
    guardada, _ = SI.revalidate_stored_records([{"title": title, "is_lot": False, "units_in_lot": None}], reg)
    assert (_lido(guardada[0]) if guardada else None) == venda
