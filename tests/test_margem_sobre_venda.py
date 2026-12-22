"""Margem sobre a VENDA (padrão da frota): margem = (ref-compra)/ref; ROI = (ref-compra)/compra.
ROI é só informativo. Casos de ouro idênticos em todos os repos."""
import pathlib
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import sealed_arbitrage_scanner as S  # noqa: E402
import snapshot  # noqa: E402

TITLE = "Surging Sparks Booster Box (English)"


def _classify(compra, ref_brl, **criteria):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["currency"]["usd_brl"] = 5.0
    cfg["deal_criteria"].update(criteria)
    reg = S.build_registry(yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8")))
    row = S.ScanRow(listing_id="x", title_br=TITLE, source="liga", seller="v", url="u", price_brl=compra)
    return S.classify(row, reg, {"ssp-booster-box-en": ref_brl / 5.0}, cfg)


@pytest.mark.parametrize("compra,ref,margem,roi,passa", [
    (75.0, 100.0, 0.25, 1 / 3, False),
    (70.0, 100.0, 0.30, 0.428571, True),     # fronteira
    (100.0, 80.0, -0.25, -0.20, False)])
def test_casos_de_ouro(compra, ref, margem, roi, passa):
    row = _classify(compra, ref)
    assert row.total_margin_pct == pytest.approx(margem, abs=1e-4)
    assert row.roi_pct == pytest.approx(roi, abs=1e-4)
    assert (row.deal_confidence == "GREEN") is passa


@pytest.mark.parametrize("ref,compra", [(100, 0), (0, 100), (-1, 100), (100, -5), (0, 0)])
def test_preco_invalido_nunca_vira_margem(ref, compra):
    assert S.gross_margin(compra, ref) == 0.0
    fin = S.compute_margin(compra, ref, {"currency": {"usd_brl": 1.0}})
    assert fin["total_margin_pct"] == 0.0 and fin["roi_pct"] == 0.0
    assert snapshot.margem_venda(compra, ref) is None and snapshot.roi_aquisicao(compra, ref) is None


def test_29_996_nao_arredonda_para_o_corte():
    assert _classify(70.004, 100.0).deal_confidence == "RED"


@pytest.mark.parametrize("roi_x,anomalo", [(1.9999, False), (2.0, True), (2.5, True)])
@pytest.mark.parametrize("teto", [2 / 3, 2.0])   # 2.0 = config antigo, base compra
def test_teto_anomalo_equivale_a_roi_200(roi_x, anomalo, teto):
    row = _classify(1000.0, 1000.0 * (1 + roi_x), review_above_margin_pct=teto)
    assert (row.reject_reason == "margem_anomala") is anomalo


@pytest.mark.parametrize("cfg", ["config.yaml", "config_onepiece.yaml"])
def test_configs_dos_dois_jogos(cfg):
    c = yaml.safe_load((ROOT / cfg).read_text(encoding="utf-8"))["deal_criteria"]
    assert c["min_total_margin_pct"] == 0.30
    assert c["review_above_margin_pct"] == pytest.approx(2 / 3)


def test_csv_antigo_e_convertido_e_nunca_misturado():
    assert snapshot._row_margin({"Margem total %": "100.0"}) == pytest.approx(50.0)
    assert snapshot._row_margin({"Margem venda %": "30.0", "Margem total %": "999"}) == 30.0
    assert snapshot._row_margin({}) is None


def test_csv_novo_tem_as_duas_colunas():
    labels = [label for _, label in S.CSV_COLUMNS]
    assert "Margem venda %" in labels and "ROI aquisição %" in labels
    assert "Margem total %" not in labels
    row = _classify(70.0, 100.0)
    assert S.cell_value(row, "total_margin_pct") == "30.00" and S.cell_value(row, "roi_pct") == "42.86"
