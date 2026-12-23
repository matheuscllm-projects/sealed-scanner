"""Erros de preço confirmados em 2026-12-23: contagem de "24 Sleeved Boosters", carta jumbo
avulsa na compra, referência descolada em linha YELLOW e lote contado em arquivo antigo."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import sealed_arbitrage_scanner as S  # noqa: E402
from lib import sold_importers as SI  # noqa: E402
from test_minimo_5_vendas import _cor  # noqa: E402
from test_sell_ref_plausibility import SKU_ID, _config_ebay, _green_row  # noqa: E402
from test_sold_classification import _sold  # noqa: E402

RAW = yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8"))


# ── 1. "24 Sleeved Boosters" é caixa de pacotes, como "24 Sleeved Booster Packs" ─────
@pytest.mark.parametrize("title", [
    "Pokemon Surging Sparks 24 Sleeved Boosters",
    "Pokemon Surging Sparks Sleeved Booster Pack - 24 Sleeved Boosters",
    "Pokemon Surging Sparks Sleeved Boosters 24ct",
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
])
def test_pacote_unico_e_conteudo_de_caixa_nao_sao_lote(title):
    assert SI.detect_lot(title) == (False, None)


# ── 2. Só a carta não casa com a caixa lacrada ───────────────────────────────────────
def _classifica(title):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["currency"]["usd_brl"] = 5.0
    row = S.ScanRow(listing_id="L1", title_br=title, source="liga", seller="x",
                    url="https://liga/x", price_brl=100.0)
    S.classify(row, S.build_registry(RAW), {"mega-latias-box": 40.0}, cfg)
    return row


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box Jumbo Card Only",
    "Mega Latias ex Box (Jumbo Only)",
    "Mega Latias ex Box - Promo Cards Only",
])
def test_so_a_carta_sai_red_auditavel_sem_preco_da_caixa(title):
    row = _classifica(title)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "nao_e_selado")
    assert not row.sku_id and not row.us_price_usd


@pytest.mark.parametrize("title", [
    "Mega Latias ex Box",
    "Mega Latias ex Box with Jumbo Card",
    "Mega Latias ex Box Promo Card + Jumbo Card (English Only)",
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


def test_yellow_descolada_que_passa_pelo_tcg_ganha_so_a_nota():
    row = _yellow(price_brl=300.0, ebay_usd=200.0)
    stats = S.apply_sell_ref_plausibility_guard([row], {SKU_ID: 100.0}, _config_ebay())
    assert row.deal_confidence == "YELLOW" and "ainda passa o mínimo" in row.main_risk
    assert stats["kept_with_note"] == 1


def test_yellow_com_referencia_coerente_fica_igual():
    row = _yellow(price_brl=208.0, ebay_usd=50.0)
    S.apply_sell_ref_plausibility_guard([row], {SKU_ID: 38.01}, _config_ebay())
    assert (row.main_risk, row.recommended_action) == ("risco X", "ação Y")


# ── 4. Arquivo de referência antigo (sem n_unit): lote não conta como venda avulsa ───
def test_arquivo_antigo_desconta_os_lotes(tmp_path):
    row = _cor(tmp_path, _sold(200.0, 6, from_lot_n=2))
    assert (row.deal_confidence, row.bucket) == ("YELLOW", "review_required")
    assert "4 venda(s) avulsa(s) < 5" in row.main_risk


@pytest.mark.parametrize("extra", [
    {"from_lot_n": 0},
    {"from_lot_n": 1},                  # sobram 5 avulsas
    {"from_lot_n": 3, "n_unit": 5},     # arquivo novo: vale o n_unit gravado
])
def test_cinco_avulsas_seguem_verdes(tmp_path, extra):
    assert _cor(tmp_path, _sold(200.0, 6, **extra)).deal_confidence == "GREEN"
