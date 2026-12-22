"""Revisão 2026-12-22: o que a coleta não viu aparece na entrega (nunca "0 ofertas" mudo)."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import liga_adapter as L  # noqa: E402
import snapshot  # noqa: E402

PREFIXO = "(ING)"


def _cat(pcodes):
    return "".join(f'<a href="/?view=prod/view&amp;pcode={p}&amp;prod={PREFIXO}%20Blister%20{p}">x</a>'
                   for p in pcodes).encode()


class _Fetcher:
    """pages = {(categ, página): [pcodes] | Exception}; produto em `ruins` levanta."""

    def __init__(self, pages, ruins=()):
        self.pages, self.ruins, self.produtos = pages, set(ruins), []

    def get(self, url, **kw):
        if "prod/view" in url:
            p = int(url.split("pcode=")[1].split("&")[0])
            if p in self.ruins:
                raise TimeoutError("x")
            self.produtos.append(p)
            return b"<html><title>(ING) Blister</title></html>"
        categ = int(url.split("categ%3D")[1].split("+")[0])
        got = self.pages.get((categ, int(url.split("&page=")[1]) if "&page=" in url else 1), [])
        if isinstance(got, Exception):
            raise got
        return _cat(got)

    def close(self):
        pass


def _run(monkeypatch, fake, **liga):
    monkeypatch.delenv("LIGA_MODE", raising=False)
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: fake)
    cfg = {"liga": {"categorias": [25], "max_products_per_category": 50, "delay_seconds": 0,
                    "keep_languages": ["EN"], **liga}}
    L.fetch_listings(cfg)
    return "; ".join(cfg["_coverage"]["liga"])


def test_pagina_2_que_falha_nao_joga_fora_a_pagina_1(monkeypatch):
    fake = _Fetcher({(25, 1): [1, 2], (25, 2): TimeoutError("cf")})
    note = _run(monkeypatch, fake)
    assert fake.produtos == [1, 2]
    assert "página 2" in note


def test_coleta_completa_nao_avisa(monkeypatch):
    fake = _Fetcher({(25, 1): [1, 2], (25, 2): [3]})
    assert _run(monkeypatch, fake) == "" and fake.produtos == [1, 2, 3]


def test_lacunas_sao_contadas_e_nao_vazam_para_a_proxima_coleta(monkeypatch):
    fake = _Fetcher({(25, 1): TimeoutError("cf"), (27, 1): [], (10, 1): [1, 2, 3]}, ruins=[2])
    note = _run(monkeypatch, fake, categorias=[25, 27, 10], max_products_per_category=2)
    assert "não abriu" in note and "veio vazia" in note
    assert "1 página(s) de produto" in note and "1 produto(s) de" in note
    assert _run(monkeypatch, _Fetcher({(25, 1): [9]})) == ""


def test_teto_de_paginas_batido_avisa(monkeypatch):
    fake = _Fetcher({(25, n): [n] for n in range(1, 9)})
    assert "mais de 3 páginas" in _run(monkeypatch, fake, max_category_pages=3)


def test_produto_so_com_oferta_de_outro_idioma_avisa(monkeypatch):
    monkeypatch.setattr(L, "parse_product_page", lambda *a, **k: [
        {"lang": "PT-BR", "price_brl": 10.0, "title": "t", "url": "u"}])
    assert "só com oferta de outro idioma" in _run(monkeypatch, _Fetcher({(25, 1): [1]}))


@pytest.mark.parametrize("st,avisa", [
    ({"source": "liga", "status": "ok", "n_listings": 9, "gaps": []}, False),
    ({"source": "liga", "status": "ok", "n_listings": 9, "gaps": ["4 página(s) de produto não abriram"]}, True),
    ({"source": "liga", "status": "ok", "n_listings": 0}, True),
    ({"source": "liga", "status": "blocked", "n_listings": 0}, True),
    ({"source": "liga", "status": "failed", "n_listings": 0}, True)])
def test_lacuna_da_fonte_chega_a_entrega(st, avisa):
    assert bool(snapshot.coverage_gaps({"source_status": [st]})) is avisa
