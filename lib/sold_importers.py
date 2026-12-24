"""lib/sold_importers.py — gate de título, detecção de lote e store dos VENDIDOS
do eBay (produto em INGLÊS). Porte de ptbr-sealed-scanner/lib/sold_importers.py.

A página de vendidos do eBay (build_sold_reference.py) entrega registros crus;
aqui cada título é casado com UM SKU do registry e gravado no store JSONL
(lib/analysis/history_store.py) com `match_status` — nada é descartado em silêncio.

Regras:
  - idioma: o produto é INGLÊS por AUSÊNCIA de marcador de outro idioma. Título
    com marcador (japanese/japonês, korean, chinese, portuguese/PT-BR, spanish,
    german, french, italian, thai, indonesian...) é rejeitado, inteiro OU cortado
    (o título do eBay às vezes vem truncado: "Japane");
  - graded (PSA/CGC/BGS...), digital (code card), aberto/usado: rejeitados;
  - set any · type any · requires all · exclude none (os exclude_terms do registry
    já listam os outros idiomas e os tipos concorrentes);
  - regras SÓ-DO-LADO-VENDIDOS (auditoria 2026-11-24): condição (pesado/gramas/
    vazio/avaria/"read"), combo ("+ 2 packs", "w/ Poke Ball", Sam's Club...), carta
    avulsa, vetos por tipo de produto e nome de OUTRO set/produto do registry no título;
  - lote ("lot of", "4x", "x3", "bundle of", "set of", "case", "lote"): a linha FICA
    (is_lot=True, units_in_lot best-effort) e casa SKU; a referência só a normaliza
    por unidade quando a contagem é conhecida;
  - 0 SKUs -> no_match; 2+ -> ambiguous; 1 -> ok. Todos entram no store.
  - dedupe por (item_id, source_file): re-coletar é no-op.
"""
from __future__ import annotations

import functools
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from lib.analysis import history_store as store
# Normalização: UMA semântica de matching na frota, a do scanner (whole-word, sem acento).
# Import duro de propósito (revisão v2): um fallback local silencioso esconderia o scanner
# quebrado e deixaria as duas cópias divergirem.
from sealed_arbitrage_scanner import (
    PACK_ADJECTIVES, contains_term, drop_stock, ebay_side_terms, normalize, only_the_card, quantity_text)

# Marcadores de OUTRO idioma (whole-word, sem acento). Ausência de marcador = inglês.
NON_EN_LANGUAGE_TERMS = (
    "japanese", "japan", "jpn", "japones", "japonesa",
    "korean", "korea", "coreano", "coreana",
    "chinese", "chines", "chinesa", "simplified chinese", "traditional chinese",
    "portuguese", "portugues", "portuguesa", "brazilian", "pt br", "ptbr", "portugese",
    "spanish", "espanhol", "espanola", "espanol",
    "german", "deutsch", "alemao",
    "french", "francais", "frances",
    "italian", "italiano",
    "thai", "indonesian", "bahasa",
    "dutch", "polish", "russian", "turkish", "vietnamese",
)
# Prefixo truncado precisa de pelo menos isto p/ contar como marcador ("Japane").
MIN_TRUNCATED_PREFIX = 4

# Graded / digital: nunca produto selado físico comprável.
GRADED_TERMS = ("psa", "bgs", "cgc", "sgc", "graded", "ace 10")
DIGITAL_TERMS = ("code card", "code cards", "online code", "e delivery", "email delivery",
                 "ptcgo", "ptcgl", "tcg live", "tcg online", "no physical", "in game")

# Aberto/usado em EN. Whole-word.
USED_TOKENS_EN = ("opened", "open box", "empty box", "box only", "no packs", "damaged")

# ── lote ──────────────────────────────────────────────────────────────────
_NUM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10}
_NUM = r"(\d{1,3}|" + "|".join(_NUM_WORDS) + r")"
_UNIT = r"(?:booster\s+)?(?:blisters?|box(?:es)?|etbs?|decks?|tins?|bundles?|displays?|collections?)"
# Padrões COM quantidade (ordem = prioridade). Aplicados no título minúsculo cru.
_LOT_QTY_PATTERNS = (
    # Art set = N packs de artes diferentes ("4 Booster Pack Art Set", "Art Set (4 packs)").
    re.compile(r"\b" + _NUM + r"\s+(?:sleeved\s+)?booster\s+packs?\s+art\s+set\b"),
    re.compile(r"\bart\s+set\s*\(\s*(\d{1,2})\s*(?:packs?)?\s*\)"),
    re.compile(r"\bset\s+" + _NUM + r"\s+packs\b"),           # "Booster Pack Set 3 Packs"
    re.compile(r"\blot of\s*\(?" + _NUM + r"\)?\b"),
    re.compile(r"\bbundle of\s*" + _NUM + r"\b"),
    re.compile(r"\bset of\s*" + _NUM + r"\b"),
    re.compile(r"\b" + _NUM + r"\s*x\b"),                    # "4x", "10 x"
    re.compile(r"\bx\s*(\d{1,3})\b"),                        # "x3"
    re.compile(r"\(\s*x?\s*([2-9]|10)\s*x?\s*\)"),           # "(2)", "(x2)"
    re.compile(r"^\(?(\d{1,3})\)?\s*-?\s*pok"),              # "4 Pokémon TCG ...", "2-Pokemon ..."
    re.compile(r"\b(\d{1,3})\s*-?\s*(?:packs?|boxes|blisters?|etbs?|tins?|bundles?|decks?)\s+lot\b"),
    re.compile(r"\b" + _NUM + r"\s+" + _UNIT + r"\s+(?:set|lot)\b"),
    # "3 Booster Boxes", "2 ETBs", "four tins": plural (ou sigla ETB/etbs) com contagem >= 2
    re.compile(r"\b" + _NUM + r"\s+(?:booster\s+)?(?:boxes|etbs|tins|blisters|bundles|decks)\b"),
)
# "pair of" = 2.
_PAIR_RE = re.compile(r"\bpair of\b")
# "N packs" (plural) pode ser LOTE de packs ou DESCRIÇÃO do produto ("Booster Box 36 Packs",
# "ETB 9 packs"). Contagens nominais conhecidas = descrição; as demais = dúvida -> lote sem
# contagem (a venda fica FORA da mediana — nunca chute).
_PACKS_PLURAL_RE = re.compile(r"\b" + _NUM + r"\s+packs\b")
# "(x6) Packs" / "(x6 Packs)" / "x6 packs": contagem de PACKS. Com recipiente no título
# (Booster Bundle/ETB/Box/Blister/Tin) é o conteúdo dele, não N unidades; sem recipiente
# é dúvida (lote de packs?) -> fora da mediana.
_X_PACKS_PATTERNS_IDX = (7, 8)    # "x3" e "(2)/(x2)" em _LOT_QTY_PATTERNS
_PACKS_AFTER_RE = re.compile(r"\s*\)?\s*packs\b")   # plural: "x4 Booster Pack" é lote de 4
_CONTAINER_RE = re.compile(r"\b(?:bundle|box|etb|elite|blister|tin|collection)\b")
# "Mini Tin Display 10 Tins Included": conteúdo do display, não 10 unidades.
_INCLUDED_AFTER_RE = re.compile(r"\s*\)?\s*included\b")
# ... mas só quando o contado é CONTEÚDO (lata, pacote, carta); "2 Boxes Included" é
# lote de 2 caixas (review Codex 2026-12-11).
_CONTENT_NOUN_RE = re.compile(r"\b(?:tins?|packs?|boosters?|cards?|promos?)\b")
# E só se o título nomeia o RECIPIENTE desse conteúdo: lata vem em display/case ("Mini Tin
# Clefairy 2 Tins Included" sem display é lote de 2); pacote/carta vem em qualquer recipiente.
_TIN_HOLDER_RE = re.compile(r"\b(?:display|case)\b")
_ANY_HOLDER_RE = re.compile(r"\b(?:display|case|bundle|box|etb|elite|blister|tin|collection)\b")


def _included_content(low: str, counted: str) -> bool:
    m = _CONTENT_NOUN_RE.search(counted)
    if not m:
        return False
    holder = _TIN_HOLDER_RE if m.group(0).startswith("tin") else _ANY_HOLDER_RE
    return bool(holder.search(low))
# Contagem de PACOTES no título de pacote ou blister, antes ou depois do nome: "24 Sleeved Boosters",
# "Sleeved Booster Packs 24ct Box", "Booster Packs - 24", "Mini Booster Pack Bag 50".
_NOT_PACK_NUM = r"(?![.,/]\d|\s*(?:%|cards?\b|cartas?\b|left\b|available\b|remaining\b|in stock\b|years?\b|anos\b))"
_N = r"(?<![\d/$])(?<!\d[.,])\b" + _NUM   # "4,24" é decimal; ",24 Boosters" é contagem
_PACK_COUNT_RES = tuple(re.compile(p) for p in (
    _N + r"[\s-]*(?:ct|count|pcs|pk)\b",
    _N + r"[\s-]*pack\b",
    _N + r"[\s-]+" + PACK_ADJECTIVES + r"(?:packs|boosters)\b",
    r"\b\d{1,3}x(\d{1,3})[\s-]+" + PACK_ADJECTIVES + r"(?:packs?|boosters?)\b",      # "2x24 Sleeved Boosters"
    # singular: "24 Sleeved Booster Pack"; um dígito depois do nome da série é o set ("Base Set 2 Booster Pack")
    r"(?<![\d/$])(?<!\d[.,])\b(\d{2,3}|(?<!set )(?<!violet )(?<!shield )(?<!moon )(?<!evolution )(?<!series )(?<!vol )(?<!vol\. )\d)[\s-]+"
    + PACK_ADJECTIVES + r"pack\b",
    r"\b(?:box|bag|carton|packs?|boosters?)\s+of\s+" + _NUM + r"\b" + _NOT_PACK_NUM,
    r"\b(?:bag|qty|qtd|quantity|quantidade)\W*" + _NUM + r"\b",
    r"\b(?:packs|boosters)[\s\-–—:,(]*" + _NUM + r"\b" + _NOT_PACK_NUM,
    r"\b(?:pack|booster)[\s\-–—:,(]*" + _NUM + r"\)?(?=\W*(?:x\s*\d+|\d+\s*x)?\W*$)",
    r"\(\s*" + _NUM + r"\s*\)",
))
# "24 Journey Together Sleeved Booster Packs": número solto que abre o título ou segue o múltiplo.
_LEADING_COUNT_RE = re.compile(
    r"^\W*(?:(?:\d{1,3}\s*x|x\s*\d{1,3}|(?:lot|set) of \w+|pair of)\W+)?" + _NUM + r"\b" + _NOT_PACK_NUM)
_PACK_TITLE_RE = re.compile(r"\b(?:(?:booster|mini|sleeved)[\s-]+packs?|sleeved[\s-]+boosters?|blisters?)\b")
# Recipiente que explica a contagem ("Booster Box 36ct" descreve a caixa).
_PACK_HOLDER_RE = re.compile(r"\b(?:booster\s+box|booster\s+bundle|etb|elite|tin|collection|build)\b")
_BLISTER_MAX_PACKS = 3


def pack_counts(low: str) -> list[tuple[int, int]]:
    """(posição do número, pacotes) de cada contagem num título de pacote ou blister.
    `low` já passou por quantity_text. Título de caixa, ETB ou lata devolve vazio."""
    if not _PACK_TITLE_RE.search(low) or _PACK_HOLDER_RE.search(low):
        return []
    found = {m.start(1): _as_units(m.group(1)) or 0
             for pat in (*_PACK_COUNT_RES, _LEADING_COUNT_RE) for m in pat.finditer(low)}
    return sorted(found.items())


def _several_packs(low: str) -> list[int]:
    """Posições das contagens que o produto não explica. Blister explica até 3 pacotes; o
    "sleeved" é o blister de 1, então nele qualquer contagem é lote."""
    explained = _BLISTER_MAX_PACKS if "blister" in low and "sleeved" not in low else 1
    return [pos for pos, n in pack_counts(low) if n > explained]


_CARTON_RE = re.compile(r"\bcarton\b")
_NOMINAL_PACK_COUNTS = frozenset({3, 4, 5, 6, 9, 10, 12, 18, 24, 36})
# Número do set, nunca quantidade ("Scarlet & Violet 151").
_SET_NUMBER_RE = re.compile(r"\b151\b")
# Tokens de lote SEM quantidade. NB: "bundle" sozinho é produto (Booster Bundle);
# "3 pack blister" é produto. Só os tokens explícitos contam.
_LOT_TOKEN_RE = re.compile(r"\blot\b|\blote\b|\bcase\b|\bbundle of\b|\bset of\b|\bart set\b")


def non_en_marker(title: str) -> str:
    """'full' | 'truncated' | 'none' — evidência de OUTRO idioma (não-inglês) no título.

    `truncated`: o título do eBay vem cortado (~60-72 chars); se o ÚLTIMO token
    normalizado tem >= MIN_TRUNCATED_PREFIX chars e é prefixo próprio de um marcador
    ("japane" -> "japanese"), conta como marcador cortado. 'none' = inglês."""
    norm = normalize(title)
    if not norm:
        return "none"
    terms = [normalize(t) for t in NON_EN_LANGUAGE_TERMS]
    if any(contains_term(norm, t) for t in terms):
        return "full"
    last = norm.split()[-1]
    if len(last) >= MIN_TRUNCATED_PREFIX:
        for t in terms:
            if t.startswith(last) and t != last:
                return "truncated"
    return "none"


def _as_units(tok: str) -> int | None:
    tok = tok.strip().lower()
    return _NUM_WORDS.get(tok) or (int(tok) if tok.isdigit() else None)


def detect_lot(title: str) -> tuple[bool, int | None]:
    """(is_lot, units_in_lot). units None = lote SEM contagem legível (fica fora da
    mediana). Na dúvida entre lote e descrição do produto ("2 packs"), devolve
    (True, None): a venda é descartada, nunca chutada."""
    low = quantity_text(title)
    if not low.strip():
        return False, None
    several = _several_packs(low)
    multiples: dict[int, int] = {}      # posição do número -> unidades
    for idx, pat in enumerate(_LOT_QTY_PATTERNS):
        m = pat.search(low)
        if m:
            units = _as_units(m.group(1))
            if units is None or units <= 1 or units > 100:
                continue
            after = low[m.end():]
            if (_INCLUDED_AFTER_RE.match(after)
                    and _included_content(low, low[m.start(1):m.end()])):
                continue
            if idx in _X_PACKS_PATTERNS_IDX and _PACKS_AFTER_RE.match(after):
                if _CONTAINER_RE.search(low):
                    continue
                return True, None
            # "***5 boxes***": destaque de ESTOQUE do anúncio, não N unidades vendidas.
            if low[:m.start(1)].rstrip().endswith("*"):
                return True, None
            multiples[m.start(1)] = units
    pair = _PAIR_RE.search(low)
    if pair:
        multiples[pair.start()] = 2
    if multiples:
        # "2x ... 24 Sleeved Boosters": o múltiplo não diz quantos pacotes são ao todo.
        if len(set(multiples.values())) > 1 or any(pos not in multiples for pos in several):
            return True, None
        return True, next(iter(multiples.values()))
    if _CARTON_RE.search(low) or several:
        return True, None
    m = _PACKS_PLURAL_RE.search(low)
    n = _as_units(m.group(1)) if m else None
    if n and n > 1 and n not in _NOMINAL_PACK_COUNTS:
        return True, None
    if _LOT_TOKEN_RE.search(low):
        return True, None
    return False, None


# ── match ─────────────────────────────────────────────────────────────────
def _sku_terms(sku) -> dict:
    """Extrai id + termos de um SKU (dataclass/objeto com atributos OU dict cru
    do YAML com `match`)."""
    if isinstance(sku, dict):
        m = dict(sku.get("match") or {})
        over = sku.get("ebay_match") or {}
        m.update({k: v for k, v in over.items() if k != "extra_exclude_terms"})
        m["exclude_terms"] = (list(m.get("exclude_terms") or [])
                              + list(over.get("extra_exclude_terms") or []))

        def get(k, d=None):
            if k in ("id", "name", "product_type", "era_umbrella"):
                return sku.get(k, d)
            if k == "set_name":
                return sku.get("set", d)
            return m.get(k, d)
    else:
        side = ebay_side_terms(sku)

        def get(k, d=None):
            return side[k] if k in side else getattr(sku, k, d)
    return {
        "id": get("id"),
        "set_terms": list(get("set_terms", []) or []),
        "type_terms": list(get("type_terms", []) or []),
        "requires_terms": list(get("requires_terms", []) or []),
        "exclude_terms": list(get("exclude_terms", []) or []),
        "name": get("name", "") or "",
        "product_type": get("product_type", "") or "",
        "set_name": get("set_name", "") or "",
        "era_umbrella": bool(get("era_umbrella", False)),
    }


def sold_title_passes_gate(title: str, sku, foreign: dict | None = None) -> bool:
    """Gate de título p/ VENDIDOS EM INGLÊS: sem marcador de outro idioma (ausência
    = inglês) · sem graded/digital/usado · set any · type any · requires all ·
    exclude none · regras só-de-vendidos (auditoria 2026-11-24, abaixo). Lote NÃO
    veta (é marcado em is_lot). `foreign` = sinais de OUTRO produto do registry
    (build_foreign_signals; match_records_to_skus passa — sem ele a regra cross-SKU não roda)."""
    if not title:
        return False
    return _gate(title, normalize(title), _sku_terms(sku), foreign)


def _gate(title: str, norm: str, t: dict, foreign: dict | None) -> bool:
    # ordem = custo: set/tipo descartam quase todo par título×SKU antes do resto
    if not any(_has(norm, x) for x in t["set_terms"]):
        return False
    if not any(_has(norm, x) for x in t["type_terms"]):
        return False
    if non_en_marker(title) != "none":
        return False
    if any(_has(norm, u) for u in GRADED_TERMS + DIGITAL_TERMS):
        return False
    if any(_has(normalize(drop_stock(title)), u) for u in USED_TOKENS_EN):     # "Box Only 1 Left" é estoque
        return False
    if t["requires_terms"] and not all(
        _has(norm, x) or _truncated_prefix_of(norm, x) for x in t["requires_terms"]
    ):
        return False
    # Lado de VENDIDOS: lote NÃO veta (é marcado em is_lot e normalizado por unidade
    # na referência de venda) — os tokens de lote herdados do lado da Liga ficam neutros.
    if any(_has(norm, x) for x in t["exclude_terms"] if x not in LOT_NEUTRAL_EXCLUDES):
        return False
    return not sold_only_reject(title, norm, t, foreign)


@functools.lru_cache(maxsize=None)
def _nt(term) -> str:
    return normalize(term)


def _has(norm: str, term) -> bool:
    """contains_term com o termo normalizado em cache (o re-match do store chama milhões)."""
    return f" {_nt(term)} " in f" {norm} "


# ── regras SÓ-DO-LADO-VENDIDOS (auditoria de 2026-11-24: 270/1.921 vendas erradas) ──
# Moram AQUI, não em exclude_terms do registry, porque o registry também alimenta o
# matcher da Liga (títulos BR traduzidos: "Blister Unitário" -> "Single Pack Blister");
# um termo de título do eBay ("checklane", "heavy", "+ 2 packs") lá mudaria a Liga.
# Toda regra cede ao NOME do próprio SKU (termo que o nome contém nunca o veta:
# "Pokemon Center ETB" não perde p/ "pokemon center"; "Premium Checklane Blister" não
# perde p/ "checklane"). Na dúvida a venda sai — fora da mediana > errada dentro.
#
# Condição: pacote pesado/selecionado na balança, vazio, avariado, erro de fábrica, ressalva.
SOLD_CONDITION_TERMS = (
    "grams", "gram", "empty", "wrapper", "wrappers", "damage", "dinged", "ding",
    "dings", "dent", "dented", "crushed", "box wear", "tear", "torn", "ripped",
    "fair condition", "poor condition", "misprint", "miscut", "factory error",
    "registration error", "accessories only", "no cards", "read",
)
# Combo/brinde: outro item no mesmo preço.
SOLD_COMBO_TERMS = (
    "poke ball", "pokeball", "ultra ball", "build battle", "build and battle",
    "poster collection", "trick or trade", "surprise", "sam s club", "sams club",
    "variety box", "bonus",
    "and others", "and more", "extras", "costco", "pins", "handmade", "30th",
)
# Carta/acessório avulso: nunca é o selado.
SOLD_SINGLE_TERMS = (
    "black star", "portfolio", "binder only", "pack only", "stamped promo", "promo stamped",
)
# "117/159": número de carta avulsa. Só vale sem prova de caixa fechada no título.
_CARD_FRACTION_RE = re.compile(r"\b(?:\d{3}\s?/\s?\d{2,3}|\d{1,3}\s?/\s?\d{3})\b")


def single_from_product(title: str, norm: str) -> bool:
    """Carta, fichário ou jumbo tirado de dentro do produto e vendido sozinho."""
    if only_the_card(title) or any(_has(norm, x) for x in SOLD_SINGLE_TERMS):
        return True
    if _has(norm, "sealed"):
        return False
    return bool(_CARD_FRACTION_RE.search(title)) or _has(norm, "stamped")

# Vetos de UNIDADE: display/case = caixa com N unidades, nunca a unidade.
SOLD_UNIT_TERMS = ("display", "displays", "case", "cases")
_PROTECTOR_CASE_RE = re.compile(r"\b(?:w|with)\s+(?:a\s+|plastic\s+|acrylic\s+|protective\s+)?case\b")
_UNIT_TERMS_OK_TYPES = frozenset({"booster box", "mini tin display"})  # o tipo É o display
# Por tipo de produto (product_type do registry, minúsculo): outro produto de nome parecido.
SOLD_EXCLUDES_BY_TYPE = {
    "booster bundle": ("art bundle", "art set", "mini tin", "mini tins", "tin", "tins",
                       "coins", "ex box", "sleeved", "bundle of", "sticker"),
    "elite trainer box": ("pokemon center", "pc", "player s guide", "players guide",
                          "guide", "manual", "manuals"),
    "booster pack": ("blister", "box", "booster bundle", "tin", "checklane"),
    "blister": ("checklane", "single pack blister", "single pack"),
    "tech sticker": ("sheet", "sheets", "art card", "sticker set", "etb", "elite trainer",
                     "booster bundle", "booster bundles"),
    "mini tin": ("art card", "sticker", "sticker set", "bundle"),
}
_NAME_ALIASES = {"pc": "pokemon center",   # "PC ETB" = Pokémon Center ETB
                 "build and battle": "build battle"}   # "Build and Battle" = "Build & Battle"
# Peso/medida = pacote selecionado na balança ("22.48g", "(161g!)", "3.75mm");
# "unweighed" passa (sem número).
_WEIGHT_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,2})?\s?(?:g|gr|grams?|mm)(?![a-z])")
_TAG_GRADE_RE = re.compile(r"\btag\s?\d{1,2}\b")          # graduadora TAG
# "Smoke Free Home"/"smoke-free"/"pet free" = como foi guardado, não brinde (review Codex 2026-12-11).
_FREE_ITEM_RE = re.compile(r"(?<!smoke )(?<!smoke-)(?<!pet )(?<!pet-)\bfree\s+"
                           r"(?!sh|s\s?&\s?h|s/h|p\s?&\s?p|[a-z]+\s+ship|deliver|post|return|track"
                           r"|home|house|environment|storage)[a-z]")
# "heavy"/"very heavy" = pesado na balança; "Unova Heavy Hitters" é NOME de produto.
_HEAVY_RE = re.compile(r"\bheavy\b(?!\s*hitters?\b)")
# Carta avulsa: NM/M-NM + número de carta ("#30", "073"); "Promo #087" de blister passa.
_CARD_NUMBER_RE = re.compile(r"#\s?\d{1,3}\b|\b\d{3}\b")
_NM_TERMS = ("nm", "near mint")
_HASH_NUMBER_RE = re.compile(r"#\s?\d{1,3}\b")
# Acessório vendido sozinho: substantivo de acessório SEM evidência de caixa/pacote.
_ACCESSORY_NOUNS = ("sticker", "stickers", "sheet", "sheets", "art card", "art cards")
_BOX_EVIDENCE = ("box", "sealed", "pack", "packs", "booster", "boosters", "blister", "factory")
# Conectores de combo e o que conta como "produto" de cada lado deles.
_CONNECTORS = frozenset({"+", "plus", "&", "and"})
_PRODUCT_WORDS = frozenset({
    "pack", "packs", "booster", "boosters", "bundle", "bundles", "etb", "etbs", "elite",
    "box", "boxes", "tin", "tins", "blister", "blisters", "collection", "collections",
    "display", "ball", "pokeball", "extras", "bonus", "pins", "coins", "portfolio",
    "deck", "decks", "set"})
# Tokens que não contam na janela ao redor do conector.
_FILLER = frozenset({"ex", "mega", "v", "gx", "the", "a", "pokemon", "tcg", "new", "sealed",
                     "factory", "x", "1x"})
_WINDOW = 3
# "Scarlet & Violet", "S&V", "New & Sealed": o & é parte do nome, não junta produtos.
_CONNECTOR_PAIRS_OK = frozenset({("scarlet", "violet"), ("s", "v"), ("sword", "shield"),
                                 ("sun", "moon"), ("black", "white"), ("new", "sealed"),
                                 ("sealed", "new")})
_YEAR_RE = re.compile(r"(?:19|20)\d\d")
_GENERIC_REQUIRES = frozenset({"mega", "premium", "collection", "box", "tin", "ex"})
# Tipos que só existem p/ expansão real: o set deles é nome de EXPANSÃO.
EXPANSION_TYPES = frozenset({"booster box", "booster bundle", "elite trainer box", "booster pack"})


def _soft_tokens(title: str) -> list[str]:
    """Como normalize(), mas preserva '&' e '+' como tokens (conectores de combo)."""
    low = unicodedata.normalize("NFKD", title.lower())
    low = "".join(c for c in low if not unicodedata.combining(c))
    low = low.replace("&", " & ").replace("+", " + ")
    return "".join(c if c.isalnum() or c in "&+" else " " for c in low).split()


_QTY_TOKEN_RE = re.compile(r"\d+x?|x\d+")


def _window(toks: list[str]) -> list[str]:
    return [x for x in toks
            if x not in _FILLER and x not in _CONNECTORS and not _QTY_TOKEN_RE.fullmatch(x)]


def _exempt_by_name(term: str, name_norm: str) -> bool:
    return _has(name_norm, term) or (term in _NAME_ALIASES and _has(name_norm, _NAME_ALIASES[term]))


def sold_only_reject(title: str, norm: str, t: dict, foreign: dict | None = None) -> bool:
    """True = o título é de OUTRO produto / condição ruim p/ este SKU (regras do lado eBay)."""
    name_norm = _nt(t.get("name") or "")
    ptype = (t.get("product_type") or "").strip().lower()
    low = title.lower()
    terms = SOLD_CONDITION_TERMS + SOLD_COMBO_TERMS + SOLD_SINGLE_TERMS
    terms += SOLD_EXCLUDES_BY_TYPE.get(ptype, ())
    if ptype not in _UNIT_TERMS_OK_TYPES:
        terms += SOLD_UNIT_TERMS
    # "w/ case" = protetor que acompanha a unidade, não "case" (caixa com N unidades)
    norm_terms = _PROTECTOR_CASE_RE.sub(" ", norm)
    if any(_has(norm_terms, x) and not _exempt_by_name(x, name_norm) for x in terms):
        return True
    if single_from_product(title, norm):
        return True
    if (_WEIGHT_RE.search(low) or _TAG_GRADE_RE.search(low) or _FREE_ITEM_RE.search(low)
            or _HEAVY_RE.search(norm)):
        return True
    if any(_has(norm, x) for x in _NM_TERMS) and _CARD_NUMBER_RE.search(_SET_NUMBER_RE.sub(" ", low)):
        return True
    if len(_HASH_NUMBER_RE.findall(low)) >= 2:     # "#21 #102 #118": lista de cartas avulsas
        return True
    if (any(_has(norm, a) and not _exempt_by_name(a, name_norm) for a in _ACCESSORY_NOUNS)
            and not any(_has(norm, b) for b in _BOX_EVIDENCE)):
        return True
    toks = _soft_tokens(title)
    # Requires de 1 letra ("x"/"y" da Mega Charizard Tin): o token solto, nunca a
    # quantidade ("Tin x 2", "Lot x 3").
    for r in t["requires_terms"]:
        rn = _nt(r)
        if len(rn) == 1 and not any(
                tok == rn and not (i + 1 < len(toks) and toks[i + 1].isdigit())
                for i, tok in enumerate(toks)):
            return True
    own_toks = set(name_norm.split()) | {w for x in t["set_terms"] + t["requires_terms"]
                                         for w in _nt(x).split()}
    for i, tok in enumerate(toks):
        if tok not in _CONNECTORS:
            continue
        lw, rw = _window(toks[:i])[-_WINDOW:], _window(toks[i + 1:])[:_WINDOW]
        left, right = (lw[-1] if lw else ""), (rw[0] if rw else "")
        raw = (toks[i - 1] if i else "", toks[i + 1] if i + 1 < len(toks) else "")
        named = left in own_toks and right in own_toks and not {left, right} & _PRODUCT_WORDS
        if raw in _CONNECTOR_PAIRS_OK or (left, right) in _CONNECTOR_PAIRS_OK or named:
            continue   # o & é do nome ("Scarlet & Violet", "Salamence ex & Reshiram ex")
        # Combo: produto dos DOIS lados do conector ("Bundle + 2 Booster Packs",
        # "ETB + Psyduck 3-Pack Blister"). "&"/"and" exigem o produto COLADO ao conector
        # ("Mini Tin Feraligatr & Budew ... 2 Booster Packs" é o nome da lata);
        # "+"/"plus" são combo explícito: basta produto perto (2 tokens).
        near = (lw[-2:] + rw[:2]) if tok in ("+", "plus") else [left, right]
        if (_PRODUCT_WORDS & set(near)
                and _PRODUCT_WORDS & set(lw) and _PRODUCT_WORDS & set(rw)):
            return True
        # Dois Pokémon de produtos distintos ligados por &/and ("Clefairy and Chikorita").
        if foreign and tok in ("&", "and"):
            anchors, vocab = foreign["anchors"], foreign["vocab"]
            if ((left in anchors and right in vocab) or (right in anchors and left in vocab)
                    or (left in vocab and right in vocab)):   # "(Maschiff, Fidough & Greavard)"
                return True
    # Nome de OUTRO set/produto do registry no título (combo de sets, sub-set da era).
    if foreign and any(_has(norm, x) for x in foreign["terms"]):
        return True
    return False


def build_foreign_signals(skus: list) -> dict:
    """Por SKU id, o que denuncia OUTRO produto do registry no título:
      - terms: set_terms de SKUs de outro set que sejam (a) de EXPANSÃO (não
        guarda-chuva de era) — só p/ SKU cujo set também é expansão (coleção avulsa
        cita o set de lançamento: "Mega Zygarde ... Perfect Order") — ou (b) coleção
        avulsa do MESMO tipo (Mini Tin Lumiose vs Mini Tin Mega Evolution; Premium
        Venusaur vs Premium Garchomp);
      - anchors/vocab: tokens de Pokémon (requires + set de não-expansão) do próprio
        SKU e dos outros, p/ a regra "A and B".
    O que aparece no nome/termos do próprio SKU nunca o veta."""
    info = [_sku_terms(s) for s in skus]
    expansion_sets = {t["set_name"] for t in info
                      if t["product_type"].lower() in EXPANSION_TYPES and not t["era_umbrella"]}

    def pokemon_tokens(t):
        src = list(t["requires_terms"])
        if t["set_name"] not in expansion_sets:     # set = nome de Pokémon ("garchomp")
            src += t["set_terms"]
        return {tok for x in src for tok in _nt(x).split() if len(tok) > 2}

    out = {}
    for t in info:
        own = " ".join(_nt(x) for x in [t["name"]] + t["set_terms"] + t["type_terms"]
                       + t["requires_terms"])
        own_type = t["product_type"].lower()
        # só produto vendido POR SET (box/bundle/ETB/pack); lata/blister/coleção pode
        # ser multi-set de propósito ("Black Bolt & White Flare Unova Mini Tin")
        # O guarda-chuva de era ("Mega Evolution") perde p/ qualquer sub-set citado,
        # em qualquer tipo (mesma regra do matcher da Liga).
        set_bound = t["era_umbrella"] or (t["set_name"] in expansion_sets
                                          and own_type in EXPANSION_TYPES)
        terms, vocab = set(), set()
        for o in info:
            if o["id"] == t["id"]:
                continue
            vocab |= pokemon_tokens(o)    # irmão do mesmo set também ("Zebstrika & Kangaskhan")
            if o["set_name"] == t["set_name"] or o["era_umbrella"]:
                continue
            otype = o["product_type"].lower()
            if ((set_bound and otype in EXPANSION_TYPES)
                    or (otype == own_type and o["set_name"] not in expansion_sets)):
                terms.update(_nt(x) for x in o["set_terms"])
            if otype == own_type and o["set_name"] not in expansion_sets:
                # o Pokémon de OUTRA lata/coleção do mesmo tipo ("Mega Gengar ... Mega Charizard Y Tin")
                terms.update(_nt(x) for x in o["requires_terms"]
                             if len(_nt(x)) > 2 and _nt(x) not in _GENERIC_REQUIRES)
        out[t["id"]] = {
            # ano solto ("2026" de "Pokemon Day 2026") não identifica produto; "151" sim
            "terms": {x for x in terms if not _YEAR_RE.fullmatch(x) and not _has(own, x)},
            "anchors": pokemon_tokens(t),
            "vocab": vocab - set(own.split()),
        }
    return out


# exclude_terms do registry que falam de LOTE (lado da Liga: "Kit com N" fora de
# escopo). No gate de VENDIDOS são neutros: a venda de "18 Booster Pack Lot" é
# evidência de preço por unidade (lib/sold_reference normaliza por units_in_lot).
LOT_NEUTRAL_EXCLUDES = frozenset({"lot", "lote", "kit com", "combo"})


def _truncated_prefix_of(norm: str, term: str) -> bool:
    """Título do eBay vem cortado (~60-72 chars): "... 3 Pack Blister w/ LEAFEO".
    Aceita o ÚLTIMO token normalizado (>= MIN_TRUNCATED_PREFIX chars) como prefixo
    próprio do termo exigido — só no fim do título (mesmo critério do idioma)."""
    toks = norm.split()
    if not toks:
        return False
    last = toks[-1]
    tt = normalize(term).split()
    if not tt or len(last) < MIN_TRUNCATED_PREFIX:
        return False
    # Termo multi-palavra ("mega gardevoir"): o corte só vale no ÚLTIMO token do termo,
    # com os anteriores presentes, na ordem, logo antes ("… Mega Gardev" casa; "… Mega"
    # NÃO — senão um título cortado em "Mega" casaria todo SKU "mega <x>"; review 2026-10-19).
    head, tail = tt[:-1], tt[-1]
    if not (tail.startswith(last) and tail != last):
        return False
    return not head or toks[-1 - len(head):-1] == head


def match_records_to_skus(records: list[dict], skus: list) -> list[dict]:
    """Adiciona `sku_id` (str|None), `match_status` (ok|ambiguous|no_match) e
    `candidates` (ids) a cada registro. Nenhum registro é removido."""
    foreign = build_foreign_signals(skus)
    prepared = [_sku_terms(s) for s in skus]
    for rec in records:
        title = rec.get("title") or ""
        norm = normalize(title)
        cands = [t["id"] for t in prepared
                 if title and _gate(title, norm, t, foreign.get(t["id"]))]
        if len(cands) == 1:
            rec["sku_id"], rec["match_status"] = cands[0], "ok"
        elif not cands:
            rec["sku_id"], rec["match_status"] = None, "no_match"
        else:
            rec["sku_id"], rec["match_status"] = None, "ambiguous"
        rec["candidates"] = cands
    return records


def revalidate_stored_records(records: list[dict], skus: list) -> tuple[list[dict], int]:
    """Reaplica o gate de título e a detecção de lote ATUAIS a registros já gravados.

    O store é só-append e `append_to_store` pula o que já foi coletado: sem isto, uma
    venda que o gate novo veta (ou um lote recontado) continuaria com o `sku_id` /
    `units_in_lot` antigos na mediana até sair da janela (review Codex 2026-12-11).
    Devolve CÓPIAS (o store em disco não muda) e quantos registros mudaram de
    sku_id, match_status, is_lot ou units_in_lot."""
    out: list[dict] = []
    for rec in records:
        new = dict(rec)
        new["is_lot"], new["units_in_lot"] = detect_lot(new.get("title") or "")
        out.append(new)
    match_records_to_skus(out, skus)
    fields = ("sku_id", "match_status", "is_lot", "units_in_lot")
    changed = sum(1 for old, new in zip(records, out)
                  if any(old.get(f) != new.get(f) for f in fields))
    return out, changed


# ── store ─────────────────────────────────────────────────────────────────
@dataclass
class ImportStats:
    total: int = 0
    imported: int = 0
    duplicates: int = 0
    ok: int = 0
    ambiguous: int = 0
    no_match: int = 0
    lots: int = 0
    details: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"{self.imported}/{self.total} linhas importadas · {self.duplicates} duplicadas · "
                f"{self.ok} ok · {self.ambiguous} ambíguas · {self.no_match} sem match · "
                f"{self.lots} lotes")


def append_to_store(records: list[dict], store_path: str | Path, source_type: str,
                    source_file: str, dry_run: bool = False) -> ImportStats:
    """Grava os registros no JSONL (append) sem duplicar (item_id, source_file).

    Contagens ok/ambiguous/no_match/lots são do ARQUIVO (todos os
    registros recebidos), não só do que foi gravado. `dry_run=True` calcula
    tudo e não escreve nada."""
    store_path = Path(store_path)
    stats = ImportStats(total=len(records))
    existing, _bad = store.read_records(store_path)
    keys = {(r.get("item_id"), r.get("source_file")) for r in existing}
    collected_at = store.utc_now_iso()
    to_write: list[dict] = []
    for rec in records:
        status = rec.get("match_status")
        if status == "ok":
            stats.ok += 1
        elif status == "ambiguous":
            stats.ambiguous += 1
            stats.details.append(f"ambíguo: {rec.get('title', '')[:72]} -> {rec.get('candidates')}")
        else:
            stats.no_match += 1
        if rec.get("is_lot"):
            stats.lots += 1
        key = (rec.get("item_id"), source_file)
        if key in keys:
            stats.duplicates += 1
            continue
        keys.add(key)
        full = dict(rec)
        full.setdefault("sku_id", None)
        full.setdefault("match_status", "no_match")
        full.setdefault("candidates", [])
        full["source_type"] = source_type
        full["source_file"] = source_file
        full["collected_at"] = collected_at
        to_write.append(full)
        stats.imported += 1
    if not dry_run:
        store.append_records(store_path, to_write)
    return stats
