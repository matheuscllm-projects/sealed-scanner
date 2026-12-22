"""Blister (23 SKUs) nunca era buscado no OLX/ML: a chave era 'Blister Pack', tipo que o registry não usa."""
from pathlib import Path

import yaml

import mercadolivre_adapter
import olx_adapter

REG = yaml.safe_load((Path(__file__).resolve().parents[1] / "sku_registry.yaml").read_text(encoding="utf-8"))["skus"]


def test_blister_do_registry_gera_busca_no_olx_e_no_ml():
    assert "blister pokemon ingles" in olx_adapter._derive_queries(REG)
    assert "pokemon-blister-ingles" in mercadolivre_adapter._derive_queries(REG)


def test_chaves_de_busca_existem_no_registry():
    tipos = {s["product_type"] for s in REG}
    assert set(olx_adapter.TYPE_TO_QUERY) <= tipos
    assert set(mercadolivre_adapter.TYPE_TO_QUERY) <= tipos
