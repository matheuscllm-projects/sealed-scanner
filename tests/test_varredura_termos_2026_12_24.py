"""Varredura (24/12/2026): cada termo de idioma, quantidade, condição e versão, sozinho ao lado de um título
limpo e barato, não sai aprovado. O significado de cada termo está escrito aqui, à mão. Preços inventados."""
import pathlib

import pytest

import sealed_arbitrage_scanner as S
from lib.readings import note_duplicate

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = S.load_yaml(ROOT / "config.yaml", "config.yaml")
REGISTRY = S.build_registry(S.load_yaml(ROOT / "sku_registry.yaml", "sku_registry.yaml"))
BASES = ("Pokemon Surging Sparks Booster Box", "Pokemon Surging Sparks Elite Trainer Box")
TERMS = """japones|japonês|japonesa|japanese|coreano|korean|chines|chinês|chinese|português|portugues|pt-br|pt br
|em pt|copag|espanhol|spanish|alemão|german|deutsch|francês|french|italiano|italian|thai|tailandês|indonesio|jp|jap|jpn
|kor|lote|kit|combo|2x|x2|3 unidades|2un|dupla|par|dois|duas|metade|meia|meio|1/2|½|half|fração|case|acrílico
|aberto|aberta|usado|usada|seminovo|incompleto|vazio|vazia|só a caixa|apenas a caixa|sem lacre|sem cartas|sem pacotes
|sem boosters|avariado|amassado|amassada|danificado|rasgado|furado|com defeito|replica|réplica|falso|fake|proxy
|custom|personalizado|reembalado|relacrado|pre venda|pré-venda|preorder|encomenda|sob encomenda|reserva
|1a edição|1st edition|shadowless|exclusivo|pokemon center|costco|sam's club|mini|display|avulso|unidade avulsa
|1 pacote|booster avulso|sorteio|rifa|aluguel""".replace("\n", "").split("|")


def _row(title):
    us = {sku.id: 1000.0 for sku in REGISTRY}
    row = S.ScanRow(listing_id="LIGA-1", title_br=title, source="liga", seller="s", url="https://x.example/1",
                    price_brl=500.0 * CONFIG["currency"]["usd_brl"], qty_avail=1)
    return S.classify(row, REGISTRY, us, CONFIG)


@pytest.mark.parametrize("base", BASES)
def test_titulo_limpo_sai_aprovado(base):
    assert _row(base).bucket == "real_opportunities"


# Ficam aprovados de propósito: "promo" (a ETB traz carta promo), "troca" ("aceito troca") e "display"
# ao lado de caixa de boosters (é o nome da própria caixa).
def test_nenhum_termo_sai_aprovado():
    passou = [f"{base} + {t}" for base in BASES for t in TERMS if not (t == "display" and "Booster Box" in base)
              for title in (f"{base} {t}",) if _row(title).bucket == "real_opportunities"]
    assert not passou, passou


@pytest.mark.parametrize("ordem", [1, -1])
def test_duas_leituras_diferentes_do_mesmo_anuncio_vao_a_conferir(ordem):
    fx = CONFIG["currency"]["usd_brl"]
    leituras = [{"title": BASES[0], "price_brl": 500.0 * fx}, {"title": BASES[0], "price_brl": 900.0 * fx}][::ordem]
    note_duplicate(leituras[0], leituras[1])
    row = _row(BASES[0])
    row.price_brl, row.readings_differ = leituras[0]["price_brl"], leituras[0]["readings_differ"]
    S.blank_doubts([row])
    assert (S.output_bucket(row), row.total_margin_pct) == ("review_required", None)


def test_leituras_iguais_nao_marcam():
    a = {"title": BASES[0], "price_brl": 1.0}
    note_duplicate(a, dict(a))
    assert "readings_differ" not in a
