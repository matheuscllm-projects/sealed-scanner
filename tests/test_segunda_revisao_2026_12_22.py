"""Segunda revisão de 2026-12-22: idioma sem prova, carta avulsa, caixa com N e lacunas da Liga."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]
import build_ebay_reference as BE  # noqa: E402
import liga_adapter as L  # noqa: E402
import sealed_arbitrage_scanner as S  # noqa: E402
import snapshot  # noqa: E402
import snapshot_friendly  # noqa: E402
from lib import sold_importers as SI  # noqa: E402
from test_revisao_2026_12_22 import MAPA, _cls, _price  # noqa: E402

REG = S.build_registry(yaml.safe_load((ROOT / "sku_registry.yaml").read_text(encoding="utf-8")))
FOREIGN = SI.build_foreign_signals(REG)
CFG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
CFG["currency"]["usd_brl"] = 5.0


def _classify(title, source, price=650.0):
    row = S.ScanRow(listing_id="x", title_br=title, source=source, seller="v", url="u", price_brl=price)
    return S.classify(row, REG, {"ssp-booster-box-en": 280.0}, CFG)


# ── idioma ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("source", ["olx", "mercadolivre", "amazon"])
@pytest.mark.parametrize("title,cor", [
    ("Booster Box Pokémon Fagulhas Impetuosas Lacrado", "YELLOW"),      # pode ser a Copag
    ("Booster Box Pokémon Surging Sparks Lacrada BR", "YELLOW"),
    ("Booster Box Pokémon Surging Sparks Inglês Lacrado", "GREEN"),
    ("Booster Box Pokémon Surging Sparks (EN)", "GREEN"),
    ("Booster Box Surging Sparks JP Lacrado", "RED"),
    ("Booster Box Surging Sparks KOR", "RED"),
    ("Booster Box Surging Sparks Tailandês", "RED"),
])
def test_marketplace_brasileiro_so_da_green_com_ingles_no_titulo(source, title, cor):
    row = _classify(title, source)
    assert row.deal_confidence == cor, row.main_risk
    if cor == "YELLOW":
        assert row.bucket == "review_required" and "inglês" in row.main_risk
        assert row.total_margin_pct == pytest.approx(0.5357, abs=1e-4)


def test_sem_prova_de_ingles_nao_promove_oferta_ruim():
    assert _classify("Booster Box Fagulhas Impetuosas", "olx", 1300.0).deal_confidence == "RED"


def test_liga_ja_filtra_idioma_e_nao_precisa_da_prova():
    assert _classify("Booster Box Surging Sparks", "liga").deal_confidence == "GREEN"


def test_nenhum_sku_usa_as_siglas_de_idioma_que_barram_o_match():
    for arq in ("sku_registry.yaml", "sku_registry_onepiece.yaml"):
        for k in S.build_registry(yaml.safe_load((ROOT / arq).read_text(encoding="utf-8"))):
            toks = set(" ".join(S.normalize(t) for t in [k.name, *k.set_terms, *k.type_terms]).split())
            assert not toks & set(S.NON_EN_CODE_TOKENS), k.id


def test_motivo_do_corte_nao_diz_30_abaixo_de_30():
    row = _classify("Booster Box Surging Sparks", "liga", 980.07)
    assert row.deal_confidence == "RED" and "29.995%" in row.main_risk


# ── eBay: carta tirada da caixa e caixa com N unidades ──────────────────────
def _sold(title):
    return SI.match_records_to_skus([{"title": title}], REG)[0]["match_status"]


def _bin(title):
    return [k.id for k in REG if BE.title_passes_gate(title, k, FOREIGN[k.id]["terms"])]


@pytest.mark.parametrize("title", [
    "Hop's Snorlax 117/159 Journey Together Build & Battle Box Stamped Promo",
    "Magneton 159/191 Surging Sparks Elite Trainer Box Promo Stamped",
    "Prismatic Evolutions Binder Collection - Binder only",
    "Pokemon Mega Latias ex Box Jumbo Card Only",
    "Journey Together Build & Battle 40 Card Evolution Pack Only",
])
def test_carta_ou_fichario_avulso_nao_e_venda_da_caixa(title):
    assert _sold(title) != "ok" and _bin(title) == []


@pytest.mark.parametrize("title", [
    "Pokemon TCG Journey Together Build & Battle Box Sealed Promo Inside",
    "Pokemon Surging Sparks Elite Trainer Box Factory Sealed Promo Card Inside",
])
def test_caixa_fechada_que_cita_a_promo_continua_valendo(title):
    assert _sold(title) == "ok"


@pytest.mark.parametrize("title", [
    "Pokemon Surging Sparks Elite Trainer Box Factory Sealed w/ Magneton Promo",   # o cadastro não diz qual é a promo
    "Pokemon Surging Sparks Elite Trainer Box Factory Sealed Charizard Promo Inside",
    "Pokemon Surging Sparks Booster Box Factory Sealed Promo Inside",              # caixa de booster não vem com promo
])
def test_promo_com_nome_ou_em_outro_produto_fica_fora(title):
    assert _sold(title) != "ok" and _bin(title) == []


@pytest.mark.parametrize("title", [
    "Pokemon Chaos Rising Sleeved Booster Packs 24ct Box", "Chaos Rising 24 Sleeved Booster Packs",
    "Chaos Rising Sleeved Booster Pack Box of 24", "Trick or Trade 2023 Mini Booster Pack Bag 50",
    "Journey Together Build & Battle Box Sealed 10 Box Carton",
])
def test_caixa_com_n_unidades_nao_conta_como_uma(title):
    assert SI.detect_lot(title) == (True, None) and _bin(title) == []


@pytest.mark.parametrize("title", [
    "Pokemon Surging Sparks Booster Box 36ct Sealed", "Surging Sparks Booster Box of 36 Booster Packs",
    "Surging Sparks Elite Trainer Box 9 Booster Packs", "Surging Sparks Booster Bundle 6 Booster Packs",
    "Pokemon Chaos Rising Sleeved Booster Pack",
])
def test_contagem_que_descreve_o_conteudo_nao_e_lote(title):
    assert SI.detect_lot(title) == (False, None)


# ── Liga ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,valor", [
    ("1x299,90", 1299.90),       # milhar desenhado de outro jeito, não dígito perdido
    ("x299,90", None), ("1x99,90", None), ("12x9,90", None)])
def test_separador_de_milhar_desconhecido_nao_derruba_preco_alto(texto, valor):
    assert L._decode_price_block(_price(_cls(texto)), MAPA) == valor


class _Site:
    def __init__(self, pages, product=b"<html><title>(ING) Blister</title></html>"):
        self.pages, self.product, self.n_prod = pages, product, 0

    def get(self, url, **kw):
        if "prod/view" in url:
            self.n_prod += 1
            return self.product
        n = int(url.split("&page=")[1]) if "&page=" in url else 1
        return "".join(f'<a href="/?view=prod/view&amp;pcode={p}&amp;prod=(ING)%20Blister%20{p}">x</a>'
                       for p in self.pages.get(n, [])).encode()

    def close(self):
        pass


def _run(monkeypatch, site):
    monkeypatch.delenv("LIGA_MODE", raising=False)
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: site)
    cfg = {"liga": {"categorias": [25], "delay_seconds": 0, "max_products_per_category": 200}}
    return L.fetch_listings(cfg), "; ".join(cfg["_coverage"]["liga"])


def test_pagina_vazia_depois_de_uma_cheia_avisa(monkeypatch):
    assert "página 2 veio vazia" in _run(monkeypatch, _Site({1: range(1, 55)}))[1]
    assert _run(monkeypatch, _Site({1: range(1, 20)}))[1] == ""        # página curta: fim normal


def test_pagina_de_produto_bloqueada_tenta_de_novo_e_avisa(monkeypatch):
    site = _Site({1: [1]}, b"<html><title>Just a moment...</title></html>")
    assert "1 página(s) de produto não abriram" in _run(monkeypatch, site)[1]
    assert site.n_prod == 2


def test_preco_ilegivel_entra_no_aviso(monkeypatch):
    loja = b'<div class="store"><div class="new-price"></div></div>'
    site = _Site({1: [1]}, b"<html><title>(ING) Blister</title>" + loja * 3 + b"</html>")
    assert "3 oferta(s) com preço ilegível" in _run(monkeypatch, site)[1]


def test_rotulo_de_idioma_desconhecido_fica_e_avisa(monkeypatch, capsys):
    monkeypatch.setattr(L, "parse_product_page", lambda *a, **k: [
        {"lang": x, "price_brl": 1.0, "title": "t", "url": "u"} for x in ("EN", "English", "PT-BR", "")])
    out, _ = _run(monkeypatch, _Site({1: [1]}))
    assert [x["lang"] for x in out] == ["EN", "English", ""]
    assert "idioma desconhecido ['English']" in capsys.readouterr().out


# ── entrega ─────────────────────────────────────────────────────────────────
def test_oferta_reprovada_nao_aparece_como_aprovada():
    def r(preco, bucket, margem, loja):
        return {"SKU": "a", "Produto (canônico)": "Caixa A", "Preço BR (R$)": preco, "Preço US (R$)": "1400",
                "Vendedor": loja, "Fonte": "liga", "URL": "https://liga/x", "_bucket": bucket, "_total": margem}
    g = snapshot.group_products([r("60", "rejected", 95.7, "loja_anomala"), r("0", "rejected", 0.0, "loja_zero"),
                                 r("700", "real_opportunities", 50.0, "loja_boa")])[0]
    text = "\n".join(snapshot_friendly.product_block(g, 1))
    assert "loja_boa" in text and "loja_anomala" not in text and "loja_zero" not in text
    assert "Mais 2 oferta(s)" in text


def test_link_que_nao_e_http_vira_texto():
    assert snapshot.md_link("oferta", "javascript:alert(1)") == "oferta"
