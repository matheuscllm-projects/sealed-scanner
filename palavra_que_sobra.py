"""Palavra que sobra = a conferir. Arquivo IGUAL em todos os scanners (o teste acompanha; mude nos dois lugares).

Regra (24/12/2026): compara as palavras do anúncio com as do produto de referência, nos dois sentidos. Palavra que só
um lado tem é versão que ninguém confirmou. As listas daqui só dizem o que é NEUTRO ou SINÔNIMO, nunca o que é dúvida:
palavra desconhecida cai sozinha em "a conferir"."""
from __future__ import annotations

import re
import unicodedata

# Grafias da mesma coisa, na ordem: a forma longa antes da curta. Valem sobre o texto já dobrado (sem acento, minúsculo).
_SAME = tuple((re.compile(p), w) for p, w in (
    (r"\bpre[\s-]*(?:venda|order|sale)\b", " "),                                   # condição de venda, não versão
    (r"♀|\b(?:female|femea)\b|(?<=\bnidoran)\s*\(?\bf\b", " female "),
    (r"♂|\b(?:male|macho)\b|(?<=\bnidoran)\s*\(?\bm\b", " male "),
    (r"\bnon[\s-]*rev(?:erse)?\b[\s-]*(?:holo\w*|foil)?", " nonreverse "),
    (r"\b(?:non|not|no|nao|sem)[\s-]*(?:holo(?:foil|graphic|grafica)?|foil)\b", " nonholo "),
    (r"\b(?:reverse|rev|rvs|r)\b[\s./-]*(?:holo(?:foil|graphic)?|foil)\b|\brev(?:erse)?(?:holo|foil)\b|\br\s*/\s*h\b|\brh\b|\brvs\b|\brev\b", " reverse "),
    (r"\bholo[\s-]*foil\b|\bholographic\b|\bholografica\b|\bfoil\b", " holo "),
    (r"\b(?:1st|first|1a|1o|primeira)[\s-]*(?:edition|edicao|ed)\b", " firstedition "),
    (r"\b(master|poke|great|ultra|quick|dusk|friend|love|premier|luxury)[\s-]*ball\b(?:[\s-]*(?:pattern|padrao))?", r" \1ball "),
    (r"\bbola mestre\b", " masterball "),
    (r"\bpre[\s-]*release\b", " prerelease "),
    (r"\b(?:alternat(?:e|ive)|alt)[\s-]*art\b", " altart "),
    (r"\bfull[\s-]*art\b", " fullart "),
    (r"\bstamp(?:ed)?\b", " stamp "),
    (r"\boversized?\b", " jumbo "),
    (r"\bchampionships\b", " championship "),
))
# "#2.2", "v2", "v.2", "ver. 2", "version 2", "print 2": um identificador inteiro. "V 074" (carta V) e "PSA 9.5" (nota) não são.
_VERSION_ID = re.compile(r"#\s?(\d+\.\d+)\b|\bv\.?(\d{1,2}(?:\.\d+)?)\b|\b(?:ver|version|versao|variant|variation|print)\b\.?\s*#?(\d{1,2}(?:\.\d+)?)\b(?!\s*/)")
FINISH = frozenset({"reverse", "nonreverse", "holo", "nonholo", "normal", "regular"})     # quem decide é a regra de acabamento
NEUTRAL = frozenset("pokemon tcg card cards carta cartas trading game the of and a o de da do nm near mint english ingles en eng".split())
# Só descreve raridade ou arte. O vendedor quase nunca escreve; do lado do produto não é dúvida se o número só tem um produto.
ART = frozenset("altart fullart art secret special illustration rare super ultra hyper double shiny rainbow gallery common uncommon sr sar sir ar ir ur hr sec spr".split())
_YEAR = re.compile(r"(?:19[89]|20[0-4])\d")
_COUNTED = re.compile(r"\w+ball|stamp")      # "Master Ball (Master Ball)": a carta e o padrão têm o mesmo nome


def _fold(text) -> str:
    t = unicodedata.normalize("NFKD", str(text or "").replace("ª", "a").replace("º", "o"))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return re.sub(r"['’`]", "", t)


def words(text) -> list[str]:
    """Palavras do texto, com sinônimos numa forma só e número sem zero à esquerda."""
    t = _VERSION_ID.sub(lambda m: f" versao{next(g for g in m.groups() if g).replace('.', 'p')} ", _fold(text))
    for rx, word in _SAME:
        t = rx.sub(word, t)
    return [re.sub(r"(?<!\d)0+(?=\d)", "", w) for w in re.findall(r"[^\W_]+", t)]


def finishes(text) -> set[str]:
    """Acabamentos que o texto cita ("reverse", "holo", "nonholo"...). Vale para rótulo, título e produto."""
    return FINISH & set(words(text))


def leftover(title, product, neutral="", only_product=False) -> tuple[list[str], list[str]]:
    """(só no anúncio, só no produto). ``neutral``: o que o repositório sabe que não é versão naquela oferta
    (edição, set, número, código, idioma, condição); vale para os dois lados. Vazio dos dois lados = mesma versão.
    ``only_product``: True só quando o número COMPLETO da carta bate e nenhum outro produto da mesma edição tem esse número;
    aí raridade e arte que só o produto diz não sobram. Padrão e tiragem (Master Ball, Staff, 1st Edition…) sobram sempre.
    Ano: neutro quando só um lado traz; anos diferentes nos dois lados sobram."""
    ok = NEUTRAL | FINISH | set(words(neutral))

    def keep(ws):
        out = set()
        for w in set(ws):
            if _YEAR.fullmatch(w) or re.fullmatch(r"\d{6,}", w):       # ano (abaixo) e número de certificado
                continue
            n = ws.count(w) if _COUNTED.fullmatch(w) else 1
            out |= {(w, i) for i in range(n) if i or w not in ok}
        return out
    ta, tb = words(title), words(product)
    a, b = keep(ta), keep(tb)
    ya, yb = ({w for w in ws if _YEAR.fullmatch(w) and w not in ok} for ws in (ta, tb))
    if ya and yb and ya != yb:
        a, b = a | {(y, 0) for y in ya}, b | {(y, 0) for y in yb}
    return sorted({w for w, _ in a - b}), sorted({w for w, _ in b - a if not (only_product and w in ART)})
