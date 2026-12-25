"""Erros de preço confirmados em 2026-12-23: contagem de "24 Sleeved Boosters", carta jumbo
avulsa na compra, referência descolada em linha YELLOW e lote contado em arquivo antigo."""
import csv
import sys
from pathlib import Path

import openpyxl
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "scripts")]
import build_delivery_xlsx  # noqa: E402
import build_ebay_reference as BE  # noqa: E402
import sealed_arbitrage_scanner as S  # noqa: E402
from lib import sold_importers as SI  # noqa: E402
from test_minimo_5_vendas import _cor  # noqa: E402
from test_sell_ref_plausibility import SKU_ID, _config_ebay, _green_row  # noqa: E402
from scripts import snapshot  # noqa: E402
from test_sold_classification import SKU, TITLE, _bin, _config, _now_iso, _registry, _sold, _write  # noqa: E402

RAW = yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8"))


# ── 1. "24 Sleeved Boosters" é caixa de pacotes, como "24 Sleeved Booster Packs" ─────
@pytest.mark.parametrize("title", [
    "Pokemon Surging Sparks 24 Sleeved Boosters",
    "Pokemon Surging Sparks Sleeved Booster Pack - 24 Sleeved Boosters",
    "Pokemon Surging Sparks Sleeved Boosters 24ct",
    "Journey Together 24 Sleeved Boosters Blister",
    "Journey Together Sleeved Booster Blister 24ct",
    "Surging Sparks Booster Pack 24 Boosters",
    "Surging Sparks Booster Pack - 24 Pack",
    "Surging Sparks Sleeved Booster 24 Packs",
])
def test_sleeved_boosters_contados_sao_lote_sem_preco_unitario(title):
    assert SI.detect_lot(title) == (True, None)


@pytest.mark.parametrize("title", [
    "Pokemon Surging Sparks Sleeved Booster Pack",
    "Pokemon Surging Sparks Sleeved Boosters",
    "Pokemon Surging Sparks Booster Box 36 Boosters",
    "Pokemon Surging Sparks Booster Display 36 Boosters",
    "Pokemon Surging Sparks Elite Trainer Box 9 Sleeved Boosters",
    "Pokemon 151 Sleeved Boosters",
    "Journey Together 3 Pack Blister",
    "Journey Together 3 Booster Packs Blister",
    "Journey Together Sleeved Booster Pack Blister",
    "Surging Sparks Booster Bundle 6 Booster Packs",
    "One Piece OP-10 Booster Packs",
    "Pokemon Base Set 2 Booster Pack",
])
def test_pacote_unico_e_conteudo_de_caixa_nao_sao_lote(title):
    assert SI.detect_lot(title) == (False, None)


def test_venda_de_24_no_sku_real_do_blister_fica_fora_do_preco_unitario():
    rec = {"title": "Journey Together 24 Sleeved Boosters Blister", "is_lot": False, "units_in_lot": None}
    novos, _ = SI.revalidate_stored_records([rec], S.build_registry(RAW))
    assert not novos or not novos[0]["sku_id"]          # r9: "24" no título sai da mediana


# ── 1b. Na COMPRA, 24 pacotes também não valem um ────────────────────────────────────
@pytest.mark.parametrize("title", [
    "Journey Together 24 Sleeved Boosters Blister",
    "Journey Together Sleeved Booster Pack 24 Boosters",
    "Journey Together Sleeved Booster - 24 pacotes",
    "Journey Together Sleeved Booster Pack 4x",
])
@pytest.mark.parametrize("price", [20.0, 900.0])
def test_compra_de_varios_pacotes_vai_para_conferir_sem_preco(title, price):
    row = _classifica(title, price, {"jtg-blister-1pack": 8.0})
    assert row.match_candidates == ["jtg-blister-1pack"]
    assert (row.deal_confidence, row.bucket, row.match_confidence) == ("YELLOW", "review_required", "REVIEW")
    assert not row.sku_id and row.us_price_usd is None and row.total_margin_pct is None
    assert "pacotes" in row.main_risk and row.sku_name


@pytest.mark.parametrize("title", [
    "Journey Together Sleeved Booster Pack",
    "Journey Together Sleeved Booster Pack 10x sem juros",
    "Journey Together Sleeved Booster Pack 12x de 5,00",
    "Journey Together Sleeved Booster - 24 pacotes disponíveis",
])
def test_compra_de_um_pacote_continua_verde(title):
    row = _classifica(title, 20.0, {"jtg-blister-1pack": 8.0})
    assert (row.deal_confidence, row.sku_id, row.us_price_usd) == ("GREEN", "jtg-blister-1pack", 8.0)


# ── 2. Só a carta não casa com a caixa lacrada ───────────────────────────────────────
def _classifica(title, price=100.0, ref=None):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["currency"]["usd_brl"] = 5.0
    row = S.ScanRow(listing_id="L1", title_br=title, source="liga", seller="x",
                    url="https://liga/x", price_brl=price)
    S.classify(row, S.build_registry(RAW), ref or {"mega-latias-box": 40.0}, cfg)
    return row


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Jumbo Card Only",
    "Mega Latias ex Box (Jumbo Only)",
    "Mega Latias ex Box - Promo Cards Only",
    "Only the Jumbo Card from Mega Latias ex Box",
    "Only the Promo Card - Mega Latias ex Box",
    "Only Jumbo Card from Mega Latias ex Box",
    "Mega Latias ex Box Jumbo Card Only - 1 Left",
    "Mega Latias ex Box Jumbo Card Only 1 Left",
])
def test_so_a_carta_sai_red_auditavel_sem_preco_da_caixa(title):
    row = _classifica(title)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "nao_e_selado")
    assert not row.sku_id and not row.us_price_usd


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box",
    "Mega Latias ex Box with Jumbo Card",
    "Mega Latias ex Box Promo Card + Jumbo Card (English Only)",
    "Mega Latias ex Box (English Only) Promo Card",
    "Mega Latias ex Box Factory Sealed with Jumbo Card - Only 1 Left",
    "Mega Latias ex Box with Promo Card, only a few left",
    "Mega Latias ex Box with Jumbo Card Only 2 Available",
])
def test_caixa_que_traz_a_carta_jumbo_continua_casando(title):
    row = _classifica(title)
    assert row.sku_id == "mega-latias-box" and row.us_price_usd == 40.0


# ── 3. Referência descolada também avisa na linha YELLOW ─────────────────────────────
def _yellow(**kw):
    row = _green_row(**kw)
    row.deal_confidence, row.bucket = "YELLOW", "review_required"
    return row


def test_yellow_com_referencia_descolada_ganha_o_aviso():
    row = _yellow(price_brl=208.0, ebay_usd=78.5)
    stats = S.apply_sell_ref_plausibility_guard([row], {SKU_ID: 38.01}, _config_ebay())
    assert (row.deal_confidence, row.bucket, row.reject_reason) == ("YELLOW", "review_required", "")
    assert row.main_risk.startswith("risco X | ")            # a dúvida original fica
    assert "descolada" in row.main_risk and "não atinge o mínimo" in row.main_risk
    assert "TCGplayer" in row.recommended_action and "ação Y" in row.recommended_action
    assert stats["yellow_avisados"] == 1 and stats["downgraded"] == 0


def _todas_as_guardas(tmp_path, *, sold=None, ebay=None, title=TITLE, max_age=1, source="ebay_sold", tcg=100.0):
    """classify + guardas na ordem de run(): venda US$ 160, TCG US$ 100, compra R$ 300 (62,5%)."""
    cfg = _config(classification_source=source)
    cfg["deal_criteria"].update(max_sell_ref_vs_tcg_ratio=1.5, max_reference_age_days=max_age)
    cfg["sold_reference"]["min_sales_for_green"] = 5
    _write(tmp_path, sold=sold, ebay=ebay, us={"captured_at": _now_iso(), "prices": {SKU: tcg}})
    ref, prices = S.load_classification_reference(cfg, tmp_path)
    row = S.ScanRow(listing_id="L1", title_br=title, source="liga", seller="x",
                    url="https://liga/x", price_brl=300.0)
    S.classify(row, _registry(), prices, cfg)
    antes = row.deal_confidence
    S.load_and_apply_sell_ref_guard([row], cfg, tmp_path, ref)
    S.load_and_apply_sold([row], ref, cfg, tmp_path)
    S.apply_freshness_downgrade([row], ref, cfg)
    return row, antes


def _venda(n, captured=None):
    sold = _sold(160.0, n, captured, n_unit=n, thin=n < 5)
    sold["min_sales_for_green"] = 5
    return sold


SEM_VENDA = {"captured_at": _now_iso(), "min_sales_for_green": 5, "entries": {}}


def test_yellow_descolada_que_passa_pelo_tcg_ganha_so_a_nota(tmp_path):
    row, antes = _todas_as_guardas(tmp_path, sold=_venda(6), title=TITLE + " - caixa amassada")
    assert (antes, row.deal_confidence, row.total_margin_pct) == ("YELLOW", "YELLOW", 0.625)
    assert "amassada" in row.main_risk and "ainda passa o mínimo" in row.main_risk


def test_verde_descolado_com_5_vendas_vai_a_conferir(tmp_path):
    row, antes = _todas_as_guardas(tmp_path, sold=_venda(5))
    assert (antes, row.deal_confidence, row.doubt_kind) == ("GREEN", "RED", "referência divergente do TCGplayer")
    assert "ainda passa o mínimo" in row.main_risk


@pytest.mark.parametrize("refs", [{"sold": _venda(4)}, {"sold": SEM_VENDA, "ebay": _bin(160.0)},
                                  {"sold": _venda(6, _now_iso(5))}], ids=["amostra_fina", "anuncio_ativo", "referencia_velha"])
def test_divergente_continua_a_conferir_depois_das_outras_guardas(tmp_path, refs):
    row, antes = _todas_as_guardas(tmp_path, **refs)
    assert (antes, row.doubt_kind) == ("GREEN", "referência divergente do TCGplayer")
    assert "descolada" in row.main_risk and "ainda passa o mínimo" in row.main_risk


@pytest.mark.parametrize("refs,rotulo", [
    ({"sold": _venda(6)}, "Venda realizada US$ 160.00"),
    ({"sold": SEM_VENDA, "ebay": _bin(160.0)}, "Anúncio ativo no eBay (pedida) US$ 160.00"),
    ({"ebay": _bin(160.0), "source": "ebay"}, "Pedida eBay US$ 160.00"),
], ids=["venda", "fallback", "modo_ebay"])
def test_aviso_diz_se_a_referencia_e_venda_ou_anuncio(tmp_path, refs, rotulo):
    row, _ = _todas_as_guardas(tmp_path, **refs)
    assert rotulo in row.main_risk
    assert ("Venda realizada" in row.main_risk) == rotulo.startswith("Venda")


# ── 3b. A entrega não esconde o aviso atrás do risco de outra oferta ─────────────────
def _oferta(preco, bucket, risco, **kw):
    return {"ID Anúncio": f"L{preco}", "SKU": SKU, "Produto (canônico)": "Surging Sparks Booster Box (English)",
            "Preço BR (R$)": str(preco), "Preço US (R$)": "800.00", "Preço US (US$)": "160.0",
            "Risco principal": risco, "_bucket": bucket, "_total": 50.0, **kw}


def _risco(*ofertas):
    # o grupo é montado aqui: oferta a conferir não entra mais em `group_products` (24/12)
    ladder = sorted(ofertas, key=lambda x: float(x["Preço BR (R$)"]))
    ref = min(ladder, key=lambda x: snapshot._BUCKET_RANK[x["_bucket"]])
    return snapshot.group_risco({"ref": ref, "ladder": ladder})


def test_risco_do_grupo_mostra_a_oferta_de_referencia_primeiro():
    r = _risco(_oferta(100, "rejected", "Margem anômala: produto trocado"),
               _oferta(300, "review_required", "Venda realizada descolada"))
    assert r.startswith("Venda realizada descolada") and "anômala" not in r


def test_risco_do_grupo_mantem_avisos_distintos_sem_repetir():
    r = _risco(_oferta(300, "review_required", "aviso A"), _oferta(310, "review_required", "aviso B"),
               _oferta(320, "review_required", "aviso A"))
    assert r == "aviso A · aviso B"


def test_risco_do_grupo_com_verde_de_referencia_mostra_a_nota_dela():
    r = _risco(_oferta(250, "review_required", "Título fala em caixa amassada"),
               _oferta(300, "real_opportunities", "Margem bruta — custo a cotar | Venda realizada descolada"))
    assert r == "Venda realizada descolada · Título fala em caixa amassada"


def test_yellow_com_referencia_coerente_fica_igual(tmp_path):
    """YELLOW de verdade (dúvida do título, 62,5% de margem) e venda a 1,33x o TCG: sem aviso."""
    row, antes = _todas_as_guardas(tmp_path, sold=_venda(6), title=TITLE + " caixa amassada", tcg=120.0)
    assert (antes, row.deal_confidence, row.bucket) == ("YELLOW", "YELLOW", "review_required")
    assert row.total_margin_pct == pytest.approx(0.625)
    assert "amassada" in row.main_risk and "descolada" not in row.main_risk


# ── 4. Arquivo de referência antigo (sem n_unit): lote não conta como venda avulsa ───
def test_arquivo_antigo_desconta_os_lotes(tmp_path):
    row = _cor(tmp_path, _sold(200.0, 6, from_lot_n=2))
    assert (row.deal_confidence, row.bucket) == ("RED", "rejected")
    assert "4 venda(s) avulsa(s) < 5" in row.main_risk


@pytest.mark.parametrize("extra", [
    {"from_lot_n": 0},
    {"from_lot_n": 1},                  # sobram 5 avulsas
    {"from_lot_n": 3, "n_unit": 5},     # arquivo novo: vale o n_unit gravado
])
def test_cinco_avulsas_seguem_verdes(tmp_path, extra):
    assert _cor(tmp_path, _sold(200.0, 6, **extra)).deal_confidence == "GREEN"


# ── 5. Uma regra só para LOTE, na venda e na compra ──────────────────────────────────
VARIOS_PACOTES = [
    "Journey Together-24 Sleeved Booster Packs",
    "Journey Together -24 Sleeved Boosters",
    "Journey Together 24-Sleeved Booster Packs",
    "24-Sleeved Booster Packs Journey Together",
    "Journey Together Sleeved Booster 24-Packs",
    "Journey Together Sleeved Boosters 24",
    "Journey Together Sleeved Boosters - 24",
    "Journey Together Sleeved Booster Packs (24)",
    "(24) Journey Together Sleeved Booster Packs",
    "Journey Together Sleeved Boosters - 24 Pack Blister",
    "Journey Together Sleeved Boosters - 24 Pack Set",
    "Journey Together 24 Factory Sealed Sleeved Booster Packs",
    "Journey Together SV9 24 Sleeved Booster Packs",
    "SV 24 Sleeved Boosters Journey Together",
    "2x Journey Together 24 Sleeved Boosters",
    "Journey Together 24 Sleeved Boosters x2",
    "Lot of 2 Journey Together 24 Sleeved Booster Packs",
    "Pair of Journey Together 24 Sleeved Boosters",
    "2x Journey Together Sleeved Boosters 24ct",
    "Journey Together Sleeved Boosters qty 24",
    "2x 24 Journey Together Sleeved Booster Packs",
    "Journey Together Sleeved Booster Pack - 24 (x2)",
    "Journey Together Sleeved Boosters (two)",
]


@pytest.mark.parametrize("title", VARIOS_PACOTES)
def test_venda_com_varios_pacotes_e_lote_sem_unidade(title):
    # número no começo do título junto dos pacotes é forma de lote: 24 unidades
    no_comeco = title in ("24-Sleeved Booster Packs Journey Together", "(24) Journey Together Sleeved Booster Packs")
    assert SI.detect_lot(title) == (True, 24 if no_comeco else None)


@pytest.mark.parametrize("title", VARIOS_PACOTES + [
    "Journey Together Sleeved Booster Pack 6x",
    "2x Journey Together Sleeved Booster Pack",
])
def test_compra_com_varios_pacotes_vai_para_conferir(title):
    row = _classifica(title, 20.0, {"jtg-blister-1pack": 8.0})
    assert (row.deal_confidence, row.bucket) == ("YELLOW", "review_required")
    assert not row.sku_id and row.us_price_usd is None


@pytest.mark.parametrize("title,lote", [
    ("2x Journey Together Sleeved Booster Pack", (True, 2)),
    ("Lot of 24 Journey Together Sleeved Booster Packs", (True, 24)),
    ("Journey Together 4 Sleeved Booster Packs Art Set", (True, 4)),
    ("2x Journey Together 3 Pack Blister", (True, 2)),       # o 3 é o conteúdo do blister
    ("2x Journey Together Booster Box 36 Packs", (True, 2)),
    ("One Piece OP-10 Booster Packs", (False, None)),
    ("Journey Together SV-09 Sleeved Booster Packs", (False, None)),
    ("Journey Together SV9 Sleeved Boosters", (False, None)),
    ("Journey Together 3-Pack Blister", (False, None)),
    ("Journey Together Sleeved Booster Pack 10 Cards", (False, None)),
    ("Journey Together Sleeved Boosters 2025", (False, None)),
    ("Pokemon 151 Sleeved Booster Packs", (False, None)),
])
def test_unidade_legivel_e_numero_que_nao_e_quantidade(title, lote):
    assert SI.detect_lot(title) == lote


@pytest.mark.parametrize("title", [
    "Journey Together Sleeved Booster Pack em 6x",
    "Journey Together Sleeved Booster Pack em até 6x",
    "Journey Together Sleeved Booster Pack parcelado em 6x",
    "Journey Together Sleeved Booster Pack até 12x no cartão",
    "Journey Together Sleeved Booster Pack SV-09",
])
def test_parcela_e_codigo_do_set_nao_sao_lote_na_compra(title):
    row = _classifica(title, 20.0, {"jtg-blister-1pack": 8.0})
    assert (row.deal_confidence, row.sku_id) == ("GREEN", "jtg-blister-1pack")


# ── 6. Uma regra só para SÓ A CARTA: compra, venda e anúncio ativo ───────────────────
REG = S.build_registry(RAW)
FOREIGN = SI.build_foreign_signals(REG)


def _na_venda(title):
    return SI.match_records_to_skus([{"title": title}], REG)[0].get("sku_id")


def _no_anuncio(title):
    return [k.id for k in REG if BE.title_passes_gate(title, k, FOREIGN[k.id]["terms"])]


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Only Jumbo Card",
    "Mega Latias ex Box Only Promo Card",
    "Mega Latias ex Box Promo Card Only",
    "Mega Latias ex Box - Only 1 Jumbo Card",
    "Only the Jumbo Card from Mega Latias ex Box",
    "Just the Promo Cards from Mega Latias ex Box",
    "Mega Latias ex Box Jumbo-Card Only",
    "Mega Latias ex Box Cards Only",
    "Mega Latias ex Box Only Jumbo Card, Factory Sealed",
    "Mega Latias ex Box só a carta jumbo",
    "Mega Latias ex Box somente carta promo",
    "Mega Latias ex Box Oversized Card Only",
    "Mega Latias ex Box ONLY-Jumbo Card",
    "Mega Latias ex Box Only Mega Latias Card",
])
def test_so_a_carta_barra_na_compra_na_venda_e_no_anuncio(title):
    row = _classifica(title)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "nao_e_selado")
    assert not row.sku_id and not row.us_price_usd
    assert not _na_venda(title) and _no_anuncio(title) == []


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Factory Sealed with Jumbo Card - Only 1 Box Left",
    "Mega Latias ex Box with Jumbo Card, Only 2 Boxes Remaining",
    "Mega Latias ex Box with Jumbo Card - Only 1 Left",
    "Mega Latias ex Box Only 1 Box Left with Promo Card",
    "Only 3 Left! Mega Latias ex Box with Jumbo Card",
    "Mega Latias ex Box English Only Promo Card",
    "Mega Latias ex Box English Cards Only",
])
def test_caixa_com_carta_extra_continua_sendo_a_caixa_mas_vai_a_conferir(title):
    """r9: "jumbo", "promo" e "cards only" são palavras que o produto não diz."""
    row = _classifica(title)
    assert (row.sku_id, row.deal_confidence) == ("mega-latias-box", "YELLOW")
    assert not _na_venda(title) and _no_anuncio(title) == []


@pytest.mark.parametrize("title", ["Mega Latias ex Box", "Mega Latias ex Box - Only 1 Box Left"])
def test_caixa_com_estoque_ou_idioma_passa_nos_tres(title):
    row = _classifica(title)
    assert (row.sku_id, row.us_price_usd) == ("mega-latias-box", 40.0)
    assert _na_venda(title) == "mega-latias-box" and _no_anuncio(title) == ["mega-latias-box"]


# ── 7. Item sem preço não some da entrega, em nenhum dos dois formatos ───────────────
def _csv(path, linhas):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(dict.fromkeys(k for r in linhas for k in r)), restval="")
        w.writeheader()
        w.writerows(linhas)


def test_modo_antigo_mantem_o_item_sem_preco(tmp_path):
    com = {"ID Anúncio": "A", "Produto (canônico)": "Caixa", "Preço BR (R$)": "300", "Preço US (R$)": "800",
           "Margem venda %": "62.5"}
    sem = {"ID Anúncio": "B", "Produto (canônico)": "Pacote", "Preço BR (R$)": "20", "Preço US (R$)": ""}
    _csv(tmp_path / "s1" / "review_required.csv", [sem, com])
    _csv(tmp_path / "s1" / "rejected.csv", [dict(sem, **{"ID Anúncio": "C", "Motivo de rejeição": "nao_e_selado"})])
    rows = snapshot.collect_rows_legacy(results_root=tmp_path)
    assert [(r["ID Anúncio"], r["_total"]) for r in rows] == [("B", None), ("A", None)]   # a conferir: sem margem


def test_planilha_de_entrega_mostra_o_risco(tmp_path, monkeypatch):
    _csv(tmp_path / "unified_deals.csv", [
        {"Confiança do deal": "YELLOW", "Fonte": "liga", "Produto (canônico)": "Pacote", "Preço BR (R$)": "20",
         "Preço US (R$)": "", "Risco principal": "Título fala em vários pacotes", "URL": "https://liga/x"}])
    out = tmp_path / "out.xlsx"
    monkeypatch.setattr(sys, "argv", ["x", str(tmp_path), str(out)])
    build_delivery_xlsx.main()
    cab, linha = openpyxl.load_workbook(out)["A conferir"].iter_rows(values_only=True)
    assert dict(zip(cab, linha))["Risco"] == "Título fala em vários pacotes"
    assert dict(zip(cab, linha))["URL"] == "https://liga/x"


# ── 8. "Pedida órfã" só para anúncio ativo ───────────────────────────────────────────
@pytest.mark.parametrize("cor", ["YELLOW", "GREEN"])
@pytest.mark.parametrize("refs,orfa", [
    ({"sold": _venda(6)}, False),
    ({"sold": SEM_VENDA, "ebay": _bin(160.0)}, True),
    ({"ebay": _bin(160.0), "source": "ebay"}, True),
], ids=["venda", "fallback", "modo_ebay"])
def test_pedida_orfa_so_para_anuncio(tmp_path, cor, refs, orfa):
    titulo = TITLE + (" caixa amassada" if cor == "YELLOW" else "")
    row, antes = _todas_as_guardas(tmp_path, title=titulo, tcg=70.0, **refs)
    assert antes == cor and "não atinge o mínimo" in row.main_risk
    assert ("pedida órfã" in row.main_risk) == orfa


# ── 9. Regressões da 3ª revisão (2026-12-24) ─────────────────────────────────────────
@pytest.mark.parametrize("title", [
    "Journey Together,24 Sleeved Booster Packs",
    "Journey Together.24 Sleeved Booster Packs",
])
def test_virgula_antes_da_quantidade_nao_esconde_o_lote(title):
    assert SI.detect_lot(title) == (True, None)
    row = _classifica(title, 20.0, {"jtg-blister-1pack": 8.0})
    assert (row.deal_confidence, row.us_price_usd) == ("YELLOW", None)


def test_casa_decimal_continua_fora_da_contagem():
    assert SI.detect_lot("Journey Together Sleeved Booster Pack 4,24 pack") == (False, None)


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Jumbo Card **ONLY**",
    "Mega Latias ex Box **ONLY** Jumbo Card",
    "Mega Latias ex Box (Jumbo Card) -- ONLY!!",
    "Mega Latias ex Box Jumbo Card Only English NM",
    "Mega Latias ex Box Jumbo Card **ONLY** English",
    "Mega Latias ex Box Jumbo Card Only at Target",
])
def test_so_a_carta_com_destaque_ou_idioma_barra_nos_tres(title):
    test_so_a_carta_barra_na_compra_na_venda_e_no_anuncio(title)


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Factory Sealed with Jumbo Card - Only at Target",
    "Mega Latias ex Box with Jumbo Card Only available at Target",
    "Mega Latias ex Box with Jumbo Card Only English",
    "Mega Latias ex Box Jumbo Card (English Only)",
    "Mega Latias ex Box with Jumbo Card - Only in English",
])
def test_exclusividade_de_loja_e_idioma_continuam_sendo_a_caixa(title):
    test_caixa_com_carta_extra_continua_sendo_a_caixa_mas_vai_a_conferir(title)


OP = yaml.safe_load((ROOT / "sku_registry_onepiece.yaml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("nome", ["Two Legends - Booster Pack", "Two Legends - Sleeved Booster Pack"])
def test_two_legends_e_nome_de_colecao(nome):
    sku = next(s for s in S.build_registry(OP) if s.name.startswith(nome))
    assert SI.detect_lot(nome) == (False, None) and not S.several_packs_for_one(nome, sku)
    assert SI.detect_lot(f"2x {nome}") == (True, 2)
    assert SI.detect_lot(f"{nome} 24ct") == (True, None)


# ── Texto do vendedor nunca vira fórmula na planilha (Segurança, 2026-12-24) ─────────
def test_titulo_e_vendedor_que_comecam_com_igual_ficam_texto(tmp_path):
    import csv
    import openpyxl
    import run_all_sources as R
    titulo = '=HYPERLINK("http://falso.invalid","Booster Box")'
    row = S.ScanRow(listing_id="L1", title_br=titulo, source="liga", seller="+loja", url="https://liga/x", price_brl=10.0)
    row.bucket, row.deal_confidence = "rejected", "RED"
    normal = S.ScanRow(listing_id="L2", title_br="Booster Box", source="liga", seller="loja", url="https://liga/y", price_brl=10.0)
    normal.bucket, normal.deal_confidence = "rejected", "RED"
    unico = R._write_unified([row, normal], [], tmp_path, "t")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["currency"]["usd_brl"] = 5.0
    buckets = {"real_opportunities": [], "review_required": [], "rejected": [row, normal]}
    assert S.write_xlsx(buckets, cfg, "teste", tmp_path / "por_balde.xlsx")
    for arq, aba in ((unico, "Todos os Deals"), (tmp_path / "por_balde.xlsx", "Rejected")):
        ws = openpyxl.load_workbook(arq)[aba]
        col = [c.value for c in ws[1]].index("Título (BR)")
        celula = next(r[col] for r in ws.iter_rows(min_row=2) if str(r[col].value).startswith("="))
        assert (celula.value, celula.data_type) == (titulo, "s")
    linhas = {r["ID Anúncio"]: r for r in csv.DictReader((tmp_path / "unified_deals.csv").open(encoding="utf-8"))}
    assert (linhas["L1"]["Título (BR)"], linhas["L1"]["Vendedor"]) == ("'" + titulo, "'+loja")
    assert (linhas["L2"]["Título (BR)"], linhas["L2"]["Vendedor"]) == ("Booster Box", "loja")


@pytest.mark.parametrize("texto", ["=1+1", "+1", "-1", "@A1", "\t=1", "\r=1"])
def test_todo_comeco_de_formula_ganha_apostrofo_no_csv(texto):
    from sealed_arbitrage_scanner import _csv_text
    assert _csv_text(texto) == "'" + texto and _csv_text("Booster Box") == "Booster Box"


# ── 24/12: P1 antigos de lote e "only" em propaganda ─────────────────────────────────
@pytest.mark.parametrize("title", [
    "Journey Together 2x24 Sleeved Boosters", "Journey Together 2X24 Sleeved Booster Packs",
    "Journey Together 24 Sleeved Booster Pack", "Journey Together 6 Sleeved Booster Pack",
    "Journey Together 24 Sleeved Booster Packs - Complete Art Collection",
    "Journey Together x24 Sleeved Booster Packs Full Art Collection",
])
def test_lote_que_passava_por_um_pacote_vai_para_conferir(title):
    assert SI.detect_lot(title) in ((True, None), (True, 24))
    row = _classifica(title, 20.0, {"jtg-blister-1pack": 8.0})
    assert (row.deal_confidence, row.bucket, row.us_price_usd, row.sku_id) == ("YELLOW", "review_required", None, "")


@pytest.mark.parametrize("title", [
    "Pokemon Base Set 2 Booster Pack", "Scarlet & Violet 9 Sleeved Booster Pack", "One Piece OP-10 Sleeved Booster Pack",
    "Journey Together Booster Box 2x18 Packs", "Mega Latias Premium Collection 4 Booster Packs", "Journey Together 1 Sleeved Booster Pack",
])
def test_numero_do_nome_ou_do_conteudo_nao_vira_lote(title):
    assert SI.detect_lot(title) == (False, None)


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box - the only way to get these promo cards", "Mega Latias ex Box - Only the best cards inside",
    "Mega Latias ex Box Apenas Cartas em Ingles",
])
def test_only_em_propaganda_vai_para_conferir_e_nao_vira_referencia(title):
    row = _classifica(title)
    assert (row.deal_confidence, row.bucket, row.sku_id) == ("YELLOW", "review_required", "mega-latias-box")
    assert "só a carta" in row.main_risk
    assert SI.only_the_card(title)                                   # na venda e no anúncio ativo segue fora do preço


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box - Only the best cards inside - Jumbo Card Only", "Only the Mega Latias Jumbo Card - ex Box",
    "Mega Latias ex Box Apenas a Carta Jumbo em Ingles",
])
def test_so_a_carta_continua_fora_mesmo_com_propaganda(title):
    row = _classifica(title)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "nao_e_selado")
