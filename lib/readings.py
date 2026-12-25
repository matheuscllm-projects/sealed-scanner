"""Duas leituras do mesmo anúncio na mesma coleta (buscas diferentes): se título ou preço divergem, não há como
saber qual vale, e o anúncio vai para "a conferir" (24/12/2026)."""


def note_duplicate(first: dict, other: dict) -> None:
    if any(first.get(k) != other.get(k) for k in ("title", "price_brl")):
        first["readings_differ"] = True
