"""Alarme de lançamento novo: coleção com lacrado no TCGplayer e sem SKU no registry."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import yaml

import build_us_reference as B
from lib import new_sets as N
from scripts import snapshot_friendly
from tests.test_snapshot_sold import META_SOLD, _row, _run

NOW = datetime.now(timezone.utc)


def _day(delta):
    return (NOW + timedelta(days=delta)).strftime("%Y-%m-%dT00:00:00")


GROUPS = [
    {"groupId": 1, "name": "ME05: Pitch Black", "publishedOn": _day(-150)},         # no registry
    {"groupId": 2, "name": "ME06: Delta Reign", "publishedOn": _day(-60)},          # falta
    {"groupId": 3, "name": "ME07: Futuro", "publishedOn": _day(30)},                # falta, por sair
    {"groupId": 4, "name": "ME: Mega Evolution Promo", "publishedOn": _day(-40)},   # só carta
    {"groupId": 5, "name": "Base Set", "publishedOn": "1999-01-09T00:00:00"},       # antigo
    {"groupId": 6, "name": "Starter Deck 40", "publishedOn": _day(-10)},            # tipo fora do escopo
]
CARD = {"name": "Mega Gengar ex Box Topper", "extendedData": [{"name": "Number", "value": "1/100"}]}
SEALED = [{"name": "Delta Reign Booster Box", "extendedData": []}, {"name": "Delta Reign Booster Bundle"},
          {"name": "Code Card - Delta Reign Booster Pack"}, CARD]
PRODUCTS = {"2": SEALED, "3": SEALED, "4": [CARD], "6": [{"name": "Starter Deck 40 Display"}]}
CONFIG = {"scope": {"exclude": ["Starter Deck"]}}
SKUS = [{"id": "x", "tcgplayer_group_id": 1}]


def _fetch(url):
    if url.endswith("/groups"):
        return {"results": GROUPS}
    return {"results": PRODUCTS[url.split("/")[-2]]}


def test_avisa_so_colecao_recente_com_lacrado_e_fora_do_registry(tmp_path, capsys):
    found = N.refresh("pokemon", 3, SKUS, CONFIG, tmp_path, _fetch)
    assert [(s["name"], s["n_sealed"]) for s in found] == [("ME07: Futuro", 2), ("ME06: Delta Reign", 2)]
    assert N.load(tmp_path, "pokemon")["sets"] == found
    out = capsys.readouterr().out
    assert "Delta Reign (saiu em" in out and "Futuro (sai em" in out


def test_colecao_calada_no_config_nao_avisa(tmp_path):
    config = {**CONFIG, "references": {"ignored_new_sets": [2]}}
    assert [s["group_id"] for s in N.refresh("pokemon", 3, SKUS, config, tmp_path, _fetch)] == ["3"]


def test_produtos_fora_do_ar_avisa_mesmo_assim(tmp_path):
    def fetch(url):
        if url.endswith("/products"):
            raise OSError("fora do ar")
        return {"results": GROUPS[:2]}
    found = N.refresh("pokemon", 3, SKUS, CONFIG, tmp_path, fetch)
    assert [(s["group_id"], s["n_sealed"]) for s in found] == [("2", None)]


def test_consulta_que_falha_preserva_o_resultado_anterior_e_nao_derruba(tmp_path):
    N.refresh("pokemon", 3, SKUS, CONFIG, tmp_path, _fetch)
    before = N.load(tmp_path, "pokemon")

    def broken(url):
        raise OSError("fora do ar")
    for fetch in (broken, lambda url: {"results": []}, lambda url: {}):
        assert N.refresh("pokemon", 3, SKUS, CONFIG, tmp_path, fetch) is None
    assert N.load(tmp_path, "pokemon") == before


def test_build_us_reference_confere_lancamento_junto(tmp_path, monkeypatch):
    skus = [{"id": "s1", "name": "S1", "product_type": "Booster Box",
             "tcgplayer_group_id": 1, "tcgplayer_product_id": 1}]
    (tmp_path / "r.yaml").write_text(yaml.safe_dump({"skus": skus}), encoding="utf-8")
    price = {"productId": 1, "subTypeName": "Normal", "marketPrice": 200.0}
    monkeypatch.setattr(B, "fetch_json",
                        lambda url: {"results": [price]} if url.endswith("/prices") else _fetch(url))
    assert B.main(["--registry", str(tmp_path / "r.yaml"), "--output", str(tmp_path / "us.json")]) == 0
    names = [s["name"] for s in N.load(tmp_path, "pokemon")["sets"]]
    assert "ME06: Delta Reign" in names


def _meta(days_ago=0, sets=()):
    checked = (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"new_sets": {"checked_at": checked, "sets": list(sets)}}


DELTA = {"group_id": "2", "name": "ME06: Delta Reign", "published_on": "2026-09-18", "n_sealed": 14}


def test_aviso_aparece_nas_duas_entregas(tmp_path, monkeypatch):
    aviso = "ME06: Delta Reign (saiu em 18/09/2026, 14 produto(s) lacrado(s))"
    meta = {**META_SOLD, **_meta(sets=[DELTA])}
    assert aviso in snapshot_friendly.render([], meta, "unified_1", "hoje")
    assert aviso in _run(tmp_path, monkeypatch, [_row()], meta)


def test_sem_novidade_e_run_antigo_nao_mostram_nada():
    assert N.notes(_meta()) == []
    assert N.notes({}) == []


def test_conferencia_velha_ou_inexistente_e_dita():
    assert "há 30 dias" in N.notes(_meta(days_ago=30))[0]
    assert "não conferidos" in N.notes({"new_sets": {}})[0]
