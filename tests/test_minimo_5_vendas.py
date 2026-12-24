"""Operador 2026-12-22: verde só com 5 vendas avulsas no eBay (era 2)."""
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import sealed_arbitrage_scanner as S  # noqa: E402
from lib import sold_reference as SR  # noqa: E402
from test_sold_classification import SKU, _config, _registry, _sold, _write  # noqa: E402
from test_sold_reference import _agg, _rec  # noqa: E402

POKEMON = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def _cor(tmp_path, sold):
    """Regras do config real, margem de 50% (GREEN se a amostra bastar)."""
    cfg = _config()
    cfg["sold_reference"] = POKEMON["sold_reference"]
    _write(tmp_path, sold=sold)
    ref, prices = S.load_classification_reference(cfg, tmp_path)
    row = S.ScanRow(listing_id="L1", title_br="Surging Sparks Caixa de Booster (English)", source="liga",
                    seller="x", url="https://liga/x", price_brl=500.0)
    S.classify(row, _registry(), prices, cfg)
    S.load_and_apply_sold([row], ref, cfg, tmp_path)
    return row


@pytest.mark.parametrize("n,cor", [(2, "RED"), (4, "RED"), (5, "GREEN"), (9, "GREEN")])
def test_verde_so_com_5_vendas(tmp_path, n, cor):
    sold = _sold(200.0, n, n_unit=n, thin=n < 5)
    sold["min_sales_for_green"] = 5
    row = _cor(tmp_path, sold)
    assert row.deal_confidence == cor and row.total_margin_pct == 0.5
    if cor == "RED":   # poucas vendas é régua (24/12): margem à vista, fora dos aprovados
        assert (row.bucket, row.reject_reason) == ("rejected", "poucas_vendas") and f"{n} venda(s) avulsa(s) < 5" in row.main_risk


def test_arquivo_gerado_com_a_regra_antiga_nao_afrouxa(tmp_path):
    """sold_reference.json feito com mínimo 2 diz thin=False com 3 vendas."""
    assert _sold(200.0, 3)["min_sales_for_green"] == 2
    assert _cor(tmp_path, _sold(200.0, 3)).reject_reason == "poucas_vendas"


def test_lote_nao_completa_as_5(tmp_path):
    assert _cor(tmp_path, _sold(200.0, 6, n_unit=4)).reject_reason == "poucas_vendas"


def test_agregacao_usa_5_por_padrao():
    recs = [_rec(f"10000000{i}", 100 + i, i) for i in range(1, 6)]
    assert SR.DEFAULTS["min_sales_for_green"] == POKEMON["sold_reference"]["min_sales_for_green"] == 5
    assert _agg(recs[:4])["entries"][SKU]["thin"] is True
    assert _agg(recs)["entries"][SKU]["thin"] is False


def test_nota_da_entrega_mostra_o_minimo_do_scan(tmp_path, monkeypatch):
    from test_snapshot_sold import META_SOLD, _row, _run
    for nome, extra, texto in (("a", {"min_sales_for_green": 5}, "5 vendas avulsas"), ("b", {}, "2 vendas avulsas")):
        (tmp_path / nome).mkdir()
        assert texto in _run(tmp_path / nome, monkeypatch, [_row()], {**META_SOLD, **extra})


def test_orquestrador_grava_o_minimo_no_scan(tmp_path, monkeypatch):
    from test_ebay_enrichment import _run_orchestrator
    out, _ = _run_orchestrator(tmp_path, monkeypatch, with_ebay=False)
    assert json.loads((out / "run_meta.json").read_text(encoding="utf-8"))["min_sales_for_green"] == 5
