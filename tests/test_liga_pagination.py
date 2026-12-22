"""Porte do ptbr-sealed-scanner (2026-12-22). Gap real 2026-10-19: a listagem de categoria da Liga é PAGINADA por `&page=N`
(≈54 produtos por página). O scroll infinito não carrega a página 2, então o
"(PT-BR) Blister Unitário - Megaevolução 2 - Fogo Fantasmagórico" (visível pelo
operador na Liga) nunca entrou em sondagem nem em scan. `list_category_products`
percorre as páginas até uma página não trazer pcode novo (ou vir vazia)."""
import liga_adapter as L


def _cat_html(pcodes):
    links = "".join(
        f'<a href="/?view=prod/view&amp;pcode={p}&amp;prod=(ING)%20Blister%20Unit%C3%A1rio%20-%20Set%20{p}">x</a>'
        for p in pcodes
    )
    return f"<html>{links}</html>".encode("utf-8")


class _PagedFetcher:
    def __init__(self, pages):
        self.pages = pages          # {page_n: [pcodes]}
        self.urls = []

    def get(self, url, **kw):
        self.urls.append(url)
        if "prod/view" in url:
            return b"<html><title>(ING) Blister</title></html>"
        n = 1
        if "&page=" in url:
            n = int(url.rsplit("&page=", 1)[1])
        return _cat_html(self.pages.get(n, []))

    def close(self):
        pass


def test_category_url_page_2_appends_page_param():
    assert L._category_url(25) + "&page=2" == L._category_url(25, page=2)
    assert "&page=" not in L._category_url(25, page=1)


def test_list_category_products_percorre_paginas_ate_nao_haver_novo():
    fake = _PagedFetcher({1: [1, 2, 3], 2: [3, 4, 5], 3: [5]})   # pág. 3 só repete → para
    out = L.list_category_products(fake, 25, max_pages=10)
    assert [p["pcode"] for p in out] == [1, 2, 3, 4, 5]
    assert len(fake.urls) == 3
    assert fake.urls[0] == L._category_url(25)
    assert fake.urls[1].endswith("&page=2")


def test_list_category_products_para_em_pagina_vazia():
    fake = _PagedFetcher({1: [1, 2]})
    out = L.list_category_products(fake, 25, max_pages=10)
    assert [p["pcode"] for p in out] == [1, 2]
    assert len(fake.urls) == 2          # pág. 2 vazia encerra


def test_list_category_products_respeita_max_pages(capsys):
    fake = _PagedFetcher({n: [n] for n in range(1, 20)})
    out = L.list_category_products(fake, 25, max_pages=3)
    assert [p["pcode"] for p in out] == [1, 2, 3]
    assert "max_category_pages" in capsys.readouterr().out   # aviso honesto: catálogo pode continuar


def test_fetch_listings_usa_paginacao(monkeypatch):
    fake = _PagedFetcher({1: [1, 2], 2: [3]})
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: fake)
    L.fetch_listings({"liga": {"categorias": [25], "max_products_per_category": 50,
                               "delay_seconds": 0, "keep_languages": ["EN"]}})
    cat_urls = [u for u in fake.urls if "cards/search" in u]
    prod_urls = [u for u in fake.urls if "prod/view" in u]
    assert len(cat_urls) == 3           # pág. 1, 2 e a 3 (vazia)
    assert len(prod_urls) == 3          # os 3 pcodes das 2 páginas foram abertos


def test_modo_pago_le_so_a_primeira_pagina(monkeypatch):
    """scraperapi cobra por página: a paginação não pode gastar crédito a mais."""
    fake = _PagedFetcher({1: [1, 2], 2: [3]})
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: fake)
    monkeypatch.setenv("LIGA_MODE", "scraperapi")
    L.fetch_listings({"liga": {"categorias": [25], "delay_seconds": 0}})
    assert len([u for u in fake.urls if "cards/search" in u]) == 1


def test_oferta_com_bandeira_de_outro_idioma_sai(monkeypatch):
    fake = _PagedFetcher({1: [1]})
    monkeypatch.setattr(L, "_make_fetcher", lambda cfg: fake)
    base = {"title": "t", "price_brl": 10.0, "seller": "", "url": "u", "condition": "", "qty_avail": 1}
    monkeypatch.setattr(L, "parse_product_page", lambda *a, **k: [
        dict(base, lang="EN"), dict(base, lang="PT-BR"), dict(base, lang="")])
    out = L.fetch_listings({"liga": {"categorias": [25], "delay_seconds": 0}})
    assert [x["lang"] for x in out] == ["EN", ""]
