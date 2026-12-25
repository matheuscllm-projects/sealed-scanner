"""Na dúvida, a oferta sai do cálculo de arbitragem (dono, 24/12/2026): sem margem, ROI nem lucro, fora de
aprovados, ranking, totais e recomendação, só na lista "A conferir". Régua (abaixo do corte) não é dúvida:
fica com margem, fora dos aprovados. Offline, com a referência de venda montada aqui."""
import argparse
import csv
import json
import pathlib
import sys

import openpyxl
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]
import build_delivery_xlsx  # noqa: E402
import run_all_sources as ORQ  # noqa: E402
import sealed_arbitrage_scanner as S  # noqa: E402
import snapshot_friendly  # noqa: E402
from scripts import snapshot  # noqa: E402
from test_sold_classification import SKU, _now_iso, _sold  # noqa: E402

VAZIAS = ("Margem venda %", "ROI aquisição %", "Lucro bruto (R$)", "Margem vs eBay %", "Margem vs TCG %")


def _scan(tmp_path, monkeypatch, capturada=0):
    monkeypatch.setattr(S, "resolve_fx_rate", lambda cfg: "manual (test)")
    monkeypatch.setattr(ORQ, "SCRIPT_DIR", tmp_path)
    (tmp_path / "data").mkdir()
    sold = _sold(200.0, 1, captured=_now_iso(capturada))               # booster box: 1 venda só
    sold["entries"]["ssp-etb-en"] = {**sold["entries"][SKU], "n": 5, "thin": False}
    (tmp_path / "data" / "sold_reference.json").write_text(json.dumps(sold), encoding="utf-8")
    (tmp_path / "data" / "us_reference.json").write_text(json.dumps(
        {"captured_at": _now_iso(), "prices": {SKU: 200.0, "ssp-etb-en": 200.0}}), encoding="utf-8")
    etb, box = "Surging Sparks Elite Trainer Box (English)", "Surging Sparks Booster Box (English)"
    mock = tmp_path / "l.json"
    mock.write_text(json.dumps({"listings": [
        {"id": i, "title": t, "price_brl": p, "seller": "v", "url": "https://liga/" + i, "qty_avail": 1}
        for i, t, p in (("ANOMALA", etb, 100.0), ("FINA", box, 500.0), ("BOA", etb, 500.0), ("REGUA", etb, 900.0))]}),
        encoding="utf-8")
    args = argparse.Namespace(sources="mock", mock=str(mock), config=str(ROOT / "config.yaml"),
                              registry=str(ROOT / "sku_registry.yaml"))
    assert ORQ.run(args) == 0
    return sorted((tmp_path / "results").glob("unified_*/"))[-1]


def _aba(arquivo, nome):
    cab, *linhas = openpyxl.load_workbook(arquivo)[nome].iter_rows(values_only=True)
    return [dict(zip(cab, r)) for r in linhas]


def _md(monkeypatch, tmp_path, modulo, scan):
    saida = tmp_path / modulo.__name__.split(".")[-1]
    monkeypatch.setattr(snapshot, "OUT_DIR", saida)
    monkeypatch.setattr(modulo.snap if hasattr(modulo, "snap") else modulo, "OUT_DIR", saida)
    monkeypatch.setattr(sys, "argv", ["x", "--scan-dir", str(scan)])
    modulo.main()
    return next(saida.glob("*.md")).read_text(encoding="utf-8")


def test_duvida_sai_da_conta_em_todas_as_saidas(tmp_path, monkeypatch):
    scan = _scan(tmp_path, monkeypatch)
    linhas = {r["ID Anúncio"]: r for r in csv.DictReader((scan / "unified_deals.csv").open(encoding="utf-8"))}
    for i, cor, motivo in (("ANOMALA", "RED", "margem anômala"), ("FINA", "YELLOW", "sem referência: só 1 venda(s)")):
        r = linhas[i]
        assert (r["Confiança do deal"], r["Motivo da conferência"]) == (cor, motivo)
        assert [r.get(c, "") for c in VAZIAS] == [""] * 5 and "%" not in r["Risco principal"], r["Risco principal"]
        assert r["Preço BR (R$)"] and bool(r["Preço US (R$)"]) == (i != "FINA")   # 1 venda: sem preço
    assert (linhas["BOA"]["Confiança do deal"], linhas["BOA"]["Margem venda %"]) == ("GREEN", "50.50")
    assert (linhas["REGUA"]["Confiança do deal"], linhas["REGUA"]["Margem venda %"]) == ("RED", "10.89")

    unico = next(scan.glob("unified_sealed_*.xlsx"))
    assert [r["ID Anúncio"] for r in _aba(unico, "Todos os Deals")] == ["BOA", "REGUA"]
    assert [r["ID Anúncio"] for r in _aba(unico, "A conferir")] == ["ANOMALA", "FINA"]

    rows = snapshot.collect_rows_unified(scan, include_unpriced=True)
    grupo, = snapshot.group_products(rows, sold_mode=True)          # a booster box não vira produto
    assert (grupo["bucket"], round(grupo["margem"], 1), grupo["n_ofertas"], grupo["qtd_total"]) == (
        "real_opportunities", 50.5, 1, 1)

    md = _md(monkeypatch, tmp_path, snapshot, scan)
    antes, resto = md.split("## 🟡 A conferir", 1)
    conferir = resto.split("\n## ")[0]
    assert "liga/ANOMALA" not in antes and "liga/FINA" not in antes
    assert "Por motivo: margem anômala 1 · sem referência: só 1 venda(s) 1" in conferir
    assert conferir.index("liga/ANOMALA") < conferir.index("liga/FINA") and "%" not in conferir.replace("%2", "")
    assert "| — | 🔴 RED" not in antes.split("### ")[0]

    simples = _md(monkeypatch, tmp_path, snapshot_friendly, scan)
    assert "Por motivo: margem anômala 1 · sem referência: só 1 venda(s) 1" in simples
    assert "**0** produto(s) reprovados" in simples

    saida = tmp_path / "entrega.xlsx"
    monkeypatch.setattr(sys, "argv", ["x", str(scan), str(saida)])
    build_delivery_xlsx.main()
    assert [r["URL"] for r in _aba(saida, "Deals (GREEN)")] == ["https://liga/BOA"]
    assert [r["URL"] for r in _aba(saida, "A conferir")] == ["https://liga/ANOMALA", "https://liga/FINA"]
    assert all(r["Margem venda %"] in (None, "") for r in _aba(saida, "A conferir"))


def test_referencia_velha_tira_tambem_a_linha_de_regua(tmp_path, monkeypatch):
    scan = _scan(tmp_path, monkeypatch, capturada=5)
    linhas = {r["ID Anúncio"]: r for r in csv.DictReader((scan / "unified_deals.csv").open(encoding="utf-8"))}
    for i, cor in (("BOA", "YELLOW"), ("REGUA", "RED")):   # régua e dúvida é dúvida
        assert (linhas[i]["Confiança do deal"], linhas[i]["Margem venda %"],
                linhas[i]["Motivo da conferência"]) == (cor, "", "referência velha")


FALSE_LINK = "Box [oferta](http://golpe.example/x) <img src=x onerror=a> `c` | https://golpe.example WWW.golpe.example a@golpe.example"


def test_titulo_de_terceiro_nao_vira_link_html_nem_celula():
    r = {"_bucket": "review_required", "ID Anúncio": "LIGA-1", "Título (BR)": FALSE_LINK,
         "Produto (canônico)": "Box", "URL": "https://loja.example/item (1)|a",
         "TCG URL": "", "eBay URL": "https://ebay.example/itm/1"}
    line = next(x for x in snapshot.doubt_lines([r]) if x.startswith("| Liga"))
    assert line.count("|") == 8                      # 7 células, nenhuma a mais
    assert "<img" not in line and "`" not in line
    titulo = line.split("|")[2]
    assert "](" not in titulo and "://" not in titulo
    assert "www." not in titulo.lower() and "@" not in titulo
    assert snapshot.links_cell(r) in line
    assert "[oferta](https://loja.example/item%20%281%29%7Ca)" in line
    assert "[eBay](https://ebay.example/itm/1)" in line
