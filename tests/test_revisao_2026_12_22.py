"""Revisão de 2026-12-22: um teste para cada erro que fazia perder oferta boa ou mostrar falsa."""
import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]
import build_delivery_xlsx  # noqa: E402
import build_ebay_reference as BE  # noqa: E402
import build_sold_reference as BS  # noqa: E402
import liga_adapter as L  # noqa: E402
import sealed_arbitrage_scanner as S  # noqa: E402
import snapshot  # noqa: E402
import snapshot_friendly  # noqa: E402
from lib import errors, sold_importers as SI  # noqa: E402
from test_sold_reference import _agg, _rec, _setup_builder  # noqa: E402


@pytest.fixture(scope="module")
def registry():
    return S.build_registry(yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8")))


# ── produto sem referência: 29 SKUs só tinham nome em português ─────────────
EN_TITLES = [
    ("Pokemon TCG Hop's Zacian ex Box Sealed New", "zacian-hop"),
    ("Pokemon Mega Kangaskhan ex Box SEALED", "kangaskhan"),
    ("Pokemon Mega Latias EX Box", "latias"),
    ("Pokemon TCG Journey Together Build & Battle Box Factory Sealed", "build-battle"),
    ("Pokemon Black Bolt Binder Collection", "blk"),
    ("Pokemon Phantasmal Flames Sleeved Booster Pack", "1pack"),
]


@pytest.mark.parametrize("title,trecho", EN_TITLES)
def test_titulo_ingles_do_ebay_acha_o_sku_nos_tres_lugares(registry, title, trecho):
    rec = SI.match_records_to_skus([{"title": title}], registry)[0]
    assert rec["match_status"] == "ok", rec
    sid = rec["sku_id"]
    assert trecho in sid
    foreign = SI.build_foreign_signals(registry)
    assert [k.id for k in registry if BE.title_passes_gate(title, k, foreign[k.id]["terms"])] == [sid]
    assert [k.id for k in S.match_listing(title, registry)] == [sid]


@pytest.mark.parametrize("title", [
    "Pokemon Scarlet & Violet Destined Rivals Build & Battle Stadium",   # caixa maior, outro preço
    "Pokemon Mega Charizard ex Super Premium Collection Binder",
])
def test_produto_parecido_nao_vira_o_sku_da_build_battle(registry, title):
    assert not [k.id for k in S.match_listing(title, registry) if "build-battle" in k.id]


def test_menor_anuncio_do_set_base_ignora_sub_set(registry):
    """"Mega Evolution Perfect Order ..." é outro produto, não o set-base "Mega Evolution"."""
    foreign = SI.build_foreign_signals(registry)
    title = "Pokemon Mega Evolution Perfect Order Build and Battle Box New"
    ids = [k.id for k in registry if BE.title_passes_gate(title, k, foreign[k.id]["terms"])]
    assert ids and "mega-evolution-build-battle" not in ids


def test_dict_do_yaml_e_objeto_leem_os_mesmos_termos(registry):
    raw = yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8"))["skus"]
    com = [d for d in raw if d.get("ebay_match")]
    by_id = {k.id: k for k in registry}
    assert len(com) >= 25
    for d in com:
        assert set(d["ebay_match"]) <= {"set_terms", "type_terms", "requires_terms", "extra_exclude_terms"}
        assert SI._sku_terms(d) == SI._sku_terms(by_id[d["id"]]), d["id"]


# ── venda realizada: lote e coleta parcial ──────────────────────────────────
MIN_2 = {"sold_reference": {"min_sales_for_green": 2}}


def test_lote_entra_na_mediana_mas_nao_fecha_o_minimo_de_vendas():
    e = _agg([_rec("100000001", 100), _rec("100000002", 220, 1, is_lot=True, units_in_lot=2)], MIN_2)
    e = e["entries"]["ssp-booster-box-en"]
    assert e["n"] == 2 and e["n_unit"] == 1 and e["thin"] is True
    e = _agg([_rec("100000001", 100), _rec("100000002", 110)], MIN_2)["entries"]["ssp-booster-box-en"]
    assert e["n_unit"] == 2 and e["thin"] is False


def test_coleta_parcial_nao_carimba_a_referencia_como_de_hoje(tmp_path, monkeypatch):
    html = ('<ul><li class="s-item"><a class="s-item__link" href="https://www.ebay.com/itm/257292810881">'
            '<div class="s-item__title">Pokemon Surging Sparks Booster Box Sealed</div></a>'
            '<span class="s-item__price">$150.00</span><div class="s-item__caption">Sold  %s</div></li></ul>'
            % (datetime.now() - timedelta(days=2)).strftime("%b %d, %Y"))
    argv, out, _ = _setup_builder(tmp_path, monkeypatch, lambda url: ("t", "https://www.ebay.com/sch", html))
    carimbo = tmp_path / "ebay_sold.last_collect.json"
    carimbo.write_text(json.dumps({"collected_at": "2026-11-10T12:00:00Z"}), encoding="utf-8")
    assert BS.main(argv + ["--collect", "--limit-skus", "1"]) == 0
    ref = json.loads(out.read_text(encoding="utf-8"))
    assert ref["entries"]["ssp-booster-box-en"]["usd"] == 150.0       # a venda nova entra
    assert ref["captured_at"] == "2026-11-10T12:00:00Z"               # a data não avança
    assert json.loads(carimbo.read_text(encoding="utf-8"))["collected_at"] == "2026-11-10T12:00:00Z"


# ── Liga: preço lido errado é oferta falsa ──────────────────────────────────
def _price(classes):
    divs = "".join('<div style="background-image:url(marketplace/v2.png)"></div>' if c == "," else
                   f'<div class="mXxQb {c}"></div>' for c in classes)
    return BeautifulSoup(f'<div class="new-price"><div class="imgnum-monet">R$</div>{divs}</div>',
                         "html.parser").select_one(".new-price")


MAPA = {f"digi{d}": str(d) for d in range(10)}


def _cls(texto):
    return ["," if c == "," else ("perdida" if c == "x" else f"digi{c}") for c in texto]


@pytest.mark.parametrize("texto,valor", [
    ("299,90", 299.90), ("1,299,90", 1299.90), ("1299", 1299.0),
    ("x,299,90", None),      # 1 perdido: R$ 1.299,90 virava R$ 299,90
    ("1299,9x", None),
])
def test_digito_ilegivel_descarta_o_preco_em_vez_de_encolher(texto, valor):
    assert L._decode_price_block(_price(_cls(texto)), MAPA) == valor


def test_digito_com_correlacao_ruim_descarta_o_preco():
    assert L._decode_price_block(_price(_cls("199,90")), dict(MAPA, digi1="?")) is None


def test_quantidade_com_digito_ilegivel_e_desconhecida():
    def qty(texto):
        divs = "".join(f'<div class="qGoMk {c}"></div>' for c in _cls(texto))
        return BeautifulSoup(f'<div class="q"><div class="imgnum-unid">de</div>{divs}</div>',
                             "html.parser").select_one(".q")
    assert L._decode_qty_block(qty("12"), MAPA) == 12
    assert L._decode_qty_block(qty("1x"), MAPA) is None


class _Site:
    """1 categoria com `n` produtos; a página do produto em `ruins` falha `vezes` vezes."""

    def __init__(self, n, ruins, vezes):
        self.n, self.falhas = n, {p: vezes for p in ruins}

    def get(self, url, **kw):
        if "prod/view" in url:
            return url.split("pcode=")[1].split("&")[0].encode()
        if "&page=" in url:
            return b""
        return "".join(f'<a href="/?view=prod/view&amp;pcode={p}&amp;prod=(ING)%20Blister%20{p}">x</a>'
                       for p in range(1, self.n + 1)).encode()

    def close(self):
        pass


@pytest.mark.parametrize("vezes,lidos,lacunas", [(1, [1, 2, 3], []),
                                                 (9, [1, 3], ["1 página(s) de produto não abriram"])])
def test_imagem_de_preco_que_nao_baixa_perde_so_aquela_pagina(monkeypatch, vezes, lidos, lacunas):
    """O erro acontece ao LER a página (sprite), fora do antigo try: derrubava a Liga toda."""
    site = _Site(3, ruins=[2], vezes=vezes)

    def parse(html, url, fetcher, **kw):
        p = int(html)
        if site.falhas.get(p):
            site.falhas[p] -= 1
            raise RuntimeError("Sprite inválido")
        return [{"lang": "EN", "price_brl": 10.0, "title": "t", "url": url}]
    monkeypatch.delenv("LIGA_MODE", raising=False)
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: site)
    monkeypatch.setattr(L, "parse_product_page", parse)
    cfg = {"liga": {"categorias": [25], "delay_seconds": 0}}
    assert [x["pcode"] for x in L.fetch_listings(cfg)] == lidos
    assert cfg["_coverage"]["liga"] == lacunas


def test_lacunas_de_busca_olx_ml_amazon():
    assert errors.coverage_gaps(0, 2, 9) == []          # poucas buscas vazias é normal
    assert errors.coverage_gaps(2, 0, 9) == ["2 de 9 buscas falharam"]
    assert "sem nenhum anúncio" in errors.coverage_gaps(0, 9, 9)[0]


# ── entrega: o que sumia em silêncio ────────────────────────────────────────
def _scan(tmp_path, monkeypatch, meta):
    base = {"Fonte": "liga", "URL": "https://liga/x", "Vendedor": "loja#1"}
    rows = [
        {**base, "ID Anúncio": "LIGA-1-1", "SKU": "a", "Produto (canônico)": "Caixa A", "Tipo": "Booster Box",
         "Preço BR (R$)": "60", "Preço US (R$)": "100", "Preço US (US$)": "20", "Margem venda %": "40.00",
         "ROI aquisição %": "66.67", "Confiança do deal": "GREEN"},
        {**base, "ID Anúncio": "LIGA-2-1", "Produto (canônico)": "ETB B | ETB B | PC", "Preço BR (R$)": "50",
         "Confiança do deal": "YELLOW", "Risco principal": "Anúncio casa com 2 SKUs"},
        {**base, "ID Anúncio": "LIGA-3-1", "SKU": "c", "Produto (canônico)": "Caixa C", "Preço BR (R$)": "50",
         "Confiança do deal": "RED", "Motivo de rejeição": "sem_referencia_us"},
        {**base, "ID Anúncio": "LIGA-4-1", "Título (BR)": "Pelúcia", "Preço BR (R$)": "50",
         "Confiança do deal": "RED", "Motivo de rejeição": "sem_match_no_registry"},
    ]
    d = tmp_path / "results" / "unified_20261222_120000"
    d.mkdir(parents=True)
    with (d / "unified_deals.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[lbl for _, lbl in S.CSV_COLUMNS])
        w.writeheader()
        w.writerows(rows)
    (d / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    monkeypatch.setattr(snapshot, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(snapshot, "OUT_DIR", tmp_path / "snaps")
    return d


META = {"classification_reference": "tcg", "fx": 5.05, "fx_source": "manual fallback (5.05); fetch falhou",
        "source_status": [{"source": "liga", "status": "ok", "n_listings": 4,
                           "gaps": ["categoria Latas não abriu"]},
                          {"source": "olx", "status": "blocked", "n_listings": 0}]}


@pytest.mark.parametrize("gerador", [snapshot, snapshot_friendly])
def test_entrega_mostra_ambiguo_sem_referencia_e_avisos(tmp_path, monkeypatch, gerador):
    _scan(tmp_path, monkeypatch, META)
    monkeypatch.setattr(sys, "argv", ["x"])
    gerador.main()
    text = next((tmp_path / "snaps").glob("scan-*.md")).read_text(encoding="utf-8")
    assert "ETB B / ETB B / PC" in text and "Caixa C" in text
    assert "Pelúcia" not in text
    assert "Coleta incompleta" in text and "categoria Latas não abriu" in text and "olx: bloqueada" in text
    assert "cotação do dia não abriu" in text
    assert "40,0%" in text and "66,7%" in text
    if gerador is snapshot:
        assert "1 anúncio(s) sem produto reconhecido" in text
    # nenhuma linha de tabela com coluna a mais por causa de "|" no nome
    blocos = [b.splitlines() for b in text.split("\n\n") if b.startswith("|")]
    assert blocos
    for b in blocos:
        assert {ln.count("|") for ln in b} == {b[0].count("|")}, b


def test_versao_simples_le_so_o_ultimo_scan_e_nao_recomenda_compra(tmp_path, monkeypatch):
    d = _scan(tmp_path, monkeypatch, {"classification_reference": "tcg"})
    velho = d.parent / "20260101_000000"            # CSV por bucket de um scan antigo
    velho.mkdir()
    (velho / "real_opportunities.csv").write_text(
        "Produto (canônico),Preço BR (R$),Margem total %\nCaixa velha,10,900\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x"])
    snapshot_friendly.main()
    text = next((tmp_path / "snaps").glob("*-friendly.md")).read_text(encoding="utf-8")
    assert "Caixa A" in text and "Caixa velha" not in text
    low = text.lower()
    assert "compre agora" not in low and "pode comprar" not in low and "coleta incompleta" not in low


def test_xlsx_ordena_csv_antigo_na_base_da_venda():
    assert build_delivery_xlsx._margin({"Margem total %": "100"}) == pytest.approx(50.0)
    assert build_delivery_xlsx._margin({"Margem venda %": "35"}) == 35.0


def test_orquestrador_grava_status_e_lacunas_por_fonte(tmp_path, monkeypatch):
    from test_ebay_enrichment import _run_orchestrator
    out_dir, _ = _run_orchestrator(tmp_path, monkeypatch, with_ebay=False)
    meta = json.loads((out_dir / "run_meta.json").read_text(encoding="utf-8"))
    assert meta["source_status"] == [{"source": "mock", "status": "ok", "n_listings": 2, "gaps": []}]
