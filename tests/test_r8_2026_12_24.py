"""r8: venda descolada do TCGplayer vai a conferir; jogo sem fonte de vendas só aprova contra o preço de mercado,
com aviso; todo aviso chega ao CSV, ao XLSX e ao markdown. Preços inventados, offline."""
import csv
import json
import sys

import pytest
from openpyxl import load_workbook

import sealed_arbitrage_scanner as S
from lib import sold_importers as SI
from scripts import snapshot as SNAP
from tests.test_sell_ref_plausibility import SKU_ID, _config_ebay, _green_row

sys.path.insert(0, str(SNAP.ROOT / "scripts"))
import build_delivery_xlsx as BX  # noqa: E402
import snapshot_friendly as SF  # noqa: E402

MARKET = {"reference": "TCGPlayer marketPrice via tcgcsv.com"}


def test_p1_venda_descolada_vai_a_conferir_mesmo_passando_contra_o_tcg():
    row = _green_row(price_brl=300.0, ebay_usd=200.0)   # 2x o TCG; contra o TCG a margem ainda é 40%
    S.apply_sell_ref_plausibility_guard([row], {SKU_ID: 100.0}, _config_ebay())
    assert (S.output_bucket(row), row.doubt_kind) == ("review_required", "referência divergente do TCGplayer")


@pytest.mark.parametrize("captured,prices", [("2020-01-01T00:00:00Z", {SKU_ID: 100.0}), (None, {})])
def test_p1_tcg_vencido_ou_sem_o_sku_deixa_aviso(tmp_path, captured, prices):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "us_reference_onepiece.json").write_text(
        json.dumps({"captured_at": captured, "prices": prices}), encoding="utf-8")
    row = _green_row()
    S.load_and_apply_sell_ref_guard([row], _config_ebay(), tmp_path)
    assert row.deal_confidence == "GREEN" and "sem comparação com o TCGplayer" in row.notice


def _op(source="tcg"):
    config = _config_ebay()
    config["references"]["classification_source"] = source
    return config


def test_p1_sem_fonte_de_vendas_aprova_so_mercado_e_avisa():
    row = _green_row()
    S.apply_sales_check([row], MARKET, _op())
    assert (row.deal_confidence, row.notice) == ("GREEN", "sem checagem de vendas")


@pytest.mark.parametrize("ref,source", [({"reference": "TCGPlayer lowPrice via tcgcsv.com"}, "tcg"),
                                        ({}, "tcg"), (MARKET, "ebay")])
def test_referencia_que_nao_e_mercado_fica_fora_com_margem_a_vista(ref, source):
    row = _green_row()
    margem = row.total_margin_pct
    S.apply_sales_check([row], ref, _op(source))
    S.blank_doubts([row])
    assert (S.output_bucket(row), row.reject_reason, row.doubt_kind) == ("rejected", "referencia_nao_e_mercado", "")
    assert row.total_margin_pct == margem and row.main_risk


def test_jogo_com_fonte_de_vendas_sem_checagem_fica_fora():
    row, config = _green_row(), _op()
    config.pop("game")
    S.apply_sales_check([row], MARKET, config)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "checagem_de_vendas_nao_rodou")


def test_primeira_leitura_rejeitada_e_segunda_diferente_vai_a_conferir():
    row = _green_row()
    row.deal_confidence, row.bucket, row.reject_reason, row.readings_differ = "RED", "rejected", "nao_e_selado", True
    S.blank_doubts([row])
    assert S.output_bucket(row) == "review_required"


@pytest.mark.parametrize("titulo,carta", [("Booster Box Ingles Lancamento 08/11/2024", False),
                                          ("Booster Box pre venda 8/11/24", False),
                                          ("Pikachu 238/191", True), ("Charizard 4 / 102", True)])
def test_data_nao_e_numero_de_carta(titulo, carta):
    assert S.looks_like_single_card(titulo) is carta


def test_porcento_duplo_nao_abre_comentario():
    assert "%%" not in SNAP._cell("Box 100%% lacrado %%%")


def _saidas(tmp_path, monkeypatch, row):
    scan = tmp_path / "unified_x"
    scan.mkdir()
    cols = S.csv_columns(_op())
    S.write_csv([row], scan / "unified_deals.csv", cols)
    linhas = SNAP.collect_rows_unified(scan, include_unpriced=True)
    md = "\n".join(SNAP.notice_lines(linhas))
    friendly = SF.render(SNAP.group_products(linhas), {}, scan.name, "s", linhas)
    monkeypatch.setattr(sys, "argv", ["x", str(scan), str(tmp_path / "e.xlsx")])
    BX.main()
    with (scan / "unified_deals.csv").open(encoding="utf-8") as fh:
        no_csv = next(csv.DictReader(fh))["Aviso"]
    abas = load_workbook(tmp_path / "e.xlsx")
    no_xlsx = [str(v) for ws in abas for r in ws.iter_rows(values_only=True) for v in r if v]
    return no_csv, " ".join(no_xlsx), md, friendly


@pytest.mark.parametrize("aviso", getattr(S, "AVISOS", ("sem checagem de vendas", "sem comparação com o TCGplayer")))
def test_todo_aviso_chega_as_tres_saidas(tmp_path, monkeypatch, aviso):
    row = _green_row()
    row.notice = aviso
    for saida in _saidas(tmp_path, monkeypatch, row):
        assert aviso in saida, saida[:400]


def test_aviso_na_linha_do_produto_e_totais_separados(tmp_path, monkeypatch):
    row = _green_row()
    row.notice = "sem checagem de vendas"
    _csv, xlsx, md, friendly = _saidas(tmp_path, monkeypatch, row)
    assert "aprovadas sem checagem de vendas: 1" in md and "aprovadas sem checagem de vendas: 1" in friendly
    assert "Aprovadas sem checagem de vendas" in xlsx
    linhas = SNAP.collect_rows_unified(tmp_path / "unified_x", include_unpriced=True)
    assert "sem checagem de vendas" in SNAP.group_status_label(SNAP.group_products(linhas)[0])


def test_aba_a_conferir_tem_motivo_e_links(tmp_path, monkeypatch):
    row = _green_row()
    row.ebay_url = "https://www.ebay.com/itm/1"
    S._para_conferir(row, "referência velha")
    _saidas(tmp_path, monkeypatch, row)
    ws = load_workbook(tmp_path / "e.xlsx")["A conferir"]
    linha = dict(zip([c.value for c in ws[1]], [c.value for c in ws[2]]))
    assert linha["Motivo da conferência"] == "referência velha" and linha["Link da referência"].startswith("https://")


def test_market_ausente_com_menor_anuncio_nao_entra_na_referencia(tmp_path, monkeypatch):
    import build_us_reference as B
    reg = tmp_path / "r.yaml"
    reg.write_text("skus:\n" + "".join(
        f"  - {{id: {i}, tcgplayer_group_id: 1, tcgplayer_product_id: {n}, product_type: X}}\n"
        for n, i in enumerate(("com-mercado", "so-anuncio"), 1)), encoding="utf-8")
    monkeypatch.setattr(B, "fetch_json", lambda url: {"results": [
        {"productId": 1, "subTypeName": "Normal", "marketPrice": 90.0, "lowPrice": 80.0},
        {"productId": 2, "subTypeName": "Normal", "marketPrice": None, "lowPrice": 80.0}]})
    monkeypatch.setattr(B.new_sets, "refresh", lambda *a, **k: None)
    out = tmp_path / "us.json"
    assert B.main(["--game", "onepiece", "--registry", str(reg), "--output", str(out)]) == 0
    assert list(json.loads(out.read_text(encoding="utf-8"))["prices"]) == ["com-mercado"]


def _registry():
    return S.build_registry(S.load_yaml(SNAP.ROOT / "sku_registry.yaml", "registry"))


@pytest.mark.parametrize("edicao", ["1st Edition", "First Edition", "1ª Edição", "Unlimited", "Shadowless",
                                    "Pokemon Center", "Exclusive", "#2.2"])
def test_venda_de_outra_edicao_ou_variacao_nao_entra_na_mediana(edicao):
    reg = _registry()
    nome = next(s for s in reg if s.id == "ssp-booster-box-en").name
    [rec] = SI.match_records_to_skus([{"title": f"{nome} {edicao}"}], reg)
    assert rec["sku_id"] != "ssp-booster-box-en"


def test_venda_do_proprio_pokemon_center_exclusive_continua():
    reg = _registry()
    nome = next(s for s in reg if s.id == "ah-etb-pc-en").name
    [rec] = SI.match_records_to_skus([{"title": nome}], reg)
    assert rec["sku_id"] == "ah-etb-pc-en"


def test_variacao_numerica_depois_de_cerquilha_nao_some():
    sku = next(s for s in _registry() if s.id == "ssp-booster-box-en")
    assert S.title_doubt(f"{sku.name} #2.2", sku) and not S.title_doubt(sku.name, sku)


def test_exclusive_num_sku_pokemon_center_e_o_proprio_produto():
    reg = _registry()
    [rec] = SI.match_records_to_skus([{"title": "Prismatic Evolutions Pokemon Center Elite Trainer Box (Exclusive)"}], reg)
    assert rec["sku_id"] == "pre-etb-pc-en"
