"""Coleta degradada do tcgcsv nunca substitui a referência boa (regra inviolável 8).

Caso real possível: o tcgcsv responde 200 com `results: []` (espelho em atualização).
Antes, o arquivo era regravado vazio com data de agora e todo produto virava
RED `sem_referencia_us` sem aviso.
"""
from __future__ import annotations

import json

import pytest
import yaml

import build_us_reference as B


def _setup(tmp_path, monkeypatch, results):
    skus = [{"id": f"s{i}", "name": f"S{i}", "product_type": "Booster Box",
             "tcgplayer_group_id": 1, "tcgplayer_product_id": i} for i in range(1, 5)]
    (tmp_path / "r.yaml").write_text(yaml.safe_dump({"skus": skus}), encoding="utf-8")
    out = tmp_path / "us.json"
    monkeypatch.setattr(B, "fetch_json", lambda url: {"results": results})
    return ["--registry", str(tmp_path / "r.yaml"), "--output", str(out)], out


def _price(pid):
    return {"productId": pid, "subTypeName": "Normal", "marketPrice": 200.0}


@pytest.mark.parametrize("results", [[], [_price(1)]])
def test_resposta_vazia_ou_parcial_preserva_a_referencia_anterior(tmp_path, monkeypatch, results):
    argv, out = _setup(tmp_path, monkeypatch, results)
    antigo = {"captured_at": "2026-12-01T00:00:00Z", "prices": {f"s{i}": 200.0 for i in range(1, 5)}}
    out.write_text(json.dumps(antigo), encoding="utf-8")
    assert B.main(argv) == 1
    assert json.loads(out.read_text(encoding="utf-8")) == antigo


def test_resposta_vazia_sem_arquivo_anterior_nao_cria_referencia_vazia(tmp_path, monkeypatch):
    argv, out = _setup(tmp_path, monkeypatch, [])
    assert B.main(argv) == 1
    assert not out.exists()


def test_resposta_normal_grava(tmp_path, monkeypatch):
    argv, out = _setup(tmp_path, monkeypatch, [_price(i) for i in range(1, 4)])
    out.write_text(json.dumps({"captured_at": "2026-12-01T00:00:00Z",
                               "prices": {f"s{i}": 1.0 for i in range(1, 5)}}), encoding="utf-8")
    assert B.main(argv) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["prices"] == {"s1": 200.0, "s2": 200.0, "s3": 200.0}
