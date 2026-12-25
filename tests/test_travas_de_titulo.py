"""Travas de título: anúncio que casa o produto certo mas não é ele inteiro, novo e original."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import sealed_arbitrage_scanner as S

ROOT = Path(__file__).resolve().parents[1]
CONFIG = {
    "currency": {"usd_brl": 5.0},
    "filters": {"min_brazil_price_brl": 0},
    "deal_criteria": {"min_total_margin_pct": 0.30, "review_above_margin_pct": 0.6667},
    "scope": {"confirm_english_sources": ["olx"]},
}
BOX = "Booster Box Surging Sparks English"
ETB = "Elite Trainer Box Surging Sparks Inglês Lacrada"


def _registry(name):
    return S.build_registry(yaml.safe_load((ROOT / name).read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def pokemon():
    return _registry("sku_registry.yaml")


@pytest.fixture(scope="module")
def onepiece():
    return _registry("sku_registry_onepiece.yaml")


def _classify(title, registry, source="olx"):
    """Preço com 50% de margem: título limpo = GREEN."""
    row = S.ScanRow(listing_id="1", title_br=title, source=source, seller="", url="", price_brl=500.0)
    return S.classify(row, registry, {s.id: 200.0 for s in registry}, CONFIG)


@pytest.mark.parametrize("title,reason", [
    (f"Meia caixa {BOX}", "parte_do_produto"),
    ("Meia Booster Box Surging Sparks English", "parte_do_produto"),
    ("Half Booster Box Surging Sparks English", "parte_do_produto"),
    ("Metade de uma Booster Box Surging Sparks English", "parte_do_produto"),
    ("1/2 Booster Box Surging Sparks English", "parte_do_produto"),
    (f"{BOX} relacrada", "relacrado_ou_replica"),
    (f"{BOX} Re-sealed", "relacrado_ou_replica"),
    (f"{BOX} réplica", "relacrado_ou_replica"),
    (f"{BOX} não original", "relacrado_ou_replica"),
])
def test_nao_e_o_produto_vira_red_com_motivo(pokemon, title, reason):
    row = _classify(title, pokemon)
    assert (row.deal_confidence, row.reject_reason, row.sku_id) == ("RED", reason, "")
    assert row.main_risk


@pytest.mark.parametrize("title,word", [
    (f"{BOX} pré-venda", "pré-venda"),
    (f"Pré venda {ETB}", "pré-venda"),
    (f"{BOX} pre-order", "pré-venda"),
    (f"{BOX} sob encomenda", "encomenda"),
    (f"{BOX} caixa amassada", "amassada"),
    (f"{ETB} com avarias", "defeito"),
    (f"Case {BOX}", "case"),
    (f"Kit 2 {ETB}", "kit"),
    (f"2x {ETB}", "lote"),
    (f"{ETB} 3 unidades", "lote"),
    ("Surging Sparks Booster Pack English (x6 packs)", "lote"),
    (f"{BOX} com 18 boosters", "18 pacotes"),
])
def test_titulo_com_duvida_vira_amarelo_com_o_motivo(pokemon, title, word):
    row = _classify(title, pokemon)
    assert (row.deal_confidence, row.bucket) == ("YELLOW", "review_required")
    assert word in row.main_risk


@pytest.mark.parametrize("title", [
    BOX, ETB,
    f"{BOX} sem amassados",
    f"{BOX} não amassada, sem nenhum defeito",
    f"{BOX} original, não é réplica",
    f"{BOX} nunca relacrada",
    f"{BOX} em 3x sem juros",
    f"{BOX} 5 unidades disponíveis",
])
def test_titulo_limpo_continua_verde(pokemon, title):
    row = _classify(title, pokemon)
    assert row.deal_confidence == "GREEN", row.main_risk


@pytest.mark.parametrize("title", [f"{BOX} 36 boosters", f"{ETB} 9 boosters",
                                   "Pokemon TCG Prismatic Evolutions Booster Bundle English (x6 Packs)"])
def test_quantidade_no_titulo_vai_a_conferir(pokemon, title):
    """r9: número que o nome do produto não traz é dúvida, mesmo sendo o conteúdo da caixa."""
    assert _classify(title, pokemon).deal_confidence == "YELLOW"


def test_kit_de_pre_lancamento_e_produto_nao_pre_venda(pokemon):
    row = _classify("(ING) Desafio Estratégico - Megaevolução 4 - Caos Ascendente (Kit Pré-Lançamento) (English)",
                    pokemon, source="liga")
    assert (row.deal_confidence, row.sku_id) == ("GREEN", "chaos-rising-build-battle")


def test_case_que_e_o_proprio_produto_continua_verde(onepiece):
    row = _classify("The Time of Battle Booster Box Case", onepiece, source="liga")
    assert (row.deal_confidence, row.sku_id) == ("GREEN", "op16-booster-box-case-en")


@pytest.mark.parametrize("title", ["The Time of Battle Booster Box com case acrílico",
                                   "Case acrílico The Time of Battle Booster Box"])
def test_caixa_com_protetor_de_acrilico_nao_sai_verde(onepiece, title):
    assert _classify(title, onepiece, source="liga").deal_confidence != "GREEN"


def test_nenhum_produto_do_cadastro_dispara_a_propria_trava(pokemon, onepiece):
    for sku in [*pokemon, *onepiece]:
        assert S.fake_or_partial(sku.name) is None, sku.id
        assert S.title_doubt(sku.name, sku) is None, sku.id


def test_duas_duvidas_aparecem_juntas(pokemon):
    row = _classify("Booster Box Surging Sparks pré-venda", pokemon)
    assert "pré-venda" in row.main_risk and "Copag" in row.main_risk
    assert "idioma" in row.recommended_action


def test_trava_nao_ressuscita_oferta_sem_margem(pokemon):
    row = S.ScanRow(listing_id="1", title_br=f"{BOX} pré-venda", source="olx", seller="", url="", price_brl=990.0)
    row = S.classify(row, pokemon, {s.id: 200.0 for s in pokemon}, CONFIG)
    assert (row.deal_confidence, row.reject_reason) == ("RED", "margem_total_abaixo_do_minimo")
