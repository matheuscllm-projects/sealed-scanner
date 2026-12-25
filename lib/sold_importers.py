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
    PACK_ADJECTIVES, VARIATION_RE, contains_term, extra_words, drop_stock, ebay_side_terms, normalize, only_the_card, quantity_text)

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

# ── QUANTIDADE: bloco IGUAL em ptbr-sealed-scanner e sealed-arbitrage-scanner (mude nos dois) ──────────
# Só uma FORMA DE LOTE divide o preço: número no começo do título junto do produto, "2x", "x2", "lot/set of",
# "lote (de) 2". Estoque, limite por cliente e brinde saem do texto antes da leitura. Qualquer outro número ao
# lado de caixa, ETB, bundle ou pacote é dúvida: conferir, sem preço.
_Q_WORDS = {w: n for n, words in enumerate(
    ("one um uma", "two dois duas", "three tres", "four quatro", "five cinco", "six seis", "seven sete", "eight oito",
     "nine nove", "ten dez", "eleven onze", "twelve doze"), start=1) for w in words.split()}
_Q_ADJ = (r"(?:(?:new|sealed|unopened|factory|loose|single|individual|original|sleeved|booster|mini|english|pokemon|tcg|"
          r"portuguese|brazilian|elite|trainer|lacrad[oa]s?|nov[oa]s?|de)[\s\-,]+){0,6}")
_Q_BOX = r"(?:boxes|displays|bundles|blisters|etbs|tins|decks|caixas)"
_Q_PACK = r"(?:packs|pks|boosters|pacotes|pacotinhos)"
_Q_ONE = r"(?:box|display|bundle|blister|etb|tin|deck|caixa|packs?|boosters?|pacotes?|pacotinhos?)"
_Q_NUM = r"(?<![\d/#$])(?<!\d[.,])(?<!op-)(?<!eb-)(?<!rb-)(?<!st-)(?<!sv-)(?<!me-)\b(?!151\b)(\d{1,3})\b(?![.,/]\d)"
_Q_STOCK = r"(?:available|in stock|left|remaining|disponive(?:l|is)|em estoque|restantes?)"
_Q_LEAD = r"^\W*(?:(?:pokemon|tcg|new|sealed|lacrad[oa]s?)\W+)*"
_Q_LEAD_LOT_RE = re.compile(                      # "2 Booster Boxes", "10 Surging Sparks Booster Packs"
    rf"{_Q_LEAD}(?!151\b)(\d{{1,3}})\b(?![.,/]\d)\)?[\s\-]+(?!packs?\b(?! ))(?:(?!\d)[\w'&.:]+[\s\-–,:]+){{0,8}}?(?P<nome>{_Q_BOX}|{_Q_PACK})\b")
_Q_LOT_RES = (
    _Q_LEAD_LOT_RE,
    re.compile(r"\b(\d{1,3})\s*x(?![a-z]*\d)"), re.compile(r"\bx[\s\-(]*(\d{1,3})\b"),                       # "2x", "x 10"
    re.compile(r"\bx(\d{1,3})(?=[a-z])"),
)
_Q_NAMED_LOT_RES = (                              # a palavra lote está escrita: vence o aviso de estoque
    re.compile(r"\b(?:lots?|lotes?|sets?|kits?|bundles?)\s+(?:of|de|com|with)\s*\(?(\d{1,3})\b"),
    re.compile(r"\b(?:lots?|lotes?)\s*\(?(\d{1,3})\b"),                                                      # "Lote 2 caixas"
    re.compile(rf"\b(\d{{1,3}})[\s\-]+{_Q_ADJ}(?:{_Q_BOX}|{_Q_ONE})\s+(?:art\s+)?(?:set|lots?|lotes?)\b"),   # "18 Booster Pack Lot"
)
_Q_LIMIT_RE = re.compile(
    rf"\(?\b(?:(?:max(?:imum|imo)?|limit(?:ed|e|ado)?)\b[\s.:]*(?:(?:of|to|de|a)\s+)?\d{{1,3}}\b(?:[\s\-]+{_Q_ADJ}(?:{_Q_BOX}|{_Q_ONE})\b)?"
    r"(?:\s*(?:per|por|/)\s*\w+)?"
    rf"|\d{{1,3}}(?:[\s\-]+{_Q_ADJ}(?:{_Q_BOX}|{_Q_ONE}))?\s*(?:per|por)\s+(?:customer|person|household|buyer|order|cliente|pessoa|pedido))\b\)?")
_Q_STOCK_RE = re.compile(
    rf"\(?\b(?:(?:only|just|last|apenas|so)\s+)?(?:x\s*)?(\d{{1,4}})\+?\s*(?:x\s*)?(?:{_Q_ADJ}(?:{_Q_BOX}|{_Q_ONE})\s+)?(?P<p>{_Q_STOCK})\b\)?"
    rf"|\b(?:restam?|{_Q_STOCK}|stock|estoque)\s*:?\s*(\d{{1,4}})\b(?!\s*x\b)(?:\s*{_Q_ADJ}(?:{_Q_BOX}|{_Q_ONE})\b)?")
_Q_WITH = r"(?:\bw/|\b(?:with|com|plus|and|mais|e|includes?|including|inclui)\b|\+|&)"
_Q_FREE = r"(?:promo|promocional|free|bonus|gift|gratis|(?:de )?brinde)"
_Q_GIFT_RE = re.compile(
    rf"{_Q_WITH}\s*(?:\d{{1,2}}\s*x?\s+)?{_Q_ADJ}(?:{_Q_FREE}\s+{_Q_ADJ}(?:packs?|boosters?|pacotes?)|(?:packs?|boosters?|pacotes?)\s+{_Q_FREE})\b"
    rf"|\b{_Q_FREE}[\s:]+\d{{1,2}}\s+{_Q_ADJ}(?:packs?|boosters?|pacotes?)\b(?:\s+(?:included|inclus[oa]s?))?")
_Q_LOOSE_BOX_RE = re.compile(rf"{_Q_NUM}\+?\)?[\s\-]+{_Q_ADJ}{_Q_BOX}\b")
_Q_LOOSE_PACK_RE = re.compile(rf"{_Q_NUM}\+?\)?[\s\-]*{_Q_ADJ}{_Q_PACK}\b")
# Produto que vem com pacotes: "36 Packs" ao lado dele descreve o conteúdo, e quem confere é detect_lot.
_Q_HOLDER_RE = re.compile(r"\b(?:box|caixa|display|bundle|etb|elite|blister|tin|collection|colecao|kit|deck|build|case|art set|double pack)\b")
_Q_HALF_RE = re.compile(r"½|(?<![\d/])1\s*[/⁄∕]\s*2(?![\d/])(?![\s\-]*(?:price|off|shipping|dias|days)\b)")
_Q_CONTENT_DOUBT_RES = (                          # contagem de pacotes que o produto não explica
    re.compile(rf"\b\d{{1,3}}\s*/\s*\d{{1,3}}\s*{_Q_ADJ}{_Q_PACK}\b"),                                       # "18/36 Packs"
    re.compile(rf"\b\d{{1,3}}\s*{_Q_ADJ}{_Q_PACK}\s*(?:&|\+|/|and|plus|e|mais)\s*x?\s*\d{{1,3}}\s*{_Q_ADJ}{_Q_PACK}\b"),   # "x 6 Packs & x 6 Packs"
    re.compile(rf"\b(?:box|etb|display|caixa|bundle)\b.*\bx\s*1\s+{_Q_ADJ}(?:packs?|boosters?|pacotes?)\b"),   # "Booster Box x 1 Pack"
    re.compile(rf"\b(?:etb|elite trainer box)\b.*\b(?:1[2-9]|[2-9]\d|\d{{3}})\s+{_Q_ADJ}{_Q_PACK}\b"),         # "ETB x 36 Packs"
    re.compile(rf"\bbooster box\b(?! case).*?(?<![\d/])\b(?:[2-9]|1\d)\s+{_Q_ADJ}{_Q_PACK}\b"),               # "Booster Box 18 Packs"
)
_Q_WORD_RE = re.compile(rf"\b({'|'.join(_Q_WORDS)})(?=\)?[\s\-]+{_Q_ADJ}(?:{_Q_BOX}|{_Q_PACK})\b)")

# Número que faz parte do nome ou do código da coleção ("SV-09"), nunca quantidade.
_Q_NAME_RE = re.compile(r"\b500(?= years\b)|(?<=\bazure sea's )seven\b|(?<=\bazure seas )seven\b|(?<=\bvol )\d{1,2}\b(?!/)|(?<=\bvol\. )\d{1,2}\b(?!/)"
                        r"|(?<=\bvolume )\d{1,2}\b(?!/)|\b(?:op|eb|prb|rb|st|sv|me)-?\d{1,2}(?:\.\d)?\b")
_Q_PAY_RE = re.compile(                            # parcela: "em 6x", "10x sem juros", "12x de 5,00"
    r"\b\d{1,2}\s*x\s*(?:(?:de\s+)?(?:r\$|\d+,\d\d\b)|de\s+\d|s/|(?:sem|com)\s+juros|no\s+cartao)"
    r"|\b(?:em|ate|parcel\w*)\s+(?:(?:em|ate)\s+)*\d{1,2}\s*x\b(?!\s*(?:sleeved|booster|pack|blister|pacote))")


def drop_neutral(title: str) -> str:
    """Título minúsculo, sem acento, com "two packs" em algarismo e sem estoque, limite por cliente e brinde.
    O número de uma forma de lote nunca sai: em "Lot of 2 Booster Boxes left" só sai o "left"; em "2 boxes left!"
    no começo do título e em "x10 available" ficam os dois, e loose_quantity os vê como dúvida."""
    low = unicodedata.normalize("NFD", (title or "").lower())
    low = "".join(c for c in low if not unicodedata.combining(c)).replace("×", " x ")
    low = " ".join(low.translate(str.maketrans("[]{}–—", "()()--")).split())
    low = _Q_NAME_RE.sub("", _Q_PAY_RE.sub(" ", low.replace("\u2019", "'")))
    low = _Q_WORD_RE.sub(lambda m: str(_Q_WORDS[m[1]]), low)
    low = _Q_LIMIT_RE.sub(" ", _Q_GIFT_RE.sub(" ", low))
    named, lots = ({m.start(1) for rx in rxs for m in rx.finditer(low)} for rxs in (_Q_NAMED_LOT_RES, _Q_LOT_RES))

    def stock(m) -> str:
        pos = m.start(1) if m[1] else m.start(3)
        return " " if pos not in named | lots else m[0].replace(m["p"], " ") if m["p"] and pos in named else m[0]
    return " ".join(_Q_STOCK_RE.sub(stock, low).split())


def loose_quantity(low: str) -> bool:
    """Há estoque colado num lote, conteúdo que o produto não explica, ou quantidade além do lote? `low` = drop_neutral(título)."""
    lots = {m.start(1) for rx in _Q_LOT_RES + _Q_NAMED_LOT_RES for m in rx.finditer(low)}
    rest = re.sub(r"\d+", lambda m: " " if m.start() in lots else m[0], low)
    holder = _Q_HOLDER_RE.search(low)
    loose = [*_Q_LOOSE_BOX_RE.finditer(low), *(() if holder else _Q_LOOSE_PACK_RE.finditer(low))]
    return bool(any(rx.search(low) for rx in _Q_CONTENT_DOUBT_RES)
                or any(int(m[1] or m[3]) > 1 for m in _Q_STOCK_RE.finditer(low))       # "3 boxes left!" abrindo o título
                or any(int(m[1]) > 1 and m.start(1) not in lots for m in loose)
                or _Q_HALF_RE.search(low) and (holder or re.search(rf"\b{_Q_BOX}\b", low))
                or lots and leftover_quantity(rest))                                  # "2x ... Half": sobrou outra

# Fim da leitura, invertido: quem chegaria ao preço cheio passa por aqui. Sai do texto o que é nome, ano, anúncio
# ou conteúdo do produto; sobrou quantidade diferente de 1 (algarismo ou extenso), é conferir.
_Q_UNIT_AHEAD = r"(?![\s\-]*(?:x\b|un\w*|pcs\b|pc\b|(?:[a-z]+[\s\-]+){0,2}?(?:boxes|packs|bundles|caixas|displays|etbs)\b))"
_Q_EXPLAINED_RE = re.compile(
    r"\b(?:19|20)\d\d\b|\b151\b|\btwo legends\b"                                                  # ano, set
    r"|(?<!kit )(?<!com )(?<!qty )\b0\d{1,2}\b(?![\s\-]*(?:x\b|un|pcs|pc\b|caixas?|box|booster|packs?\b|pacotes?|etbs?|bundles?|displays?))"  # "079"
    r"|\b(?:(?:megaevolucao|violeta|escudo|base set|vol(?:ume)?\.?|wave|series?|gen(?:eration)?|gear|starter deck(?: ex)?|deck)"
    rf"\s*-?\s*\d{{1,2}}|(?:sv|swsh|sm|me|ev|xy) \d{{1,2}})(?:\.\d)?\b{_Q_UNIT_AHEAD}"
    r"|\b(?:violet|shield|moon|evolution) (?![23][\s\-]*(?:booster |elite trainer )?(?:box|etb|bundle|display)\b)\d{1,2}\b" + _Q_UNIT_AHEAD +
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:st|nd|rd|th)? release\b|\brelease[sd]?(?: date)?:? \d{1,2}/\d{1,2}\b"
    r"|\b\d{1,3}(?:(?:-| a | to )\d{1,3})?[\s\-]*(?:business[\s\-]+|working[\s\-]+)?(?:days?|hours?|hrs?|dias?|horas?)\b"  # prazo
    r"|\breleased? (?:on )?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:st|nd|rd|th)?\b" + _Q_UNIT_AHEAD +
    r"|\b\d+\+? sold\b(?! (?:as|together|in|per|with|for)\b)|\b100\s*%(?=\s*(?:authentic|original|positive|genuine|real|guarantee|satisfaction|legit))"
    r"|\b(?:[23]|two|three)[\s\-]*packs?\b(?=[^,]*\bblister)|(?<=\bblister )(?:[23]|two|three)[\s\-]*packs?\b|\bdouble pack\b|\b\d+ assort\b|\bblister dupl[oa]\b|\bdupl[oa] blister\b|\b\d\d-\d\d(?= edition\b)"
    r"|\b(?:dp|op|eb|st|prb|fb|fp|p|rb)\d{0,2}-\d{2,3}\b"                                       # codigo de carta ou deck
    r"|(?<![\d/])1/2(?=[\s\-]*(?:price|off|shipping|dias|days)\b)|\bhalf(?=[\s\-]+(?:price|off|shipping)\b)"
    r"|\b\d{1,3}\s*%\s*(?:off|desconto)\b|\bsave \d{1,3}\s*%|\bbuy \d+\+?(?=,? (?:get|save)\b)"
    r"|(?:\bitem|\bno\.|#)\s*\d+|\bship(?:s|ped)? 2(?= you\b)|\bacima de (?:r\$\s*)?\d+|(?:r\$|\$)\s*\d+(?:[.,]\d+)?"
    r"|\b[1-9]\d*[.,]\d\d\b|\b\d+(?:[.,]\d+)?\s*(?:g|gr|grams?|mm)\b|\b\d[\s\-]*(?:stars?|estrelas?)\b"
    r"|\b1 of \d{1,2}(?= art)|\b\d{1,3}[\s\-]*(?:cards?|cartas?|anos?|years?)\b")
_Q_CONTENT_RE = re.compile(rf"(?:\bx[\s\-]*\d{{1,3}}\)?|\b(?:1x\d{{1,3}}|2x18)|{_Q_NUM}\+?\)?)[\s\-]*{_Q_ADJ}(?:packs|pks|boosters|pacotes)\b"
    rf"|(?<![\d/#$.,])\b(?![123](?!\d))(?!12[\s\-]*(?:ct|count)\b)\d{{1,3}}[\s\-]*{_Q_ADJ}(?:pack|pk|pacote|ct|count)\b")
_Q_LEFT_RE = re.compile(
    r"(?<![a-z\d.,/])\d+(?:[.,/]\d+)?(?=(?:un|und|unid|unidades?|pcs|pc|pk|ct|count|x|cx|box(?:es)?|etbs?|bundles?|packs?)?(?![a-z\d]))|(?<![a-z])x\d+\b|½|¼"
    r"|\b(?:two|three|four|five|six|seven|eight|nine|ten|twelve|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|dupla|duplo|trio|par(?= de\b)"
    r"|double|triple|duo|pair|twin|half|metade|quarter|meia(?![\s\-]*(?:noite|lua)\b))\b")


def leftover_quantity(low: str) -> bool:
    """Sobrou quantidade que nada explica? `low` = título já sem parcela, estoque, limite e brinde."""
    text = _Q_EXPLAINED_RE.sub(" ", low)
    if _Q_HOLDER_RE.search(low):
        text = _Q_CONTENT_RE.sub(" ", text)                          # "Booster Box 36 Packs": conteúdo
    return any(m[0].lstrip("x0") != "1" for m in _Q_LEFT_RE.finditer(text))
# ── fim do bloco igual ─────────────────────────────────────────────────────────────────────────────────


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
# (Booster Bundle/ETB/Box/Blister/Tin) é o conteúdo dele, não N unidades; sem recipiente são N pacotes;
# em caixa de coleção ou deck é dúvida -> fora da mediana.
_X_PACKS_PATTERNS_IDX = (7, 8)    # "x3" e "(2)/(x2)" em _LOT_QTY_PATTERNS
_PACKS_AFTER_RE = re.compile(r"\s*\)?\s*packs\b")   # plural: "x4 Booster Pack" é lote de 4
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
    r"(?<![\d/$])(?<!\d[.,])\b(\d{2,3}|(?<!set )(?<!violet )(?<!shield )(?<!moon )(?<!evolution )(?<!megaevolucao )(?<!violeta )(?<!escudo )(?<!series )(?<!vol )(?<!vol\. )\d)[\s-]+"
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
    raw = drop_neutral(title)
    low = quantity_text(raw)
    if not low.strip():
        return False, None
    if loose_quantity(raw):
        return True, None                        # número fora de uma forma de lote: conferir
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
                if re.search(r"\b(?:booster box|bundle|etb|elite|blister|tin)\b", low):
                    continue
                if _Q_HOLDER_RE.search(low):         # "Starter Deck x 10 Packs", "Illustration Box x 10 Packs"
                    return True, None
            # "***5 boxes***": destaque de ESTOQUE do anúncio, não N unidades vendidas.
            if low[:m.start(1)].rstrip().endswith("*"):
                return True, None
            multiples[m.start(1)] = units
    lead = _Q_LEAD_LOT_RE.match(low)
    if lead and int(lead[1]) > 1 and (re.fullmatch(_Q_BOX, lead["nome"]) or not _Q_HOLDER_RE.search(low)):
        # "2 Surging Sparks Booster Boxes", "10 Surging Sparks Booster Packs"
        multiples[lead.start(1)] = int(lead[1])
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
    if _LOT_TOKEN_RE.search(low) or leftover_quantity(low):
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
            if k in ("id", "name", "product_type", "era_umbrella", "set_code", "pack_count"):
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
        "set_code": get("set_code", "") or "",
        "pack_count": int(get("pack_count", 0) or 0),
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
        one = re.sub(r"\b(box|bundle|blister|etb|tin|display|pack)(?:es|s)\b", r"\1", norm)      # "2 Booster Boxes"
        if one == norm or not any(_has(one, x) for x in t["type_terms"]) or not detect_lot(title)[0]:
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
    if sold_only_reject(title, norm, t, foreign):
        return False
    # Lote com quantidade escrita fica FORA do preço de referência (Diretor, 25/12): não se divide por unidade.
    lot, units = detect_lot(title)      # no SKU de case, "Case" sozinho vem como lote sem contagem: não é quantidade
    if lot and (units or not t["product_type"].endswith("Case")):
        return False
    own = [t["product_type"], t["set_name"], t["set_code"], *t["set_terms"], *t["type_terms"], *t["requires_terms"]]
    return not extra_words(title, t["id"], t["name"], own, t["set_code"], t["pack_count"])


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
# Outra edição ou versão do mesmo produto fica fora da mediana e da liquidez; cede quando está no nome do SKU.
SOLD_EDITION_TERMS = ("1st edition", "first edition", "1a edicao", "shadowless", "unlimited", "pokemon center",
                      "exclusive")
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
                 "build and battle": "build battle",   # "Build and Battle" = "Build & Battle"
                 "exclusive": "pokemon center"}        # o ETB Pokemon Center é o exclusivo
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
    if VARIATION_RE.search(title):
        return True
    terms = SOLD_CONDITION_TERMS + SOLD_COMBO_TERMS + SOLD_SINGLE_TERMS + SOLD_EDITION_TERMS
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
