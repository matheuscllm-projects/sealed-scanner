"""r9: palavra que sobra no título sai da mediana (venda) e vai a conferir (compra); neutros conhecidos seguem.
Títulos de exemplo, offline."""
from pathlib import Path

import pytest

import build_ebay_reference as BE
import sealed_arbitrage_scanner as S
from lib import sold_importers as SI

_DATA = S.load_yaml(Path(S.SCRIPT_DIR) / "sku_registry.yaml", "sku_registry.yaml")
SKUS = {s.id: s for s in S.build_registry(_DATA)}

PACK, BOX = "jtg-pack-en", "ssp-booster-box-en"


@pytest.mark.parametrize("sku,titulo", [
    (BOX, "Pokemon Surging Sparks Booster Box 1st Ed"),
    (BOX, "Pokemon Surging Sparks Booster Box JP"),
    (BOX, "Pokemon Surging Sparks Booster Box Asia"),
    (BOX, "Pokemon Surging Sparks Booster Box Unsealed"),
    (BOX, "Pokemon Surging Sparks Booster Box No Shrink"),
    (BOX, "Pokemon Surging Sparks Booster Box Repack"),
    (BOX, "Pokemon Surging Sparks Booster Box Proxy"),
    (BOX, "Pokemon Surging Sparks Booster Box Fan Made"),
    (BOX, "Pokemon Surging Sparks Booster Box Mystery"),
    (BOX, "Pokemon Surging Sparks Booster Box Break"),
    (BOX, "Pokemon Surging Sparks Booster Box Pick Your"),
    (BOX, "Yamato Surging Sparks Booster Box"),
    (PACK, "Pikachu (Journey Together Booster Pack)"),
    (PACK, "Journey Together Booster Pack SV10"),      # número de outra coleção
    (PACK, "24 Journey Together Booster Pack"),
])
def test_palavra_que_sobra_vai_a_conferir_e_nao_conta_como_venda(sku, titulo):
    assert S.title_doubt(titulo, SKUS[sku])
    assert not SI.sold_title_passes_gate(titulo, SKUS[sku])


@pytest.mark.parametrize("sku,titulo", [
    (PACK, "Journey Together Booster Pack"),
    (PACK, "Pokemon Journey Together Booster Pack Factory Sealed Free Shiping"),
    (PACK, "(ING) Booster Avulso - Escarlate e Violeta 9 - Amigos de Jornada"),
    (PACK, "Pokemon SV9 Journey Together Booster Pack"),
    (PACK, "Journey Together Single Booster Pack"),
    (PACK, "Journey Together Loose Booster Pack"),
    (BOX, "Pokemon Surging Sparks Booster Box Factory Shrink"),
    (BOX, "Pokemon Surging Sparks Booster Box Shrink Wrapped"),
    (BOX, "Pokemon SV8 Surging Sparks Booster Box"),
])
def test_titulo_limpo_conta_como_venda(sku, titulo):
    assert SI.sold_title_passes_gate(titulo, SKUS[sku])


@pytest.mark.parametrize("titulo", ["Journey Together Booster Pack Pre-Order",
                                    "Journey Together Booster Pack Pré-Venda"])
def test_pre_venda_nao_e_palavra_que_sobra_na_venda(titulo):
    sku = SKUS[PACK]
    assert not S.extra_words(titulo, sku.id, sku.name, [sku.product_type, *sku.set_terms], sku.set_code)


def test_carta_avulsa_com_nome_da_colecao_lacrada_nao_vale_como_o_produto():
    data = S.load_yaml(Path(S.SCRIPT_DIR) / "sku_registry_onepiece.yaml", "sku_registry_onepiece.yaml")
    sku = next(s for s in S.build_registry(data) if s.id == "pcc-best-selection-vol-4-en")
    titulo = "Yamato (Premium Card Collection -Best Selection Vol. 4-)"
    assert "yamato" in S.title_doubt(titulo, sku)
    assert not SI.sold_title_passes_gate(titulo, sku)


def test_anuncio_ativo_recusado_so_pela_palavra_que_sobra_continua_no_log():
    titulo = "Pokemon Surging Sparks Booster Box Repack"
    assert not BE.title_passes_gate(titulo, SKUS[BOX])
    assert BE.title_passes_gate(titulo, SKUS[BOX], ignore_quantity=True)     # o laço do log usa este par


# Palavra de outro tipo, recipiente, série ou idioma: 3a2d25e dava como neutra em qualquer SKU.
ETB, BUNDLE = "ssp-etb-en", "ssp-bundle-en"
BASES = {BOX: "Surging Sparks Booster Box English", ETB: "Surging Sparks Elite Trainer Box English",
         PACK: "Journey Together Booster Pack English", BUNDLE: "Surging Sparks Booster Bundle English"}
EXTRAS = ["PT", "PT-BR", "Triplo", "Mega", "Blister Duplo", "Blister Triplo", "do Brasil", "Versao"]
TROCAS = ([(sku, f"{base} {extra}") for sku, base in BASES.items() for extra in EXTRAS]
          + [(BOX, f"{BASES[BOX]} Pack"), (ETB, f"{BASES[ETB]} Pack"), (BUNDLE, f"{BASES[BUNDLE]} Box"),
             (BOX, f"{BASES[BOX]} + ETB"), (ETB, f"{BASES[ETB]} + Booster Box"), (PACK, f"{BASES[PACK]} + ETB"),
             (PACK, f"{BASES[PACK]} + Booster Box"), (BUNDLE, f"{BASES[BUNDLE]} + ETB"),
             (BUNDLE, f"{BASES[BUNDLE]} + Booster Box")])
LIMPOS = [(sku, base) for sku, base in BASES.items()] + [
    (BOX, "Caixa de Booster Escarlate e Violeta Fagulhas Impetuosas Inglês lacrada"),
    (BOX, "Surging Sparks Booster Box Factory Shrink Wrapped English"),
    (BOX, "Surging Sparks Booster Box English envio do Brasil"),
    (ETB, "ETB Surging Sparks selado novo inglês"),
    (ETB, "Surging Sparks Elite Trainer Box versão em inglês"),
]


def _compra(sku_id, titulo):
    """A cadeia inteira da compra, com preço que daria GREEN."""
    config = S.load_yaml(Path(S.SCRIPT_DIR) / "config.yaml", "config.yaml")
    row = S.ScanRow(listing_id="1", title_br=titulo, source="liga", seller="", url="", price_brl=500.0)
    return S.classify(row, list(SKUS.values()), {sku_id: 200.0}, config)


@pytest.mark.parametrize("sku,titulo", TROCAS)
def test_palavra_de_outro_produto_nao_passa_na_venda_nem_na_compra(sku, titulo):
    assert not SI.sold_title_passes_gate(titulo, SKUS[sku])
    row = _compra(sku, titulo)
    assert row.deal_confidence != "GREEN", row.sku_id


@pytest.mark.parametrize("sku,titulo", LIMPOS)
def test_palavra_do_proprio_produto_continua_limpa(sku, titulo):
    assert SI.sold_title_passes_gate(titulo, SKUS[sku])
    row = _compra(sku, titulo)
    assert (row.deal_confidence, row.sku_id) == ("GREEN", sku), row.main_risk


@pytest.mark.parametrize("sku,titulo", [("jtg-blister-3pack-yanmega", "Journey Together 3-Pack Blister Yanmega Triplo"),
                                        (BOX, "Surging Sparks Booster Box Display"),
                                        ("ah-poster-lucario", "Caixa Ascended Heroes Coleção Premium Poster Mega Lucario")])
def test_sinonimo_do_tipo_do_proprio_sku(sku, titulo):
    assert SI.sold_title_passes_gate(titulo, SKUS[sku])


@pytest.mark.parametrize("sku,titulo", [(BOX, "Surging Sparks Booster Box 36 Packs"), (BOX, "Surging Sparks Booster Box 36ct"),
                                        (ETB, "Surging Sparks Elite Trainer Box 9 Booster Packs")])
def test_conteudo_que_o_cadastro_conhece_e_limpo(sku, titulo):
    assert SI.sold_title_passes_gate(titulo, SKUS[sku])
    assert _compra(sku, titulo).deal_confidence == "GREEN"


@pytest.mark.parametrize("sku,titulo", [
    (BOX, "Surging Sparks Booster Box 18 Packs"), (BOX, "Surging Sparks Booster Box 18/36 Packs"),
    (BOX, "2x Surging Sparks Booster Box 36 Packs"), (BOX, "Lot of 2 Surging Sparks Booster Box 36 Packs"),
    ("pre-booster-bundle-en", "Prismatic Evolutions Booster Bundle 36 Packs"),
    ("blk-elite-trainer-box", "Black Bolt Elite Trainer Box 1 Pack"),     # cadastro diz 1: não é dado
    (PACK, "Journey Together Booster Pack 36 Packs")])                      # sem pack_count no cadastro
def test_conteudo_diferente_ou_desconhecido_fica_em_duvida(sku, titulo):
    assert not SI.sold_title_passes_gate(titulo, SKUS[sku])
    assert _compra(sku, titulo).deal_confidence != "GREEN"


@pytest.mark.parametrize("sku,titulo", [
    ("ah-pack-en", "Ascended Heroes Booster Pack (2)"),        # "2" não é neutro por causa de "megaevolução 2.5"
    (BOX, "Lot of 10 Surging Sparks Booster Box"), (BOX, "Set of 5 Surging Sparks Booster Box"),
    (BOX, "2x Surging Sparks Booster Box")])
def test_lote_com_quantidade_escrita_fica_fora_da_referencia(sku, titulo):
    assert not SI.sold_title_passes_gate(titulo, SKUS[sku])
    assert not BE.title_passes_gate(titulo, SKUS[sku])


def test_quantidade_no_sku_de_case_tambem_fica_fora_da_referencia():
    data = S.load_yaml(Path(S.SCRIPT_DIR) / "sku_registry_onepiece.yaml", "sku_registry_onepiece.yaml")
    sku = next(s for s in S.build_registry(data) if s.id == "prb02-booster-box-case-en")
    base = "Premium Booster Vol. 2 - Booster Box Case"
    assert SI.sold_title_passes_gate(base, sku)
    assert not SI.sold_title_passes_gate(f"{base} (2)", sku)       # o "2" de "Vol. 2" não o torna neutro
    assert not BE.title_passes_gate(f"{base} (2)", sku)


def _linha_com_vendas(tmp_path, n):
    from tests.test_sold_classification import _config, _run, _sold, _write, _now_iso, SKU
    _write(tmp_path, sold=_sold(200.0, n), ebay={"captured_at": _now_iso(), "entries": {SKU: {
        "usd": 190.0, "status": "ok", "url": "https://www.ebay.com/itm/222222222222"}}},
        us={"captured_at": _now_iso(), "prices": {SKU: 300.0}})
    cfg = _config()
    cfg["sold_reference"]["min_sales_for_green"] = 5
    row, _ = _run(tmp_path, price=500.0, cfg=cfg)
    S.blank_doubts([row])
    return row


@pytest.mark.parametrize("n", [1, 2])
def test_uma_ou_duas_vendas_saem_sem_referencia_nas_quatro_saidas(tmp_path, monkeypatch, n):
    from tests import test_r8_2026_12_24 as R8
    from tests.test_sold_classification import _config
    monkeypatch.setattr(R8, "_op", lambda *a: _config())                        # colunas do modo ebay_sold
    row = _linha_com_vendas(tmp_path, n)
    motivo = f"sem referência: só {n} venda(s)"
    assert (row.us_price_usd, row.us_price_brl, row.total_margin_pct, row.roi_pct, row.gross_profit_brl) == (None,) * 5
    assert (S.output_bucket(row), row.doubt_kind, row.sold_url) == (
        "review_required", motivo, "https://www.ebay.com/itm/111111111111")      # nem o anúncio ativo entra no lugar
    _csv, xlsx, _md, simples = R8._saidas(tmp_path, monkeypatch, row)
    SNAP = R8.SNAP
    linhas = SNAP.collect_rows_unified(tmp_path / "unified_x", include_unpriced=True)
    assert len(linhas) == 1                                                        # não some
    md = "\n".join(SNAP.doubt_lines(linhas, sold_mode=True))
    for saida in (xlsx, md, simples):
        assert motivo in saida
    assert "itm/111111111111" in md and "itm/111111111111" in xlsx


def test_tres_vendas_mostram_a_margem_e_ficam_fora_das_aprovadas(tmp_path):
    row = _linha_com_vendas(tmp_path, 3)
    assert (row.us_price_usd, row.total_margin_pct) == (200.0, 0.5)
    assert (row.deal_confidence, row.reject_reason, row.doubt_kind) == ("RED", "poucas_vendas", "")


@pytest.mark.parametrize("preco", [500.0, 990.0])      # daria GREEN e régua
@pytest.mark.parametrize("comum,variante,titulo", [
    (PACK, "jtg-blister-1pack", "Journey Together Booster Pack English"),
    ("tef-etb-en", "tef-etb-ww-en", "Temporal Forces Elite Trainer Box English")])
def test_produto_comum_com_versao_mais_barata_vai_a_conferir(comum, variante, titulo, preco):
    config = S.load_yaml(Path(S.SCRIPT_DIR) / "config.yaml", "config.yaml")
    row = S.ScanRow(listing_id="1", title_br=titulo, source="liga", seller="", url="", price_brl=preco)
    S.classify(row, list(SKUS.values()), {comum: 200.0, variante: 100.0}, config)
    assert (row.sku_id, S.output_bucket(row), row.doubt_kind) == (
        comum, "review_required", "versão mais barata do mesmo produto"), row.main_risk


def test_versao_mais_cara_nao_tira_o_produto_comum():
    config = S.load_yaml(Path(S.SCRIPT_DIR) / "config.yaml", "config.yaml")
    row = S.ScanRow(listing_id="1", title_br="Journey Together Elite Trainer Box English", source="liga", seller="",
                    url="", price_brl=500.0)
    S.classify(row, list(SKUS.values()), {"jtg-etb-en": 200.0, "jtg-etb-pc-en": 300.0}, config)
    assert row.deal_confidence == "GREEN", row.main_risk
