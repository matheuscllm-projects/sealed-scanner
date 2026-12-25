"""Gate de VENDIDOS do eBay apertado pela auditoria de 2026-11-24 (1.921 vendas lidas
título a título; 270 eram de outro produto/condição). Títulos REAIS copiados da
auditoria; os contraexemplos "bons" são vendas que a auditoria marcou ok/lote_ok e
que precisam continuar casando com o MESMO SKU e a MESMA contagem.

Roda contra o sku_registry.yaml versionado (sem arquivo gitignored)."""
from __future__ import annotations

from pathlib import Path

import pytest

import sealed_arbitrage_scanner as S
from lib import sold_importers as SI

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def skus():
    return S.build_registry(S.load_yaml(ROOT / "sku_registry.yaml", "sku_registry.yaml"))


def _match(title, skus):
    rec = {"title": title}
    SI.match_records_to_skus([rec], skus)
    return rec["sku_id"]


# ── RUINS: deixam de casar com o SKU que casavam ───────────────────────────
RUINS = [
    # condição: pesado na balança / peso em gramas / vazio / avaria / ressalva
    ("dri-bundle-en", "Pokemon Destined Rivals Booster Bundle !!🔥VERY HEAVY🔥!! (161g!) 🔥Fast SHIP1"),
    ("mew-pack-en", "(EXTRA HEAVY)🔥 22.44g Pokémon TCG Scarlet & Violet 151 Booster Pack Sealed"),
    ("mew-pack-en", "21.98g Pokémon TCG Scarlet & Violet 151 Booster Pack Sealed"),
    ("pre-pack-en", "Pokemon Prismatic Evolutions Booster Pack Sealed 22.03g 3.75mm"),
    ("blk-booster-bundle", "!!🔥VERY HEAVY🔥!! 161.24gGrams! Black Bolt Booster Bundle Pokemon TCG"),
    ("collector-chest-2025", "Pokemon TCG 2025 Fall Collector Chest Tin Lunchbox Lucario Gardevoir EMPTY"),
    ("par-sleeved-booster", "EMPTY Pokemon Booster Pack Wrapper - Paradox Rift Set Of 4"),
    ("collector-chest-2025", "Pokemon TCG - Fall 2025 Collector Chest [Sealed]! Tin Damage"),
    ("pb-bundle-en", "Sealed & Dinged Pitch Black Booster Bundle ME05 Pokemon -Kid Icarus-"),
    ("ah-etb-en", "Pokemon Mega Evolution Ascended Heroes ETB - Sealed & New (Small Tear)"),
    ("cynthia-garchomp-premium", "New Pokemon TCG Cynthia’s Garchomp ex Premium Collection Box Fair Condition Box"),
    ("obf-sleeved-booster", "Pokemon S&V Obsidian flames booster pack registration error misprint"),
    ("meg-blister-3pack-golduck", "Pokemon Mega Evolution 3 Pack Blister Golduck Factory Error"),
    ("pb-etb-en", "Pokemon TCG Mega Evolution Pitch Black Elite Trainer Box ACCESSORIES ONLY"),
    ("cr-etb-en", "Pokemon TCG Mega Evolution Chaos Rising ETB Factory Sealed READ DESCRIPTION"),
    ("pokemon-day-2026-box", "Pokemon Day 2026 Collection Box Lot of 2 Pikachu Promo 6 Packs Sealed BOX WEAR"),
    # carta avulsa / acessório solto
    ("moonlit-tin-gengar", "Pokémon TCG Mega Gengar EX 073 Black Star Promo Mega Moonlit Tin"),
    ("moonlit-tin-gengar", "2026 Pokemon Mega Gengar EX Mega Moonlit Tin Promo 073 NM (B)"),
    ("wht-tech-sticker", "GOTHITELLE 211 HOLO WHITE FLARE TECH STICKER COLLECTION POKEMON TAG 10"),
    ("pre-tech-sticker", "Eevee Leafeon Umbreon Tech Sticker Sheet - Prismatic Evolutions Pokemon 2025"),
    ("cynthia-garchomp-premium", "Pokemon Cynthia's Garchomp ex Premium Collection STICKER"),
    ("lumiose-mini-tin-meganium", "Pokemon Lumiose City Mini Tin Art Card and Sticker Set #0678 Meganium & Meowstic"),
    ("po-etb-en", "Pokemon Perfect Order ETB New with Mega Starmie ex #21 #102 #118 & Poké Pad #113"),
    # combo: outro item no mesmo preço
    ("dri-bundle-en", "POKEMON DESTINED RIVALS BOOSTER BUNDLE + 2 BOOSTER PACKS"),
    ("ah-etb-en", "Pokemon TCG Sam’s Club Ascended Heroes ETB Elite Trainer Box w/Pokeball NEW!!"),
    ("ah-etb-en", "Ascended Heroes Pokemon Elite Trainer Box plus Ultra Ball"),
    ("ah-etb-en", "Ascended Heroes Elite Trainer Box: Pokemon - ETB - New & Sealed free eeve promo"),
    ("blk-booster-bundle", "Pokemon Black Bolt Booster Bundle and Black Bolt Blister 3 Pack x 2"),
    ("meg-blister-3pack-psyduck", "Pokemon Mega Evolution ME01 Mega Lucario ETB + Psyduck 3-Pack Blister Sealed"),
    ("po-bundle-en", "Pokemon TCG: BOOSTER BUNDLE & Build & Battle Box Perfect Order Factory Sealed -"),
    ("po-bundle-en", "Build and Battle Box Perfect Order ME03 Pokemon TCG plus Booster Bundle"),
    ("pre-booster-bundle-en", "Pokemon TCG Prismatic Evolutions Surprise Box and Booster Bundle"),
    ("jtg-bundle-en", "SEALED Pokemon Journey Together Booster Bundle (Bonus) Sleeved Booster Included!"),
    ("obf-sleeved-booster", "(7) Pokemon Sleeved Booster Pack Lot Obsidian Flames, Destined Rivals and others"),
    ("slashing-legends-tin-koraidon", "Pokémon TCG Slashing Legends Tin Koraidon ex + 2 Slowpoke Promo Blisters Sealed"),
    ("asc-mini-tin-clefairy", "Pokemon TCG Mega Evolutions Ascended Heroes Mini Tin Clefairy and Chikorita"),
    ("cynthia-garchomp-premium", "Pokemon Venusaur ex & Blastoise ex Cynthia’s Garchomp ex Premium Collection NEW"),
    ("mega-charizard-tin-y", "Pokemon TCG Mega Gengar EX Mega Charizard Y EX Tin Lot of 2 Sealed"),
    ("pb-bundle-en", "Pokemon 30th Poster Collection, 3 booster packs & pitch black booster bundle"),
    # produto diferente com nome parecido
    ("dri-blister-1pack", "Pokemon TCG : Destined Rivals Checklane Blister Booster pack w/ Zarude promo"),
    ("phf-blister-1pack", "(3) POKEMON TCG PHANTASMAL FLAMES SINGLE PACK BLISTER LOT BRAND NEW SEALED"),
    ("ah-bundle-en", "Pokemon TCG Ascended Heroes 5 Mini Tin Bundle Costco Exclusive Factory Sealed"),
    ("ah-bundle-en", "3 Pokemon TCG Ascended Heroes Mega ex Box Bundle Feraligatr Emboar Meganium New"),
    ("ah-bundle-en", "Pokemon ME2.5 Ascended Heroes Booster Bundle Case 25x - Factory Sealed"),
    ("blk-booster-bundle", "Pokemon Scarlet & Violet Black Bolt Booster Bundle Display Sealed"),
    ("dri-bundle-en", "Pokemon Destined Rivals Booster Pack Art Bundle [Set of 4] - SV10: Destined Riva"),
    ("pre-booster-bundle-en", "Pokemon Prismatic Evolutions Eevee Eeveelutions Coins TCG Mini Tin Promo Bundle"),
    ("meg-booster-bundle", "Pokémon TCG Mega Evolution Delta Reign Booster Bundle 6 Packs English Sealed"),
    ("meg-booster-bundle", "Pokemon TCG Mega Evolution Perfect Order ETB+Booster Bundle Costco - LOT OF 2"),
    ("meg-mini-tin", "Pokemon TCG Mega Evolution Lumiose City Mini Tin 2 Booster Packs Sealed New Tin"),
    ("po-etb-en", "Pokémon TCG ME03 Perfect Order Pokemon Order PC ETB Elite Trainer Box Brand New"),
    ("pb-etb-en", "Pokemon TCG Elite Trainer Box ETB Player's Guide Manuals Book ** PITCH BLACK **"),
    ("obf-sleeved-booster", "Pokemon TCG Scarlet & Violet Obsidian Flames 10-Card Booster Pack Mini Portfolio"),
    ("par-sleeved-booster", "Pokemon TCG: Scarlet and Violet Paradox Rift 3 Booster Pack Blister - Cetitan"),
    ("wht-tech-sticker", "Pokemon TCG White Flare Tech Sticker Collection Display Box 12x Gothitell"),
]


@pytest.mark.parametrize("sku_id,title", RUINS)
def test_venda_ruim_deixa_de_casar_com_o_sku(sku_id, title, skus):
    assert _match(title, skus) is None, title


# Delta Reign (ME06) = outro set da era Mega, sem SKU: nenhum SKU do registry pode casar.
DELTA_REIGN_TIPOS = ["Booster Box", "Booster Bundle", "Elite Trainer Box", "Booster Pack",
                     "Mini Tin", "Mini Tin Display", "3 Pack Blister"]


@pytest.mark.parametrize("tipo", DELTA_REIGN_TIPOS)
def test_delta_reign_nao_casa_nenhum_sku(tipo, skus):
    assert _match(f"Pokemon TCG Mega Evolution Delta Reign {tipo}", skus) is None


@pytest.mark.parametrize("title", [
    "Pokemon Destined Rivals Booster Bundle Free P&P",
    "Pokemon Destined Rivals Booster Bundle FREE CA Ship",
    "Pokemon Destined Rivals Booster Bundle FREE CANADIAN SHIPPING",
    "Pokemon Destined Rivals Booster Bundle Sealed - Smoke Free Home",
    "Pokemon Destined Rivals Booster Bundle Sealed - Smoke-free home",
    "Pokemon Destined Rivals Booster Bundle Sealed Smoke & Pet Free Home",
    "Pokemon Destined Rivals Booster Bundle Sealed smoke free pack",
])
def test_frete_gratis_nao_e_brinde(title):
    assert not SI._FREE_ITEM_RE.search(title.lower())


@pytest.mark.parametrize("title", ["Booster Bundle free promo", "Booster Bundle free pack inside",
                                   "Booster Bundle smoke free home free promo"])
def test_brinde_continua_vetado(title):
    assert SI._FREE_ITEM_RE.search(title.lower())


# ── BONS parecidos: continuam casando com o MESMO SKU ──────────────────────
BONS = [
    ("meg-blister-3pack-golduck", "Pokemon TCG Mega Evolution 3 Pack Blister w/ Golduck Promo NEW"),
    ("pb-blister-3pack-binacle", "Pokemon TCG Mega Evolution Pitch Black 3-Pack Blister Binacle Promo #087 Factory"),
    ("cr-blister-3pack-charmeleon", "Pokemon TCG Chaos Rising 3 Pack Blister Charmeleon 079 Promo Foil Sealed"),
    ("dri-bundle-en", "Pokemon Destined Rivals Scarlet & Violet Booster Bundle New & Sealed (6 Packs)"),
    ("dri-bundle-en", "Pokemon Destined Rivals Scarlet & Violet Booster Bundle Sealed (FREE SHIPPING)"),
    ("jtg-blister-3pack-yanmega", "Pokemon * Journey Together * SV09 Blister Booster 3 Packs + Yanmega Promo Foil!"),
    ("paf-tech-sticker-maschiff", "PROMO + Pokémon TCG Paldean Fates Tech Sticker Collection. 3 packs Maschiff"),
    ("paf-tech-sticker-maschiff", "Pokémon TCG Paldean Fates 3-Pack Tech Sticker + Maschiff Promo EN"),
    ("moonlit-tin-gengar", "Pokemon 2026 Collectors Mega Moonlit Tin - MEGA GENGAR EX [4 Packs & 1 Promo+]"),
    ("lumiose-mini-tin-feraligatr", "Pokemon TCG Lumiose City Mini Tin Feraligatr & Budew Sealed 2 Booster Packs"),
    ("lumiose-mini-tin-salamence", "Lumiose City Mini Tin [Salamence & Litleo] Pokemon Sealed Free Shipping!"),
    ("hydreigon-dragapult-premium", "1 Box Pokémon TCG Hydreigon ex & Dragapult ex Premium Collection New [10 pks]"),
    ("mega-venusaur-premium", "Pokémon TCG Mega Venusaur EX Premium Collection Box Promo Oversize Sticker"),
    ("mega-zygarde-premium", "Pokemon Mega Zygarde ex Premium Collection Box New Sealed Perfect Order 🔥"),
    ("iono-bellibolt-premium", "Iono's Bellibolt ex Premium Collection Box Journey Together Pokemon TCG Sealed"),
    ("mega-charizard-tin-x", "Pokemon TCG Phantasmal Flames Mega Charizard X Ex Promo Tin Factory Sealed"),
    ("mega-charizard-tin-x", "Pokemon TCG Mega Charizard EX Tin X (BRAND NEW, FAST SHIPING!)"),
    ("vileplume-2pack-blister", "Pokemon Mega Evolution & Phantasmal Flames 2-Pack Blister Oddish Vileplume Gloom"),
    ("ah-etb-en", "Pokemon TCG Mega Evolution Ascended Heroes Elite Trainer Box ETB Factory Sealed"),
    ("cr-blister-3pack-charmeleon", "Pokemon TCG ME04 Chaos Rising 3 Pack Blister Charmeleon Sealed New FREE SHIP"),
    ("meg-mini-tin", "Pokémon TCG - Mega Evolution ex Mini Tin Lot (2) - Gengar + Clefable Sealed"),
    ("obf-sleeved-booster", "Pokemon SV03: Obsidian Flames Sleeved Booster Pack Art Bundle [Set of 4 Packs]"),
    ("mew-pack-en", "Pokemon TCG 151 Booster Pack Factory Sealed Scarlet And Violet English MINT"),
    # do store inteiro (critério 5): nome de produto/multi-set que as regras não podem vetar
    ("blk-premium-collection", "Unova Heavy Hitters Premium Collection Box Sealed Pokemon Black Bolt White Flare"),
    ("blk-mini-tin", "Pokémon Black Bolt & White Flare Unova Mini Tin x4 | Brand New, Sealed ✅️"),
    ("asc-mini-tin-display", "Pokemon TCG Ascended Heroes Mini Tin Sealed Display *FREE TRACKED SHIPPING *"),
    ("pre-etb-pc-en", "Prismatic Evolutions Pokemon Center Elite Trainer Box PC ETB SEALED W/ Case"),
]

# combo de dois irmãos do mesmo set: antes era "ambiguous"; não pode virar match de um só
COMBO_IRMAOS = [
    "2x Pokemon TCG Destined Rivals 3-Pack Blister Sealed Zebstrika & Kangaskhan",
    "Pokémon TCG Slashing Legends Tin Lot Koraidon ex & Zacian ex Sealed (4Tins)",
    "8x Paldean Fates Tech Sticker Collection Sealed (Maschiff, Fidough & Greavard)",
]


def test_guarda_chuva_de_era_perde_para_sub_set(skus):
    # antes "ambiguous" (meg-booster-bundle + ah-bundle-en); a Liga já resolvia assim
    assert _match("Pokemon TCG Mega Evolution Ascended Heroes Booster Bundle - Sealed Box",
                  skus) == "ah-bundle-en"
    assert _match("Pokemon TCG - Mega Evolution Ascended Heroes Mini Tin Clefairy and Chikorita",
                  skus) is None


@pytest.mark.parametrize("title", COMBO_IRMAOS)
def test_combo_de_irmaos_nao_casa(title, skus):
    assert _match(title, skus) is None, title


# r9 (24/12/2026): destas, as que têm palavra que o produto não diz saem da mediana (na dúvida, fora).
SOBRA = ("Golduck Promo", "Binacle Promo", "Charmeleon 079", "(6 Packs)", "Yanmega Promo", "Maschiff", "Collectors",
         "Budew", "Litleo", "[10 pks]", "Venusaur", "Perfect Order", "Journey Together Pokemon", "Charizard", "Vileplume",
         "Lot (2)", "Set of 4", "Heavy Hitters", "Mini Tin x4", "W/ Case")


@pytest.mark.parametrize("sku_id,title", BONS)
def test_venda_boa_parecida_continua_casando(sku_id, title, skus):
    assert _match(title, skus) == (None if any(t in title for t in SOBRA) else sku_id), title


def test_unweighed_nao_e_peso():
    """"Unweighed" não é veto de peso; desde o r9 sai da mediana como palavra que o produto não diz."""
    sku = S.Sku(id="x", name="Surging Sparks Booster Pack (English)", product_type="Booster Pack",
                set_name="Surging Sparks", language="EN", set_terms=["surging sparks"],
                type_terms=["booster pack"], exclude_terms=[])
    assert S.extra_words("Pokemon Surging Sparks Booster Pack Unweighed Sealed", sku.id, sku.name, sku.set_terms) == ["unweighed"]
    assert not SI.sold_title_passes_gate("Pokemon Surging Sparks Booster Pack 22.3g Sealed", sku)


def test_veto_cede_ao_nome_do_proprio_sku(skus):
    # "checklane" veta o Sleeved Booster Pack, mas não o SKU que É Premium Checklane Blister
    # (título sintético: só o nome do produto, no formato do eBay).
    assert _match("Pokemon TCG Pitch Black Premium Checklane Blister Luxray Sealed", skus) \
        == "pb-checklane-premium-luxray"


# ── lote ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("title,esperado", [
    # lote_mal_lido da auditoria: contagem certa ou fora da mediana (units None)
    ("Pokemon * Destined Rivals * SV10 Booster Bundle (x6) Packs - New Sealed!", (False, None)),
    ("Pokemon TCG Prismatic Evolutions Booster Bundle - Factory Sealed/New (x6 Packs)", (False, None)),
    ("Pokemon TCG Destined Rivals 4 Booster Pack Art Set NEW & SEALED", (True, 4)),
    ("Pokemon Scarlet and Violet Paradox Rift Sleeved Booster Pack Art Set ( 4 packs)", (True, 4)),
    ("Pokemon Scarlet & Violet Obsidian Flames Booster Pack Set 3 Packs New Sealed", (True, None)),   # número solto: conferir
    ("Pokemon TCG: Scarlet and Violet Obsidian Flames Booster Pack Two Packs", (True, None)),
    ("Salamence ex & Reshiram ex Premium Collection ***5 boxes***", (True, None)),
    ("2-Pokemon Ascended Heroes ETB Elite Trainer Boxes READ", (True, 2)),
    ("Pokemon 151 Mini Tin Display 10 Tins Included Sealed", (True, None)),
    ("Pokemon Surging Sparks Booster Box - 2 Boxes Included", (True, None)),
    ("Pokemon Booster Bundle 6 Packs Included Sealed", (False, None)),
    ("Pokemon Ascended Heroes Mini Tin Clefairy 2 Tins Included Sealed", (True, None)),
    # bons que não podem mudar
    ("Pokemon TCG Prismatic Evolutions Booster Bundle 6 Packs", (False, None)),
    ("Pokemon TCG: Scarlet and Violet Paradox Rift x4 Booster Pack Sealed", (True, 4)),
    ("Pokemon * Twilight Masquerade * SV06 Booster Pack (x4) Art Set New Sealed", (True, 4)),
    ("Pokemon TCG: Ascended Heroes Factory Sealed Booster Bundle Box (X3)", (True, 3)),
    ("Pokemon Booster Pack (x6 Packs) Surging Sparks", (True, 6)),   # sem recipiente: "x6" é lote
])
def test_detect_lot_auditoria(title, esperado):
    assert SI.detect_lot(title) == esperado


# ── store antigo: o build reaplica o gate atual (review Codex 2026-12-11) ───
def test_build_revalida_venda_gravada_antes_do_gate(tmp_path, skus):
    import json
    from datetime import date

    import build_sold_reference as BS

    now = date(2026, 11, 16)
    store = tmp_path / "data" / "history" / "ebay_sold.jsonl"
    store.parent.mkdir(parents=True)

    def rec(item_id, title, usd):
        return {"item_id": item_id, "title": title, "sku_id": "dri-bundle-en", "match_status": "ok",
                "is_lot": False, "units_in_lot": None, "price_usd": usd, "sold_date": "2026-11-10",
                "location": "US", "link": f"https://www.ebay.com/itm/{item_id}"}

    # gravadas pelo gate antigo como "ok": a 2ª é combo (+ 2 packs) que o gate atual veta
    store.write_text("\n".join(json.dumps(r) for r in [
        rec("100000001", "Pokemon Destined Rivals Booster Bundle Sealed", 50),
        rec("100000002", "POKEMON DESTINED RIVALS BOOSTER BUNDLE + 2 BOOSTER PACKS", 90),
    ]) + "\n", encoding="utf-8")
    cfg = {"sold_reference": {}}
    antigo = BS.build(cfg, root=tmp_path, now=now, log=lambda *_: None)
    assert antigo["entries"]["dri-bundle-en"]["n"] == 2          # sem registry: comportamento antigo
    novo = BS.build(cfg, root=tmp_path, now=now, log=lambda *_: None, skus=skus)
    assert novo["entries"]["dri-bundle-en"]["n"] == 1
    assert novo["entries"]["dri-bundle-en"]["usd"] == 50.0
    assert novo["store_records"] == 2                              # o store em disco não muda


def test_build_reconta_lote_gravado_antes(tmp_path, skus):
    import json
    from datetime import date

    import build_sold_reference as BS

    store = tmp_path / "data" / "history" / "ebay_sold.jsonl"
    store.parent.mkdir(parents=True)
    r = {"item_id": "100000003", "title": "Pokemon Destined Rivals Booster Bundle Lot of 2 Sealed",
         "sku_id": "dri-bundle-en", "match_status": "ok", "is_lot": False, "units_in_lot": None,
         "price_usd": 100, "sold_date": "2026-11-10", "location": "US",
         "link": "https://www.ebay.com/itm/100000003"}
    store.write_text(json.dumps(r) + "\n", encoding="utf-8")
    ref = BS.build({"sold_reference": {}}, root=tmp_path, now=date(2026, 11, 16),
                   log=lambda *_: None, skus=skus)
    assert "dri-bundle-en" not in ref["entries"]                    # r9: quantidade no título sai da mediana


def test_smoke_free_sai_da_mediana(skus):
    assert _match("Pokemon Destined Rivals Booster Bundle Sealed - Smoke Free Home", skus) is None   # r9
