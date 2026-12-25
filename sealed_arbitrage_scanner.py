#!/usr/bin/env python3
"""
TCG Sealed Arbitrage Scanner

Brasil (Liga Pokémon) -> EUA (TCGPlayer). Produtos selados Pokémon TCG.

Pergunta que o scanner responde:
  "Esse produto selado comprado no Brasil, por esse preço, ainda dá lucro
   se revendido nos EUA pelo preço do TCGPlayer, depois de taxas conservadoras?"

Módulo core (matcher + margem + classificação) e runner single-source.
  Todos os adapters são operacionais: liga (liga_adapter.py, Chrome real via
  patchright — a Liga responde 403 a IP de datacenter, então roda LOCAL),
  olx, mercadolivre e amazon. O fluxo de PRODUÇÃO é o orquestrador
  run_all_sources.py (saída canônica results/unified_<stamp>/, lida por
  scripts/snapshot.py); este standalone serve para debug de uma fonte
  isolada ou para o mock.

Uso:
  python sealed_arbitrage_scanner.py                 # roda sobre mock_data/
  python sealed_arbitrage_scanner.py --source mock
  python sealed_arbitrage_scanner.py --source liga   # 1 fonte, debug local

Saída (por-bucket; NÃO é a saída canônica — snapshot.py não a lê por default):
  results/<timestamp>/
    real_opportunities.csv   oportunidades GREEN
    review_required.csv      YELLOW + matches ambíguos
    rejected.csv             sem match / sem referência / margem ruim
    sealed_scan_<timestamp>.xlsx   tudo acima + premissas + summary

Princípios:
  - Nunca inventar preço. Sem referência US -> rejeitado, não estimado.
  - Cada scan é fresco: diretório novo por execução, nada de misturar runs.
  - Premissas (câmbio, taxas) sempre impressas no relatório.

Exit codes:
  0  run saudável (com ou sem oportunidades)
  1  nenhum anúncio carregado (fonte provavelmente quebrada)
  2  erro de configuração (arquivo faltando / inválido)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from palavra_que_sobra import leftover

try:
    import yaml
except ImportError:
    print("ERRO: PyYAML não instalado. Rode: pip install -r requirements.txt")
    sys.exit(2)

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib.errors import SourceBlockedError

# ── Perfis por JOGO ─────────────────────────────────────────────────────────
# Um perfil = arquivos de DADOS (config + registry + referências) + raiz de
# resultados própria. O pipeline (matcher/margem/classificação) é o MESMO para
# todos os jogos — zero condicional de jogo na lógica (precedente da frota:
# isolamento por dados, não por fork de código). Pokémon = arquivos históricos
# na raiz de sempre; jogo novo = subpasta própria em results/ (o snapshot de um
# jogo NUNCA pega run do outro).
GAME_PROFILES: dict[str, dict] = {
    "pokemon": {
        "config": "config.yaml",
        "registry": "sku_registry.yaml",
        "results_subdir": "",          # results/ (histórico, inalterado)
        "tag": "pokemon",
        "label": "Pokémon",
    },
    "onepiece": {
        "config": "config_onepiece.yaml",
        "registry": "sku_registry_onepiece.yaml",
        "results_subdir": "onepiece",  # results/onepiece/
        "tag": "onepiece",
        "label": "One Piece",
    },
}


def resolve_game(args, config: dict | None = None) -> str:
    """Jogo do run: --game > config['game'] > 'pokemon'. `getattr` defensivo —
    Namespaces antigos (testes/chamadas programáticas) não têm o atributo."""
    game = getattr(args, "game", None) or (config or {}).get("game") or "pokemon"
    return game if game in GAME_PROFILES else "pokemon"


def resolve_cli_game(args) -> str:
    """Jogo efetivo na ENTRADA do CLI: --game explícito > `game:` do --config
    explícito > 'pokemon'. Sem isto, o default "pokemon" do argparse tornava o
    `game:` do config letra morta: `--config config_onepiece.yaml` sem --game
    carregava config OP com registry Pokémon e gravava em results/ (raiz
    Pokémon) — contaminação cross-game (review do PR #75). Conflito explícito
    entre --game e o `game:` do config = SystemExit; nunca roda perfil misto."""
    cfg_game = None
    cfg_path = getattr(args, "config", None)
    if cfg_path:
        cfg_game = (load_yaml(Path(cfg_path), "config.yaml") or {}).get("game")
    flag = getattr(args, "game", None)
    if flag and cfg_game and cfg_game in GAME_PROFILES and flag != cfg_game:
        raise SystemExit(
            f"--game {flag} conflita com `game: {cfg_game}` do config {cfg_path} — "
            "escolha um perfil só (mistura cross-game é proibida)."
        )
    game = flag or cfg_game or "pokemon"
    return game if game in GAME_PROFILES else "pokemon"


def results_root_for(game: str, script_dir: Path) -> Path:
    sub = GAME_PROFILES[game]["results_subdir"]
    return script_dir / "results" / sub if sub else script_dir / "results"


# Idiomas não-ingleses que invalidam o match (vendemos EN no TCGPlayer).
# Siglas e idiomas que nenhum exclude_terms do registry cobre: barram o match.
NON_EN_CODE_TOKENS = ("jp", "jap", "jpn", "kor", "thai", "tailandes", "tailandesa",
                      "indonesio", "indonesia")
NON_EN_LANGUAGE_TOKENS = ("japones", "japonesa", "coreano", "coreana", "chines",
                          "chinesa") + NON_EN_CODE_TOKENS
# Prova de que o anúncio é da edição em inglês (scope.confirm_english_sources).
_ENGLISH_RE = re.compile(r"\b(?:ingles|inglesa|english|ing|eng|en)\b")
# Padrão de numeração de carta avulsa, ex.: "238/191".
CARD_NUMBER_RE = re.compile(r"(?<![\d/])\d{1,3}\s*/\s*\d{1,3}\b(?!\s*/\s*\d)")   # "08/11/2024" é data
VARIATION_RE = re.compile(r"#\s?\d+\.\d")   # "#2.2" é um identificador inteiro: os leitores de quantidade o pulam


# --------------------------------------------------------------------------
# Normalização
# --------------------------------------------------------------------------
def normalize(text: str) -> str:
    """minúsculas, acentos removidos, pontuação -> espaço, espaços colapsados.

    "Booster Box Surging Sparks (Inglês)" -> "booster box surging sparks ingles"
    """
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    cleaned = "".join(c if c.isalnum() else " " for c in stripped.lower())
    return " ".join(cleaned.split())


def contains_term(haystack_norm: str, term: str) -> bool:
    """Match de termo por palavra inteira (evita 'tin' casar dentro de 'trainer')."""
    return f" {normalize(term)} " in f" {haystack_norm} "


# Sinais FORTES de carta avulsa (single) — fora do escopo de selado. Um single
# cujo título cita o set + o tipo do box de origem (ex.: "Eevee SVP 173 –
# Prismatic Evolutions – Elite Trainer Box Promo - Single Card") casava com o
# SKU do box e gerava MARGEM FANTASMA (preço da carta vs preço do box → +272%).
# Estes sinais são impossíveis em produto selado legítimo, então um título que
# os exibe NÃO deve casar com nenhum SKU (rejeitado antes do match).
# NB: "single" sozinho é proibido aqui — existe "Sealed Single Booster Pack".
_SINGLE_CARD_TOKENS = (
    "single card",          # EN explícito (caso Eevee)
    "carta avulsa", "cartas avulsas", "carta unica", "cartas unicas",  # PT
)
# "SVP <n>" = Scarlet & Violet Promo: numeração de carta promo avulsa, nunca selado.
_PROMO_SINGLE_RE = re.compile(r"\bsvp\s*\d+\b")
# Só a carta que veio na caixa ("Mega Latias ex Box Jumbo Card Only"): casava a caixa lacrada.
# UMA regra para compra, venda e anúncio ativo. Primeiro saem do título os "only" que falam de
# idioma, negação, estoque ou preço; o "only" que sobrar encostado na carta é carta avulsa.
_ONLY = r"(?:only|just|so|somente|apenas)"
_EXTRA_CARD = r"(?:jumbos?|promos?|oversized?|giant)"
_ANY_CARD = rf"(?:{_EXTRA_CARD}|cards?|cartas?)"
_OTHER_ONLY_RE = re.compile(
    r"\b(?:english|eng|en|ingles)(?: (?:cards|version|language|edition))? ?\W? ?only\b"
    rf"|(?P<depois>\b(?:only|just|so|somente|apenas)[ *]+(?:in |em )?(?:english|ingles)\b(?! {_ANY_CARD}\b)"
    r"|\bonly (?:(?:available|sold) (?:at|in|from)|at)\b)"
    rf"|\b(?:not|nao|nao e) {_ONLY}\b"
    rf"|\b{_ONLY} (?:us|r)?\$ ?\d[\d.,]*")
_STOCK_LEFT = r"(?:left|remaining|available|in stock|more|per|restantes?|disponive(?:l|is)|em estoque)"
_STOCK_NOUN = (r"(?:(?:factory|sealed|new|ex|booster) ){0,3}(?:box(?:es)?|etbs?|tins?|packs?|blisters?|bundles?"
               r"|units?|items?|pcs?|pieces?|cop(?:y|ies)|sets?|caixas?|unidades?)")
_ONLY_STOCK_RE = re.compile(
    rf"\b{_ONLY} (?:\d{{1,3}}|one|two|three|a few|few|uma?) (?:(?P<noun>{_STOCK_NOUN})\b(?: {_STOCK_LEFT}\b)?|{_STOCK_LEFT}\b)")
_BRINGS_CARD_RE = re.compile(r"\b(?:with|com|includes?|including|inclui)\b|\b[wc]/|\+")
# Entre o "only" e a carta cabe o nome dela ("Only the Mega Latias Jumbo Card"), nunca outro produto.
_CARD_NAME = (r"(?:(?!(?:box|etb|elite|tin|bundle|blister|pack|booster|collection|with|w|at|in|on|for|from|has|"
              r"left|available|released|arrived)\b)\w+[ -]){0,4}?")
_ONLY_CARD_RE = re.compile(
    rf"\b{_ANY_CARD}\W*(?:only|somente|apenas)\b"
    rf"|(?<!with )(?<!includes )(?<!com )\b{_ONLY}[ *:-]+(?:{_CARD_NAME}(?:{_EXTRA_CARD}|card|carta)"
    rf"|(?:(?:the|as|os) {_CARD_NAME})?(?:cards|cartas))\b")   # "Only English Cards" é idioma


def plain_lower(title: str) -> str:
    """Minúsculas, sem acento e com espaço simples; a pontuação fica (ao contrário de normalize)."""
    low = unicodedata.normalize("NFKD", (title or "").lower())
    return " ".join("".join(c for c in low if not unicodedata.combining(c)).split())


def drop_stock(title: str) -> str:
    """Tira o aviso de estoque ("Only 1 Box Left"). "Jumbo Card Only 1 Left", sem separador
    nem "with", é ambíguo: fica, e conta como carta."""
    low = plain_lower(title)
    brings = _BRINGS_CARD_RE.search(low)
    return _ONLY_STOCK_RE.sub(
        lambda m: m.group(0) if not (brings or m["noun"])
        and re.search(rf"\b{_ANY_CARD} ?$", low[:m.start()]) else " , ", low)


def only_the_card(title: str) -> bool:
    """O anúncio vende só a carta que veio na caixa."""
    low = drop_stock(title)
    brings = _BRINGS_CARD_RE.search(low)
    # "Jumbo Card Only English/at Target", sem separador nem "with", é ambíguo: conta como carta.
    low = _OTHER_ONLY_RE.sub(
        lambda m: m.group(0) if m["depois"] and not brings
        and re.search(rf"\b{_ANY_CARD}[ *]*$", low[:m.start()]) else " , ", low)
    return bool(_ONLY_CARD_RE.search(" ".join(low.split())))


# Frase de propaganda ou de idioma com "only" perto de carta: pode ser a caixa lacrada.
_AD_ONLY_RE = re.compile(
    r"\bonly (?:way|chance|place|time)\b|\b(?:only|just) (?:the )?best\b(?: cards?\b)?"
    r"|\b(?:so|somente|apenas) cartas (?=(?:em )?ingles)")


def only_in_ad(title: str) -> bool:
    """O "only" que faria do anúncio só a carta está apenas na propaganda: na compra, conferir."""
    return only_the_card(title) and not only_the_card(_AD_ONLY_RE.sub(" , ", plain_lower(title)))


def looks_like_single_card(title: str) -> bool:
    """True se o título tem sinal forte de carta avulsa (single), fora do escopo.

    Cobre: 'single card' (EN), 'carta avulsa/única' (PT), código de promo
    'SVP 173', só a carta da caixa ('Jumbo Card Only') e numeração 'NNN/NNN' (CARD_NUMBER_RE). Viés conservador
    de scanner de COMPRA: na dúvida, rejeitar (falso-negativo = perde 1 deal;
    falso-positivo = deal fantasma que custa tempo/risco ao operador)."""
    norm = normalize(title)
    if any(tok in norm for tok in _SINGLE_CARD_TOKENS):
        return True
    if _PROMO_SINGLE_RE.search(norm) or (only_the_card(title) and not only_in_ad(title)):
        return True
    if CARD_NUMBER_RE.search(title):  # 'NNN/NNN' — a barra some na normalização
        return True
    return False


# Sinais de ACESSÓRIO puro (porta-cartas, playmat, toploader...) — fora do escopo
# de selado. Caso real (scan 2026-06-06, MercadoLivre): "Elite Trainer Box -
# Ascended Heroes - Acessórios" (R$95) casava ah-etb-en → +885% fantasma.
#
# ⚠️ TOKENS PROIBIDOS aqui (colidem com SKU selado curado — checado nos
# match-terms do registry 2026-06-06, NÃO só nos nomes):
#   - 'binder'/'fichario'/'album' → os 4 "Collection Box" (blk/wht/pre/mew) têm
#     type_term 'binder collection'; suas listagens BR usam "fichário"/"álbum".
#     Rejeitá-los barraria produto selado real.
#   - 'sleeve' → anúncio EN de pacote costuma dizer "Sleeved Booster Pack"
#     (26 SKUs 'Booster Pack' selados; rótulo corrigido em 2026-09-01).
#   - 'collection'/'box' → caixas seladas reais.
# (O "Fichário Binder" +440% do scan NÃO é acessório nem bug de dado: auditoria
#  2026-06-09 via tcgcsv confirmou que 502004 = "151 Binder Collection" e o
#  market US$241 é real (low US$236; produto out-of-print valorizado). Margens
#  com ROI >200% caem no guard `margem_anomala` p/ verificação manual do anúncio.)
_ACCESSORY_TOKENS = (
    "acessorio", "acessorios",   # acessório vendido à parte (viés conservador)
    "porta carta", "porta cartas", "porta card", "porta deck",
    "toploader", "top loader", "playmat", "tapete", "deck shield",
    "deck protector", "deck protetor",   # protetor de cartas avulso
)
# Pacote de SLEEVES (protetores de carta) vendido à parte — acessório, não selado.
# Caso real (scan 2026-06-26, MercadoLivre): "Sleeve Dragonite Etb Ascended Heroes
# (65 Sleeves)" R$64,50 casava ah-etb-en e dava +1600% (o guard margem_anomala
# pegava como RED, mas a oferta envenenava a entrega do grupo — virava a oferta de
# referência e escondia o ETB GREEN real). 'sleeve' nu é PROIBIDO aqui (colide com
# anúncio EN de pacote, "Sleeved Booster Pack" — 26 SKUs 'Booster Pack');
# um CONTADOR de sleeves ("65 Sleeves") é o
# sinal seguro: nenhum selado real diz "N sleeves" (o booster pack é 1 pacote —
# anúncio EN diz "sleeved", nunca "N sleeves").
_SLEEVE_PACK_RE = re.compile(r"\b\d+\s*sleeves?\b")


def looks_like_accessory(title: str) -> bool:
    """True se o título tem sinal forte de ACESSÓRIO puro (não-selado), fora do escopo.

    Mesmo viés conservador de scanner de COMPRA do `looks_like_single_card`.
    NÃO usa 'sleeve'/'binder'/'fichario'/'album'/'collection'/'box' (singular) —
    todos são (parte de) produtos selados reais neste registry. MAS um contador de
    sleeves ("65 sleeves") é pacote de protetores avulso = acessório."""
    norm = normalize(title)
    if _SLEEVE_PACK_RE.search(norm):
        return True
    return any(tok in norm for tok in _ACCESSORY_TOKENS)


# Sinais EXPLÍCITOS de produto ABERTO/USADO/INCOMPLETO — nunca é uma compra de
# selado. O scanner é SELADO-only (`scope.exclude`: Opened/Damaged), mas até
# 2026-06-21 NADA no código barrava isso — só funcionava porque Liga/OLX/ML são
# "new-first". Um box aberto/sem cartas casado a um SKU selado = margem fantasma.
# Rejeição GLOBAL (todas as fontes): validado zero-regressão (0 de 818 matches
# reais têm qualquer destes tokens). Viés conservador de COMPRA: na dúvida, barrar.
_USED_TOKENS = (
    "usado", "usada", "usados", "usadas", "aberto", "aberta", "abertos", "abertas",
    "sem cartas", "sem lacre", "sem o lacre", "sem plastico", "sem o plastico",
    "sem booster", "sem boosters", "sem os boosters", "so a caixa", "somente a caixa",
    "apenas a caixa", "vazio", "vazia", "incompleto", "incompleta",
    "destrocado", "destrocada", "danificado", "danificada",
)
# Sinais EXPLÍCITOS de LACRE — prova positiva de selado. Exigidos só para fontes
# `sealed_only` (marketplaces secondhand-first, ex.: Enjoei), onde o default tem
# de ser "usado até provar lacre". Fontes new-first NÃO exigem (Liga/OLX/ML novos
# raramente escrevem "lacrado") — manter o default inalterado = zero regressão.
_SEALED_TOKENS = (
    "lacrado", "lacrada", "lacrados", "lacradas", "selado", "selada", "selados",
    "seladas", "sealed", "factory sealed", "novo lacrado", "nova lacrada",
    "lacre", "lacre de fabrica", "com lacre",   # substantivo (NB: "sem lacre" cai antes no gate de usado)
)


def looks_used(title: str) -> bool:
    """True se o título sinaliza produto ABERTO/USADO/INCOMPLETO (fora do escopo)."""
    norm = normalize(title)
    return any(contains_term(norm, tok) for tok in _USED_TOKENS)


def looks_sealed(title: str) -> bool:
    """True se o título tem prova POSITIVA de lacre (lacrado/selado/sealed)."""
    norm = normalize(title)
    return any(contains_term(norm, tok) for tok in _SEALED_TOKENS)


# Títulos que casam o produto certo mas não são ele inteiro, novo e original (2026-12-22).
# Negação ("sem amassados", "não é réplica") é retirada antes de procurar.
_DEFECT = r"amassad\w*|avaria\w*|rasgad\w*|furad\w*|defeitos?"
_FAKE = (r"re ?lacrad\w*|re ?sealed|repack\w*|reembalad\w*|replicas?|falsificad\w*|falsos?|fake|"
         r"prox(?:y|ies)|fan ?made")
_NEGATED_RE = re.compile(
    rf"\b(?:sem|nao|nunca|zero)(?: (?:e|eh|foi|ha|tem|esta|nenhum|nenhuma|qualquer))* (?:{_DEFECT}|{_FAKE})\b")
_FAKE_RE = re.compile(rf"\b(?:{_FAKE}|nao (?:e |eh )?(?:original|oficial|licenciad\w*))\b")
_HALF_RE = re.compile(
    r"\b(?:meia|meio|half|metade)(?: (?:de|da|do|uma?|booster|elite trainer))* (?:caixa|box|display|case|etb)\b")
# Fração ou "half" em qualquer ponto do título; de preço ou frete ("1/2 off") não é parte da caixa.
_HALF_SYMBOL_RE = re.compile(
    r"(?:½|¼|(?<![\d/.,])(?:1\s*/\s*[234]|0[.,]5)(?![\d/])|\b(?:half|quarter[\s-]+box)\b|\bmeia\b(?![\s-]*(?:noite|lua)\b))"
    r"(?![\s-]*(?:price|off|shipping|dias|days|cm)\b)")
_DEFECT_RE = re.compile(rf"\b(?:{_DEFECT})\b")
# "pré-venda" ≠ "pré-lançamento": Kit de Pré-Lançamento é produto (Build & Battle).
_PRESALE_RE = re.compile(r"\b(?:pre ?vendas?|pre ?sale|pre ?orders?|(?:pre|sob) ?encomendas?|reserva antecipada)\b")
_CASE_RE = re.compile(r"\bcases?\b|\bacrilic[oa]s?\b")
_LOT_RE = re.compile(
    r"\blotes?\b|\bkits? (?:com |de )?\d+\b|\bx[2-9]\b|(?<!em )\b[2-9]x\b(?! (?:sem juros|de r))|"
    r"\b(?:[2-9]|1[0-2]) (?:etbs|caixas|boxes|displays|bundles|blisters|unidades|unid)\b"
    r"(?! (?:disponiveis|em estoque))")
_BOOSTER_COUNT_RE = re.compile(r"\b(\d+) (?:boosters|packs|pacotes|pacotinhos|envelopes)\b")   # plural: "Vol. 2 Booster Box"
_MIN_PACKS_IN_BOX = 24   # One Piece; Pokémon tem 36
# Números que não são quantidade do anúncio: parcela, estoque, código de coleção e os sets 151 e Two Legends.
# "SV 24 Sleeved Boosters" (código solto, seguido de plural) continua sendo contagem.
PACK_ADJECTIVES = (r"(?:(?:mini|sleeved|factory|sealed|new|english|unopened|individual|loose|pokemon|tcg|booster)"
                   r"[\s-]+){0,5}")
_NOT_QUANTITY_RE = re.compile(
    r"\b\d{1,2}\s*x\s*(?:(?:de\s+)?(?:r\$|\d+,\d\d\b)|de\s+\d|s/|(?:sem|com)\s+juros|no\s+cartao)"
    r"|\b(?:em|ate|parcel\w*)\s+(?:(?:em|ate)\s+)*\d{1,2}\s*x\b(?!\s*(?:sleeved|booster|pack|blister|pacote))"
    r"|\b\d+\s+(?:\w+\s+)?(?:disponive(?:l|is)|em estoque|left|remaining)\b|\b\d+\s+(?:available|in stock)\b"
    r"|\b(?:op|eb|prb|st|sv|me)(?:-?\d{1,2}|\s+\d{1,2}(?![\s-]+" + PACK_ADJECTIVES +
    r"(?:packs|boosters|boxes|etbs|tins|blisters|bundles|decks)\b))(?:\.\d)?\b|\b151\b|\btwo legends\b"
    r"|\b(?:art|complete|full|my) collection\b")      # fala da coleção, não do produto "Premium Collection"


def quantity_text(title: str) -> str:
    """Título pronto para ler quantidade. O mesmo para a venda (detect_lot) e para a compra."""
    return _NOT_QUANTITY_RE.sub(" ", plain_lower(title))


_PACK_UNITS_RE = re.compile(
    r"\b(\d+) (?:sleeved )?(?:boosters|packs|pacotes|pacotinhos|envelopes|blisters|unidades|unid)\b")


def several_packs_for_one(title: str, sku) -> bool:
    """O SKU é de 1 pacote e o título fala em vários: a referência de 1 não serve.
    Usa a mesma detecção de lote das vendas, mais as contagens em português."""
    ptype = (sku.product_type or "").strip().lower()
    if not (ptype.endswith("booster pack") or ptype == "vintage pack"
            or (ptype == "blister" and sku.pack_count == 1)):
        return False
    from lib.sold_importers import detect_lot, drop_neutral, pack_counts   # tardio: sold_importers importa este módulo
    clean = quantity_text(drop_neutral(title))
    return (detect_lot(title)[0] or any(n > 1 for _, n in pack_counts(clean))
            or any(int(m.group(1)) > 1 for m in _PACK_UNITS_RE.finditer(normalize(clean))))


def fake_or_partial(title: str) -> tuple[str, str] | None:
    """(motivo, risco) quando o título diz que não é o produto original e inteiro; senão None."""
    norm = _NEGATED_RE.sub(" ", normalize(title))
    if _FAKE_RE.search(norm):
        return "relacrado_ou_replica", "Título diz que é relacrado, reembalado ou não original"
    if _HALF_RE.search(norm) or _HALF_SYMBOL_RE.search((title or "").lower()):
        return "parte_do_produto", "Título diz que é só parte da caixa (meia caixa)"
    return None


# Palavra sozinha que muda o que se vende (quantidade, condição, idioma, edição ou disponibilidade) sem as
# travas de cima saberem como (24/12/2026). Cede quando faz parte do próprio produto.
_LONE_TERM_RE = re.compile(
    r"\b(?:em pt|deutsch|seminovo|custom|personalizad[oa]|encomenda|reserva|kit|combo|par|meio|fracao|sem pacotes|"
    r"1 pacote|avulso|avulsa|mini|display|sorteio|rifa|aluguel|1a edicao|1st edition|shadowless|pokemon center|"
    r"costco|sam ?s club|sams club|exclusiv[oa])\b")


def lone_term(norm: str, sku) -> str | None:
    own = normalize(" ".join(map(str, [sku.name, sku.product_type, *sku.set_terms, *sku.type_terms,
                                       *sku.requires_terms])))
    if "booster box" in (sku.product_type or "").lower():
        own += " display"                                   # caixa de boosters = "display"
    if "build battle" in normalize(sku.product_type or ""):
        own += " kit"                                       # "Kit Pré-Lançamento" é o nome na Liga
    return next((t for t in _LONE_TERM_RE.findall(norm) if not contains_term(own, t)), None)


# Palavra que sobra no anúncio (`palavra_que_sobra.py`): o que o anúncio diz e o nome do produto não. Aqui ficam só os
# NEUTROS; decide a compra (a conferir) e a venda ou o anúncio de referência (fora da mediana), por `extra_words`.
# Texto de vendedor e de frete. Palavra de TIPO, recipiente ou SÉRIE não entra: só é neutra quando é do próprio SKU.
_NEUTRAL_SELLER = (
    "selado selada lacrado lacrada sealed factory new novo nova nwt mint brand original oficial official authentic genuine "
    "ship ships shipping shiping shipped tracked free frete gratis fast ready in hand usa us r w reais stock estoque pronta "
    "entrega envio imediato tcg pokemon onepiece one piece game card cards trading english ingles ing en eng "
    "and with com para por de do da e the of colecionavel edicao vol volume unidade un 1 jogo estampas ilustradas cartas")
# Tradução ou sinônimo do tipo DAQUELE SKU (o nome, o product_type e os termos dele já são neutros).
_TYPE_SYNONYMS = {
    "booster box": "booster boosters box caixa display",
    "extra booster box": "booster boosters box caixa display",
    "booster pack": "booster pack pacote",
    "extra booster pack": "booster pack pacote",
    "sleeved booster pack": "booster pack pacote",
    "vintage pack": "booster pack pacote",
    "booster bundle": "booster boosters",
    "elite trainer box": "elite trainer box etb caixa treinador avancado",
    "blister": "blister booster boosters pack packs pacote pacotes",
    "build battle box": "build battle box caixa kit pre lancamento prerelease",
    "mini tin": "lata",
    "mini tin display": "lata display",
    "tin": "lata",
}
_SERIES_WORDS = {
    "SVI PAL OBF MEW PAR PAF TEF TWM SFA SCR SSP PRE JTG DRI BLK WHT": "sv scarlet violet escarlate violeta",
    "SWSH8 SWSH10 SWSH12": "swsh sword shield espada escudo",
    "MEG PHF AH ASC PO CR PB": "me mega evolution evolucao megaevolucao megaevolucoes",
}
# "br"/"brasil" só como local de envio; "versão" só junto do idioma inglês. PT e PT-BR são idioma: nunca saem.
_SHIPPED_FROM_RE = re.compile(
    r"(?i)\b(?:envio|enviado|ships?|shipping|frete|entrega)(?:\W+(?:do|de|para|pra|from|to|todo|o))*\W+(?:brasil|brazil|br)\b")
_TERMS_OF_SALE_RE = re.compile(                 # parcela e estoque; vale sobre o texto de drop_neutral
    r"\b(?:\d{1,2} ?x )?(?:sem|com) juros\b|\bno cartao\b|\b\d+ (?:unidades?|un) (?:disponive(?:l|is)|em estoque)\b")
_ENGLISH_VERSION_RE = re.compile(r"(?i)\b(?:english version|vers[aã]o (?:em )?ingl[eê]s)\b")


def type_and_series_words(name: str, product_type: str, set_code: str) -> str:
    ptype = normalize(product_type)
    words = [_TYPE_SYNONYMS.get(ptype, "")]
    if "collection" in ptype:
        words.append("collection colecao")
    if "collection" in ptype or "box" in ptype.split():     # "Caixa Coleção Pôster", "Caixa Illustration Box"
        words.append("box caixa")
    if ptype == "blister":
        words += [word for count, word in (("2-pack", "duplo"), ("3-pack", "triplo")) if count in name.lower()]
    words += [series for codes, series in _SERIES_WORDS.items() if set_code in codes.split()]
    return " ".join(words)


# Número da coleção: neutro só quando é o do set do próprio SKU e vem junto do nome da série.
_SET_NUMBER = {"SVI": "1", "PAL": "2", "OBF": "3", "MEW": "3.5", "PAR": "4", "PAF": "4.5", "TEF": "5", "TWM": "6",
               "SFA": "6.5", "SCR": "7", "SSP": "8", "PRE": "8.5", "JTG": "9", "DRI": "10", "BLK": "10.5", "WHT": "10.5",
               "MEG": "1", "PHF": "2", "AH": "2.5", "ASC": "2.5", "PO": "3", "CR": "4", "PB": "5", "SWSH8": "8",
               "SWSH10": "10", "SWSH12": "12"}
_SERIES = (r"(?:sv|swsh|me|escarlate e violeta|scarlet (?:&|and) violet|megaevolu\w+|mega evolution|"
           r"espada e escudo|sword (?:&|and) shield)")
_SAID_ANYWAY_RE = re.compile(                      # "no shrink" continua dúvida
    r"(?i)(?<!no )(?<!not )(?<!sem )\b(?:(?:factory[ -])?shrink[ -]?wrap(?:ped)?|factory[ -]shrink)\b")
_ONE_PACK_RE = re.compile(r"(?i)\b(?:single|loose)\b(?=(?:\W+\w+){0,2}?\W+(?:pack|pacote)\b)")   # só em SKU de pacote avulso
_SERIES_CODE_RE = re.compile(r"(?i)\b(?:sv|swsh|me)-?0?(\d{1,2}(?:\.\d)?)\b")   # "SV10": drop_neutral o apaga


def extra_words(title: str, sku_id: str, name: str, own_terms, set_code: str = "", pack_count: int = 0) -> list[str]:
    """Palavras que só o anúncio tem: versão, personagem, quantidade, estado ou origem que o produto não diz."""
    from lib.sold_importers import detect_lot, drop_neutral, leftover_quantity   # tardio: sold_importers importa este módulo
    text = _ENGLISH_VERSION_RE.sub(" ", _SHIPPED_FROM_RE.sub(" ", _SAID_ANYWAY_RE.sub(" ", title)))
    if re.search(r"(?i)\bbooster pack\b", name):
        text = _ONE_PACK_RE.sub(" ", text)
    # "Promo Inside" é o conteúdo de fábrica de ETB e Build & Battle; promo com nome (o cadastro não registra qual vem) é dúvida
    if str(next(iter(own_terms), "")) in ("Elite Trainer Box", "Build & Battle Box"):
        text = re.sub(r"(?i)\bpromo(?: card)? inside\b", " ", text)
    number = _SET_NUMBER.get(set_code)
    other_sets = [m[0].lower() for m in _SERIES_CODE_RE.finditer(title) if m[1] != number]
    if number:
        text = re.sub(rf"(?i)\b{_SERIES}\s*[-–]?\s*0?{re.escape(number)}(?![.\d])(?!\s*(?:x\b|boosters|packs|pacotes|boxes|caixas))",
                      " ", text)
    if pack_count >= 2:       # "36 Packs" na caixa de 36 é o conteúdo; 1 no cadastro não é dado (há ETB com 1)
        text = re.sub(rf"(?i)(?<![\d/])\b(?:x\s?)?{pack_count}(?:ct\b|\s*(?:x\s*)?(?:boosters|(?:(?:sleeved|booster)[\s-]+)?(?:packs|pacotes))\b)",
                      " ", text)
    # número solto de um apelido do set ("megaevolução 2.5") não vale: "(2)" é quantidade
    terms = re.sub(r"(?<![\w-])\d+(?![\w-])", " ", " ".join(map(str, own_terms)))
    own = " ".join([name, sku_id.replace("-", " "), terms])
    if "pokemon center" in normalize(name):
        own += " exclusive"                                 # mesmo apelido de _NAME_ALIASES
    text = _TERMS_OF_SALE_RE.sub(" ", _NEGATED_RE.sub(" ", drop_neutral(text)))    # "sem amassados" não é defeito
    product_type = str(next(iter(own_terms), ""))           # quem chama põe o product_type primeiro
    found = leftover(text, name, f"{_NEUTRAL_SELLER} {own} {type_and_series_words(name, product_type, set_code)}")[0]
    if "boxes" in found and not detect_lot(title)[0] and not leftover_quantity(quantity_text(text)):
        found.remove("boxes")
    return found + [c for c in other_sets if c not in found and not contains_term(normalize(own), c)]


def title_doubt(title: str, sku) -> str | None:
    """Motivo para conferir o anúncio à mão antes de virar GREEN; None = título limpo.

    Cada trava cede quando a palavra faz parte do próprio produto (SKU de case ou display)."""
    norm = _NEGATED_RE.sub(" ", normalize(title))
    ptype = (sku.product_type or "").lower()
    if _PRESALE_RE.search(norm):
        return "Título fala em pré-venda ou encomenda: o produto só chega depois, e o preço pode mudar até lá"
    if only_in_ad(title):
        return "Título usa \"only\"/\"apenas\" perto de carta: pode ser só a carta, e não a caixa lacrada"
    if _DEFECT_RE.search(norm):
        return "Título fala em caixa amassada ou com defeito: vale menos que a referência"
    if VARIATION_RE.search(title):
        return "Título traz uma variação numerada (\"#2.2\"): pode não ser o produto da referência"
    if not re.search(r"\b(?:case|display)\b", ptype):
        if _CASE_RE.search(norm):
            return "Título fala em case: pode ser só o protetor de acrílico, ou a caixa fechada com várias"
        # "Booster Bundle (x6 Packs)" descreve o conteúdo; num pacote avulso é lote.
        units = normalize(quantity_text(title))
        if "pack" not in ptype:
            units = re.sub(r"\bx?\d+ (?:boosters|packs|pacotes)\b", " ", units)
        if _LOT_RE.search(units):
            return "Título parece kit ou lote: o preço pode não ser de uma unidade inteira"
        from lib.sold_importers import drop_neutral, leftover_quantity     # tardio: sold_importers importa este módulo
        if "pack" not in ptype and leftover_quantity(quantity_text(drop_neutral(title))):
            return "Título tem quantidade ou fração além de uma unidade: o preço pode não ser o de uma"
    if ptype.endswith("booster box"):
        count = _BOOSTER_COUNT_RE.search(norm)
        if count and int(count.group(1)) < _MIN_PACKS_IN_BOX:
            return f"Título fala em {count.group(1)} pacotes, menos que uma caixa inteira"
    if term := lone_term(norm, sku):
        return f"Título diz \"{term}\": pode não ser o mesmo produto, quantidade ou condição da referência"
    side = ebay_side_terms(sku)
    own = [sku.product_type, *sku.set_terms, *sku.type_terms, *sku.requires_terms, *side["set_terms"],
           sku.set_name, sku.set_code]
    if extra := extra_words(title, sku.id, sku.name, own, sku.set_code, sku.pack_count):
        return f"Título diz o que o produto não diz ({', '.join(extra)}): pode ser outra versão, quantidade ou produto"
    return None


# --------------------------------------------------------------------------
# Config e registry
# --------------------------------------------------------------------------
def load_yaml(path: Path, label: str) -> dict:
    if not path.exists():
        print(f"ERRO: {label} não encontrado em {path}")
        sys.exit(2)
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        print(f"ERRO: {label} inválido ({path}): {exc}")
        sys.exit(2)
    if not isinstance(data, dict):
        print(f"ERRO: {label} ({path}) não é um mapeamento YAML.")
        sys.exit(2)
    return data


# --------------------------------------------------------------------------
# Câmbio USD->BRL — fetch automático com fallback
# --------------------------------------------------------------------------
def fetch_usd_brl() -> tuple[float | None, str]:
    """Busca cotação USD->BRL em fontes públicas (sem auth, free).

    Retorna (rate, source). rate=None se todas as fontes falharem.
    Tenta AwesomeAPI (BR, bid bancário) e depois open.er-api.com (backup).
    """
    import urllib.request
    import urllib.error

    sources = [
        (
            "AwesomeAPI",
            "https://economia.awesomeapi.com.br/last/USD-BRL",
            lambda d: float(d["USDBRL"]["bid"]),
        ),
        (
            "open.er-api.com",
            "https://open.er-api.com/v6/latest/USD",
            lambda d: float(d["rates"]["BRL"]),
        ),
    ]
    for name, url, extract in sources:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "sealed-scanner/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            rate = extract(payload)
            if rate and rate > 0:
                return rate, name
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
            continue
    return None, "todas as fontes falharam"


def resolve_fx_rate(config: dict) -> str:
    """Resolve cambio USD->BRL conforme config.currency.mode.

    mode=manual: usa config.currency.usd_brl direto.
    mode=fetch : tenta APIs publicas; se falhar, cai pra usd_brl manual.

    Mutates config["currency"]["usd_brl"] in-place quando fetch sucede.
    Retorna string descritiva pra log/relatorio.
    """
    currency = config.setdefault("currency", {})
    mode = (currency.get("mode") or "manual").lower()
    manual_value = currency.get("usd_brl")

    if mode != "fetch":
        return f"manual ({manual_value})"

    rate, source = fetch_usd_brl()
    if rate is None:
        print(f"  [fx] AVISO: fetch automatico falhou ({source}); usando fallback manual {manual_value}")
        return f"manual fallback ({manual_value}); fetch falhou"

    currency["usd_brl"] = rate
    return f"fetch via {source} ({rate:.4f})"


def load_json(path: Path, label: str) -> dict:
    if not path.exists():
        print(f"ERRO: {label} não encontrado em {path}")
        sys.exit(2)
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        print(f"ERRO: {label} inválido ({path}): {exc}")
        sys.exit(2)


def load_json_optional(path: Path) -> dict | None:
    """Como load_json, mas arquivo AUSENTE/ilegível é condição esperada -> None.

    Usado pela referência eBay (lado de venda, informativa): sem o arquivo o
    scan roda normal, só sem as colunas eBay — nunca sys.exit (o load_json
    clássico derrubaria o run por causa de um dado opcional)."""
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"  [aviso] referência opcional ilegível ({path}): {exc} — ignorada.")
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# Modelos
# --------------------------------------------------------------------------
@dataclass
class Sku:
    id: str
    name: str
    product_type: str
    set_name: str
    language: str
    set_terms: list[str]
    type_terms: list[str]
    exclude_terms: list[str]
    # Termos OBRIGATÓRIOS (todos precisam estar no título). Útil pra variantes
    # tipo Pokemon Center ETB — sem isso, ela colide com a ETB regular.
    requires_terms: list[str] = field(default_factory=list)
    # Quantidade típica de compra em lote (packs ≥24, boxes/ETBs = 1). Metadado do
    # registry; NÃO entra na classificação (custos operacionais ficam fora do scanner).
    bulk_qty: int = 1
    # Pacotes dentro do produto (registry); 0 = não informado.
    pack_count: int = 0
    set_code: str = ""
    # SKU "guarda-chuva de era": o set é o nome de uma ERA que prefixa títulos
    # dos sub-sets (ex.: "Mega Evolution" prefixa Perfect Order, Chaos Rising,
    # Ascended Heroes, Phantasmal Flames...). Quando um anúncio casa este SKU E
    # um SKU de sub-set (não-umbrella), o umbrella perde — o sub-set é mais
    # específico. Resolve o over-match da era genericamente, sem enumerar
    # sub-sets em exclude_terms (que vira whack-a-mole a cada set novo).
    era_umbrella: bool = False
    # Termos p/ título em INGLÊS: valem no eBay (build_ebay_reference e gate de
    # vendidos) e como alternativa a `match` no lado BR. Cada lista presente SUBSTITUI a de `match`;
    # `extra_exclude_terms` soma. Vazio = usa `match` nos dois lados.
    ebay_match: dict = field(default_factory=dict)
    ebay_query: str = ""      # busca no eBay; vazio = derivada do nome


def ebay_side_terms(sku) -> dict[str, list[str]]:
    """Termos que valem p/ um título do eBay: `ebay_match` por cima de `match`.

    Sem isto, SKU cujo `match` só tem termos em português ("desafio estratégico",
    "lupo") nunca casava nenhuma venda nem anúncio do eBay: ficava sem referência e
    todas as ofertas dele viravam RED (149 anúncios no scan de 2026-11-16)."""
    over = getattr(sku, "ebay_match", None) or {}
    out = {}
    for key in ("set_terms", "type_terms", "requires_terms", "exclude_terms"):
        base = over[key] if key in over else getattr(sku, key, None)
        out[key] = list(base or [])
    out["exclude_terms"] += list(over.get("extra_exclude_terms") or [])
    return out


@dataclass
class ScanRow:
    listing_id: str
    title_br: str
    source: str
    seller: str
    url: str
    price_brl: float
    qty_avail: int | None = None      # F1.5+: estoque disponível por vendedor (None se adapter não parseou)
    sku_id: str = ""
    sku_name: str = ""
    product_type: str = ""
    set_name: str = ""
    match_confidence: str = ""        # HIGH / REVIEW / NONE
    match_candidates: list[str] = field(default_factory=list)
    us_price_usd: float | None = None
    usd_brl: float | None = None
    us_price_brl: float | None = None
    gross_profit_brl: float | None = None
    total_margin_pct: float | None = None      # margem VENDA: (US - BR) / US -> filtro
    roi_pct: float | None = None               # ROI aquisição: (US - BR) / BR -> informativo
    deal_confidence: str = ""         # GREEN / YELLOW / RED
    bucket: str = ""                  # real_opportunities / review_required / rejected
    main_risk: str = ""
    recommended_action: str = ""
    reject_reason: str = ""
    # ── Lado de VENDA (eBay US via Probstein) — INFORMATIVO ──────────────
    # Preenchido por apply_ebay_reference() DEPOIS da classificação, a partir
    # do data/ebay_reference.json (menor anúncio ATIVO = pedida, não venda
    # realizada). NUNCA entra em deal_confidence/bucket/margem oficial.
    ebay_price_usd: float | None = None
    ebay_price_brl: float | None = None
    ebay_margin_pct: float | None = None   # (eBay_BRL - BR) / eBay_BRL — bruta, informativa
    ebay_url: str = ""
    ebay_status: str = ""             # ok / sem_referencia_ebay / status do builder
    # ── Referência de VENDA REALIZADA (classification_source: ebay_sold) ─────
    # `ref_kind`: venda_realizada (mediana 90d) ou bin_ativo_fallback (menor anúncio
    # ativo, pedida — nunca GREEN). `sold_url` = venda mais recente (ou o anúncio
    # ativo do fallback). TCGplayer vira informativo: tcg_ref_*.
    ref_kind: str = ""
    sold_n: int | None = None
    sold_last: str = ""
    sold_url: str = ""
    tcg_ref_usd: float | None = None
    tcg_ref_brl: float | None = None
    tcg_margin_pct: float | None = None
    readings_differ: bool = False     # o mesmo anúncio veio diferente em duas buscas
    doubt_kind: str = ""              # motivo contado na lista "A conferir"; vazio = linha certa
    notice: str = ""                  # aviso à vista (coluna "Aviso"): sai no CSV, no XLSX e no markdown


# Na dúvida, a oferta sai do cálculo de arbitragem (dono, 24/12/2026). O status é decidido aqui; as saídas leem.
def _para_conferir(row: "ScanRow", kind: str) -> None:
    row.deal_confidence, row.bucket, row.doubt_kind = "YELLOW", "review_required", kind


# Avisos à vista. Todo aviso novo entra em AVISOS: o teste exige que ele chegue às três saídas.
NOTICE_NO_SALES = "sem checagem de vendas"
NOTICE_NO_TCG = "sem comparação com o TCGplayer"
AVISOS = (NOTICE_NO_SALES, NOTICE_NO_TCG)
# Certa e com margem, mas fora das aprovadas (REGRA-A-CONFERIR, seções 2 e 3).
FORA_SEM_DUVIDA = ("referencia_nao_e_mercado", "checagem_de_vendas_nao_rodou")


def add_notice(row: "ScanRow", text: str) -> None:
    if text not in row.notice:
        row.notice = " · ".join(filter(None, (row.notice, text)))


def _fora_das_aprovadas(row: "ScanRow", reason: str, risk: str) -> None:
    row.deal_confidence, row.bucket, row.reject_reason = "RED", "rejected", reason
    row.main_risk, row.recommended_action = risk, "Conferir o preço de venda à mão antes de comprar"


def apply_sales_check(rows: list, ref_data: dict | None, config: dict) -> None:
    """Fora do modo `ebay_sold` não há checagem de vendas. Jogo sem fonte de vendas (One Piece) só aprova contra
    o preço de MERCADO do TCGplayer, com aviso; jogo que tem a fonte e não a rodou fica fora."""
    src = classification_reference_source(config)
    if src == "ebay_sold":
        return
    mercado = src == "tcg" and "marketPrice" in str((ref_data or {}).get("reference") or "")
    sem_fonte = config.get("game") == "onepiece"
    for row in rows:
        if row.deal_confidence != "GREEN":
            continue
        if not sem_fonte:
            _fora_das_aprovadas(row, "checagem_de_vendas_nao_rodou",
                                "A checagem de vendas deste jogo não rodou (referência sem venda realizada)")
        elif not mercado:
            _fora_das_aprovadas(row, "referencia_nao_e_mercado",
                                "Jogo sem fonte de vendas e a referência não é o preço de mercado do TCGplayer")
        else:
            add_notice(row, NOTICE_NO_SALES)


def approval_totals(rows: list) -> list[tuple[str, int]]:
    """Os dois totais separados das aprovadas."""
    ok = [r for r in rows if output_bucket(r) == "real_opportunities"]
    sem = sum(NOTICE_NO_SALES in r.notice for r in ok)
    return [("Aprovadas com vendas conferidas", len(ok) - sem), ("Aprovadas sem checagem de vendas", sem)]


def output_bucket(row: "ScanRow") -> str:
    """Balde de saída: linha em dúvida vai para "A conferir" seja qual for a cor dela."""
    return "review_required" if row.doubt_kind else row.bucket


def _is_regua(row: "ScanRow") -> bool:
    """Linha certa que só não alcançou o corte: régua não é dúvida, mas régua e dúvida é dúvida."""
    return (row.bucket == "rejected" and row.reject_reason in ("margem_total_abaixo_do_minimo", "poucas_vendas", *FORA_SEM_DUVIDA)
            and not row.doubt_kind)


def blank_doubts(rows: list) -> None:
    """Último passo do pipeline: linha a conferir fica com os dois preços, sem margem, ROI nem lucro."""
    for row in rows:
        if row.readings_differ and not row.doubt_kind:   # a 1ª leitura rejeitada não esconde a 2ª
            _para_conferir(row, "leituras diferentes do mesmo anúncio")
            row.main_risk = "O mesmo anúncio veio com título ou preço diferente em duas buscas"
        if row.doubt_kind:
            row.total_margin_pct = row.roi_pct = row.gross_profit_brl = None
            row.ebay_margin_pct = row.tcg_margin_pct = None


def count_doubts(rows: list) -> list[tuple[str, int]]:
    return Counter(r.doubt_kind for r in rows if r.doubt_kind).most_common()


# --------------------------------------------------------------------------
# Carregamento de anúncios (adapters)
# --------------------------------------------------------------------------
def load_listings(source: str, mock_path: Path, config: dict,
                  registry_raw: list[dict] | None = None) -> tuple[list[dict], str]:
    """Retorna (listings, descrição_da_fonte)."""
    if source == "mock":
        data = load_json(mock_path, "mock liga_listings.json")
        listings = data.get("listings", [])
        return listings, f"mock ({mock_path.name}, scanned_at={data.get('scanned_at', '?')})"

    if source == "liga":
        # Liga Pokémon via ScraperAPI (env SCRAPERAPI_KEY). Itera as
        # categorias em config.liga.categorias, baixa cada produto e
        # decodifica os preços anti-scraping via template matching.
        import liga_adapter
        listings = liga_adapter.fetch_listings(config)
        return listings, f"liga (ligapokemon.com.br via ScraperAPI, {len(listings)} listagens)"

    if source == "amazon":
        # Amazon BR: API pública acessível, busca por SKU. Sem CF, sem auth.
        import amazon_adapter
        listings = amazon_adapter.fetch_listings(config, registry_raw or [])
        return listings, f"amazon (amazon.com.br — busca ao vivo, {len(listings)} listagens)"

    if source == "olx":
        # OLX BR: __NEXT_DATA__ JSON embutido na busca, sem CF, sem auth.
        # Predomina PT-BR; o matcher filtra via exclude_terms.
        import olx_adapter
        listings = olx_adapter.fetch_listings(config, registry_raw or [])
        return listings, f"olx (olx.com.br/brasil — busca ao vivo, {len(listings)} listagens)"

    if source == "mercadolivre":
        # Mercado Livre BR: parser DOM/CSS (sem __NEXT_DATA__). Anti-bot próprio
        # do ML → firecrawl-first (proxy stealth + waitFor ~14s). Predomina
        # PT-BR/COPAG; o matcher filtra via exclude_terms.
        import mercadolivre_adapter
        listings = mercadolivre_adapter.fetch_listings(config, registry_raw or [])
        return listings, f"mercadolivre (mercadolivre.com.br — busca ao vivo, {len(listings)} listagens)"

    print(f"ERRO: fonte desconhecida '{source}'. Use 'mock', 'amazon', 'olx', 'mercadolivre' ou 'liga'.")
    sys.exit(2)


# --------------------------------------------------------------------------
# Matcher — registry curado
# --------------------------------------------------------------------------
def build_registry(registry_data: dict) -> list[Sku]:
    skus: list[Sku] = []
    for entry in registry_data.get("skus", []):
        match = entry.get("match", {})
        skus.append(Sku(
            id=entry["id"],
            name=entry.get("name", entry["id"]),
            product_type=entry.get("product_type", ""),
            set_name=entry.get("set", ""),
            set_code=entry.get("set_code", ""),
            language=entry.get("language", ""),
            set_terms=match.get("set_terms", []),
            type_terms=match.get("type_terms", []),
            exclude_terms=match.get("exclude_terms", []),
            requires_terms=match.get("requires_terms", []),
            bulk_qty=int(entry.get("bulk_qty", 1)),
            pack_count=int(entry.get("pack_count") or 0),
            era_umbrella=bool(entry.get("era_umbrella", False)),
            ebay_match=entry.get("ebay_match") or {},
            ebay_query=entry.get("ebay_query") or "",
        ))
    if not skus:
        print("ERRO: sku_registry.yaml não tem nenhum SKU.")
        sys.exit(2)
    return skus


def title_has_terms(norm: str, set_terms, type_terms, requires_terms, exclude_terms) -> bool:
    """set (qualquer) + tipo (qualquer) + requires (todos) - exclude (nenhum)."""
    return (any(contains_term(norm, t) for t in set_terms)
            and any(contains_term(norm, t) for t in type_terms)
            and all(contains_term(norm, t) for t in requires_terms or [])
            and not any(contains_term(norm, t) for t in exclude_terms))


def match_listing(title: str, registry: list[Sku], sealed_only: bool = False) -> list[Sku]:
    """SKUs candidatos: set_term casa E type_term casa E todos requires_term casam E nenhum exclude_term casa.

    `sealed_only=True` (fonte secondhand-first, ex.: Enjoei) exige PROVA de lacre
    no título — sem isso, 0 candidatos. Fontes new-first usam o default (False)."""
    # Guards de fora-de-escopo ANTES do match: este repo é SELADO-only (Amazon/
    # OLX/ML buscam só selado; Liga navega categorias de selado). Logo um single
    # ("Eevee SVP 173 ... ETB ... Single Card") ou um acessório ("ETB ...
    # Acessórios", "Fichário ... Binder") que vem como ruído do marketplace casaria
    # o SKU do box e geraria margem fantasma. Fora do escopo → 0 candidatos.
    if looks_like_single_card(title) or looks_like_accessory(title):
        return []
    # Produto explicitamente ABERTO/USADO/INCOMPLETO nunca é compra de selado
    # (rejeição global, validada zero-regressão).
    if looks_used(title) or fake_or_partial(title):
        return []
    # Fonte secondhand-first: "usado até provar lacre" — sem token de lacre, barra.
    if sealed_only and not looks_sealed(title):
        return []
    norm = normalize(title)
    if any(tok in NON_EN_CODE_TOKENS for tok in norm.split()):
        return []
    candidates: list[Sku] = []
    for sku in registry:
        if title_has_terms(norm, sku.set_terms, sku.type_terms,
                           sku.requires_terms, sku.exclude_terms):
            candidates.append(sku)
        elif sku.ebay_match and title_has_terms(norm, **ebay_side_terms(sku)):
            candidates.append(sku)      # anúncio BR com o nome em inglês

    # Regra do guarda-chuva de era: se um SKU umbrella (set = nome de era, ex.:
    # "Mega Evolution") casou junto com um SKU de sub-set mais específico
    # (ex.: Perfect Order), o umbrella perde. Título "Mega Evolution - Perfect
    # Order Booster Bundle" → po-bundle, não meg-bundle. Genérico: cobre qualquer
    # sub-set da era sem enumerá-los em exclude_terms. Só age quando há mistura;
    # um anúncio do set-base puro ("Mega Evolution Booster Bundle") casa só o
    # umbrella e é preservado.
    specific = [c for c in candidates if not c.era_umbrella]
    if specific and len(specific) < len(candidates):
        candidates = specific
    return candidates


# --------------------------------------------------------------------------
# Cálculo de margem (sobre a VENDA — regra da frota, scanners-commons 2026-11-24)
# --------------------------------------------------------------------------
def _parse_price(raw) -> float:
    """Preço malformado de UM anúncio não derruba o run: vira 0.0 e é barrado como
    RED. Selado roda SEM piso (filters.min_brazil_price_brl: 0), então quem pega o
    0.0 é o zero-guard de gross_margin (compra <= 0 -> 0.0) ->
    margem 0% < 30% -> RED `margem_total_abaixo_do_minimo` (nunca GREEN). Mesma
    degradação graciosa do qty e do SourceBlockedError."""
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def gross_margin(price_brl: float, ref_brl: float) -> float:
    """Margem VENDA = (referência - compra) / referência, em fração. É a que decide o
    corte. Compra ou referência <= 0 = sem margem (0.0), nunca 100%. As 9 casas tiram só
    o ruído de conta do computador (compra 70 / venda 100 = 0,30 exato)."""
    return round((ref_brl - price_brl) / ref_brl, 9) if price_brl > 0 and ref_brl > 0 else 0.0


def compute_margin(price_brl: float, us_usd: float, config: dict) -> dict:
    """Só margem BRUTA. Custos operacionais (taxas, frete, 3PL, lote) ficam FORA do
    scanner — o operador calcula por fora. O scanner NÃO computa margem líquida.

    `total_margin_pct` = margem sobre a venda (classifica). `roi_pct` = lucro sobre a
    compra, só informativo: nunca filtra, classifica nem ordena."""
    us_brl = us_usd * config["currency"]["usd_brl"]
    gross_profit = us_brl - price_brl
    valid = price_brl > 0 and us_brl > 0
    return {
        "us_price_brl": round(us_brl, 2),
        "gross_profit_brl": round(gross_profit, 2),
        "total_margin_pct": round(gross_margin(price_brl, us_brl), 4),
        "roi_pct": round(gross_profit / price_brl, 4) if valid else 0.0,
    }


def compute_ebay_margin(price_brl: float, ebay_usd: float, fx: float) -> tuple[float, float]:
    """(preço em R$, margem VENDA) contra uma referência INFORMATIVA (anúncio ativo
    do eBay ou TCGplayer). Mesma base e mesmo zero-guard de compute_margin."""
    ref_brl = ebay_usd * fx
    return round(ref_brl, 2), round(gross_margin(price_brl, ref_brl), 4)


# --------------------------------------------------------------------------
# Classificação
# --------------------------------------------------------------------------
def needs_english_proof(row: ScanRow, config: dict) -> bool:
    """Fonte onde a edição brasileira domina e o título não prova o inglês.

    Os nomes de set em português estão no registry (a Liga traduz o título e já filtra
    por idioma), então "Booster Box Fagulhas Impetuosas" na OLX casava o SKU inglês e
    saía GREEN com a referência de um produto mais caro."""
    sources = {str(s).lower() for s in
               (config.get("scope") or {}).get("confirm_english_sources") or []}
    return ((row.source or "").lower() in sources
            and not _ENGLISH_RE.search(normalize(row.title_br)))


def _review_doubts(row: ScanRow, sku: Sku, config: dict) -> list[tuple[str, str]]:
    """(risco, ação) de cada dúvida que o título deixa numa oferta com margem para GREEN."""
    doubts = []
    if risk := title_doubt(row.title_br, sku):
        doubts.append((risk, "abrir o anúncio e conferir o que está à venda"))
    if needs_english_proof(row, config):
        doubts.append(("Título não diz que é em inglês: pode ser a edição em português "
                       "(Copag), que vale bem menos que a referência", "confirmar o idioma no anúncio"))
    return doubts


def cheaper_variants(sku: Sku, registry: list[Sku], us_reference: dict) -> list[str]:
    """Outras versões do mesmo produto (mesmo set; o nome traz tudo o que este diz e mais) com referência MENOR:
    o anúncio que não diz qual é pode ser a barata."""
    def plain(s: Sku) -> str:
        return re.sub(r"\((?:English|Portuguese)\)", "", s.name)
    found = []
    for other in registry:
        price = us_reference.get(other.id)
        if other.id == sku.id or other.set_name != sku.set_name or price is None or price >= us_reference[sku.id]:
            continue
        only_here, only_there = leftover(plain(sku), plain(other))
        if only_there and not only_here:
            found.append(plain(other).strip())
    return found


def classify(row: ScanRow, registry: list[Sku], us_reference: dict, config: dict) -> ScanRow:
    criteria = config["deal_criteria"]
    min_total = criteria["min_total_margin_pct"]
    min_price = config["filters"]["min_brazil_price_brl"]

    # Fontes secondhand-first (marketplace de usados, ex.: Enjoei) exigem prova
    # de lacre. Declaradas em scope.sealed_only_sources; demais = new-first.
    sealed_only_sources = {
        str(s).lower() for s in (config.get("scope", {}).get("sealed_only_sources") or [])
    }
    sealed_only = (row.source or "").lower() in sealed_only_sources

    candidates = match_listing(row.title_br, registry, sealed_only=sealed_only)
    row.match_candidates = [c.id for c in candidates]

    # --- sem match -------------------------------------------------------
    if not candidates:
        row.match_confidence = "NONE"
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        norm = normalize(row.title_br)
        if looks_used(row.title_br):
            row.reject_reason = "produto_aberto_usado"
            row.main_risk = "Título sinaliza produto aberto/usado/incompleto — fora do escopo de selado"
        elif problem := fake_or_partial(row.title_br):
            row.reject_reason, row.main_risk = problem
        elif sealed_only and not looks_sealed(row.title_br):
            row.reject_reason = "lacre_nao_confirmado"
            row.main_risk = "Fonte de usados sem prova de lacre no título — não confirmável como selado"
        elif any(tok in norm.split() for tok in NON_EN_LANGUAGE_TOKENS):
            row.reject_reason = "idioma_nao_ingles"
            row.main_risk = "Produto não-inglês — sem liquidez no TCGPlayer"
        elif looks_like_single_card(row.title_br) or contains_term(norm, "carta"):
            row.reject_reason = "nao_e_selado"
            row.main_risk = "Parece carta avulsa, fora do escopo de selados"
        elif looks_like_accessory(row.title_br):
            row.reject_reason = "nao_e_selado"
            row.main_risk = "Parece acessório (binder/fichário/álbum/etc.), fora do escopo de selados"
        else:
            row.reject_reason = "sem_match_no_registry"
            row.main_risk = "Produto não está no registry curado de SKUs"
        row.recommended_action = "Ignorar (ou adicionar SKU ao registry se for selado válido)"
        return row

    # --- match ambíguo ---------------------------------------------------
    if len(candidates) > 1:
        row.match_confidence = "REVIEW"
        row.sku_name = " | ".join(c.name for c in candidates)
        row.product_type = candidates[0].product_type
        row.set_name = candidates[0].set_name
        _para_conferir(row, "mais de um produto possível")
        row.reject_reason = ""
        row.main_risk = (
            f"Anúncio casa com {len(candidates)} SKUs: {', '.join(row.match_candidates)}. "
            "Versão exata indefinida (ex.: ETB normal vs Pokémon Center)."
        )
        row.recommended_action = "Revisar o anúncio e identificar a versão exata antes de cotar"
        return row

    # --- match único (HIGH) ---------------------------------------------
    sku = candidates[0]
    row.match_confidence = "HIGH"
    row.sku_id = sku.id
    row.sku_name = sku.name
    row.product_type = sku.product_type
    row.set_name = sku.set_name

    # Escopo por TIPO: product_type listado em scope.exclude é barreira dura
    # (operador OP 2026-08-15: "deixa decks de fora" -> Starter Deck excluído
    # do perfil One Piece). No perfil Pokémon o exclude só lista categorias que
    # nunca são product_type de SKU (Raw Singles/Graded/Opened/Damaged) ->
    # no-op, comportamento histórico intacto.
    excluded_types = {
        str(t).strip().lower() for t in (config.get("scope", {}).get("exclude") or [])
    }
    if (sku.product_type or "").strip().lower() in excluded_types:
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.reject_reason = "tipo_fora_do_escopo"
        row.main_risk = (
            f"Tipo '{sku.product_type}' excluído do escopo deste perfil (scope.exclude)"
        )
        row.recommended_action = "Ignorar (tipo fora do escopo de compra do operador)"
        return row

    # Piso de preço configurável. SELADO roda SEM piso (min_price=0, decisão do
    # operador 2026-06-27), então este ramo fica INATIVO por política — preço
    # 0/malformado é barrado adiante pelo zero-guard de compute_margin (margem 0%
    # < 30% -> RED). O ramo segue aqui de propósito: é o mecanismo genérico de
    # piso; NÃO reintroduzir o piso R$50 das cartas avulsas (vale só p/ singles).
    if min_price > 0 and row.price_brl < min_price:
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.reject_reason = "abaixo_do_preco_minimo"
        row.main_risk = f"Preço R$ {row.price_brl:.2f} abaixo do mínimo de operação"
        row.recommended_action = "Ignorar"
        return row

    # Vários pacotes num SKU de 1: sem sku_id, nenhuma referência de 1 pacote é aplicada
    # adiante (nem eBay, nem TCG, nem histórico de preço).
    if several_packs_for_one(row.title_br, sku):
        row.sku_id = ""
        row.match_confidence = "REVIEW"
        _para_conferir(row, "quantidade em lote")
        row.main_risk = ("Título fala em lote (vários pacotes) e a referência é de 1 pacote: "
                         "preço por unidade e margem não calculados")
        row.recommended_action = "Abrir o anúncio, conferir quantos pacotes vêm e calcular o preço por pacote"
        return row

    us_usd = us_reference.get(sku.id)
    if us_usd is None:
        # Nunca inventar preço. (reject_reason fica estável nos dois modos de
        # referência — 'sem_referencia_us' é contrato de coluna/painel.)
        ref_label = classification_reference_label(config)
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.reject_reason = "sem_referencia_us"
        row.main_risk = f"Sem preço de referência ({ref_label}) para este SKU"
        row.recommended_action = (
            f"Rodar {reference_rebuild_hint(config)} e reavaliar (sem referência, sem deal)"
        )
        return row

    fin = compute_margin(row.price_brl, us_usd, config)
    row.us_price_usd = us_usd
    row.usd_brl = config["currency"]["usd_brl"]
    row.us_price_brl = fin["us_price_brl"]
    row.gross_profit_brl = fin["gross_profit_brl"]
    row.total_margin_pct = fin["total_margin_pct"]
    row.roi_pct = fin["roi_pct"]

    # O corte compara o valor cheio: arredondado a 4 casas, 29,996% passaria por 30%.
    total_m = gross_margin(row.price_brl, us_usd * row.usd_brl)

    # Classificação por MARGEM BRUTA apenas. GREEN se a margem bruta atinge o
    # piso; senão RED. YELLOW é EXCLUSIVAMENTE match ambíguo (REVIEW, tratado
    # acima) — nunca por faixa de margem. Custos operacionais (frete, taxas,
    # lote) ficam FORA do scanner; o operador calcula por fora. Sem margem líquida.
    review_above = criteria.get("review_above_margin_pct")
    if review_above is not None and review_above >= 1:
        # Config antigo, na base compra (2.0 = ROI 200%): sobre a venda a margem nunca chega
        # a 1 e o teto ficaria desligado em silêncio. Mesmo ponto na base nova: X/(1+X).
        review_above = review_above / (1 + review_above)
    if total_m >= min_total and review_above is not None and total_m >= review_above:
        # Margem implausível p/ selado: forte sinal de produto/variante trocada
        # (acessório barato casando SKU caro — ex.: fichário avulso ~R$230 vs o
        # "151 Binder Collection" selado de US$240 -> ROI 432%). NÃO vira GREEN; e
        # NÃO vira YELLOW (YELLOW é só match ambíguo, invariante). RED honesto
        # com motivo auditável, p/ o operador abrir e conferir o anúncio.
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.doubt_kind = "margem anômala"
        row.reject_reason = "margem_anomala"
        row.main_risk = (
            "Margem alta demais p/ selado — provável produto/variante "
            "trocada (ex.: acessório/fichário avulso casando SKU caro). Verifique antes de comprar."
        )
        row.recommended_action = "Abrir o anúncio e confirmar que é o produto selado correto"
    elif total_m >= min_total and (doubts := _review_doubts(row, sku, config)):
        _para_conferir(row, "título em dúvida" if title_doubt(row.title_br, sku) else "idioma não comprovado")
        row.main_risk = ". ".join(risk for risk, _ in doubts)
        row.recommended_action = " e ".join(action for _, action in doubts).capitalize()
    elif total_m >= min_total:
        row.deal_confidence = "GREEN"
        row.bucket = "real_opportunities"
        row.main_risk = "Margem bruta — custo de frete/lote a cotar fora do scanner"
        row.recommended_action = "Validar estoque e cotar frete/lote"
    else:
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.reject_reason = "margem_total_abaixo_do_minimo"
        casas = 1 if round(total_m, 3) < min_total else 3   # 29,995% não aparece como "30,0%"
        row.main_risk = f"Margem venda {total_m:.{casas}%} abaixo do mínimo de {min_total:.0%}"
        row.recommended_action = "Ignorar"
        # régua e dúvida é dúvida; e sem o preço do anúncio não há margem (nunca sai como zero)
        if row.price_brl <= 0:
            row.doubt_kind, row.main_risk = "preço do anúncio ilegível", "Preço do anúncio ilegível ou zerado"
        elif doubts := _review_doubts(row, sku, config):
            row.doubt_kind = "título em dúvida" if title_doubt(row.title_br, sku) else "idioma não comprovado"
            row.main_risk = ". ".join(risk for risk, _ in doubts) + ". Abaixo do corte"
    if not row.doubt_kind and (cheaper := cheaper_variants(sku, registry, us_reference)):
        _para_conferir(row, "versão mais barata do mesmo produto")
        row.reject_reason = ""
        row.main_risk = f"Há versão mais barata do mesmo produto ({', '.join(cheaper)}) e o anúncio não diz qual é"
        row.recommended_action = "Abrir o anúncio e conferir qual versão está à venda"
    return row


# --------------------------------------------------------------------------
# Saída — CSV
# --------------------------------------------------------------------------
CSV_COLUMNS = [
    ("listing_id", "ID Anúncio"),
    ("title_br", "Título (BR)"),
    ("source", "Fonte"),
    ("seller", "Vendedor"),
    ("url", "URL"),
    ("price_brl", "Preço BR (R$)"),
    ("qty_avail", "Qtd disponível"),
    ("sku_id", "SKU"),
    ("sku_name", "Produto (canônico)"),
    ("product_type", "Tipo"),
    ("set_name", "Coleção"),
    ("us_price_usd", "Preço US (US$)"),
    ("usd_brl", "Câmbio USD/BRL"),
    ("us_price_brl", "Preço US (R$)"),
    ("gross_profit_brl", "Lucro bruto (R$)"),
    ("total_margin_pct", "Margem venda %"),
    ("roi_pct", "ROI aquisição %"),
    # Lado de VENDA (eBay US) — colunas INFORMATIVAS (pedida, não venda
    # realizada); nunca mudam a classificação, que segue 100% TCGplayer.
    ("ebay_price_usd", "eBay menor anúncio (US$)"),
    ("ebay_price_brl", "eBay menor anúncio (R$)"),
    ("ebay_margin_pct", "Margem vs eBay %"),
    ("ebay_url", "eBay URL"),
    ("ebay_status", "Ref. eBay status"),
    ("match_confidence", "Confiança do match"),
    ("deal_confidence", "Confiança do deal"),
    ("main_risk", "Risco principal"),
    ("recommended_action", "Ação recomendada"),
    ("reject_reason", "Motivo de rejeição"),
    ("doubt_kind", "Motivo da conferência"),
    ("notice", "Aviso"),
]


# Colunas EXTRAS do modo `ebay_sold` (só aparecem nele — o CSV do perfil 'tcg'/One
# Piece fica idêntico). "Preço US" passa a carregar a VENDA; o TCGplayer vai p/ cá.
SOLD_CSV_COLUMNS = [
    ("ref_kind", "Tipo de referência"),
    ("sold_n", "Nº vendas"),
    ("sold_last", "Última venda"),
    ("sold_url", "Venda eBay URL"),
    ("tcg_ref_usd", "Ref. TCG (US$)"),
    ("tcg_ref_brl", "Ref. TCG (R$)"),
    ("tcg_margin_pct", "Margem vs TCG %"),
]


def csv_columns(config: dict | None) -> list[tuple[str, str]]:
    """Colunas do CSV/XLSX conforme o perfil: CSV_COLUMNS (+ SOLD_CSV_COLUMNS no
    modo ebay_sold)."""
    if config and classification_reference_source(config) == "ebay_sold":
        return CSV_COLUMNS + SOLD_CSV_COLUMNS
    return CSV_COLUMNS


def cell_value(row: ScanRow, key: str):
    val = getattr(row, key)
    if val is None:
        return ""
    if key in ("total_margin_pct", "roi_pct", "ebay_margin_pct", "tcg_margin_pct"):
        return f"{val * 100:.2f}"
    return val


def write_csv(rows: list[ScanRow], path: Path, columns: list | None = None) -> None:
    columns = columns or CSV_COLUMNS
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for _, label in columns])
        for row in rows:
            writer.writerow([_csv_text(cell_value(row, key)) if key in ("title_br", "seller")
                             else cell_value(row, key) for key, _ in columns])


def _csv_text(value):
    """Texto do vendedor que começa como fórmula ganha apóstrofo: o Excel o lê como texto."""
    return "'" + value if str(value).startswith(("=", "+", "-", "@", "\t", "\r")) else value


# --------------------------------------------------------------------------
# Saída — XLSX
# --------------------------------------------------------------------------
def no_formulas(wb) -> None:
    """Título de anúncio que começa com "=" fica texto. O scanner não escreve fórmula nenhuma."""
    for cell in (c for ws in wb for row in ws.iter_rows() for c in row):
        if cell.data_type == "f":
            cell.data_type = "s"


def write_xlsx(buckets: dict, config: dict, source_desc: str, path: Path) -> bool:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("  [aviso] openpyxl não instalado — XLSX pulado (CSVs gerados normalmente).")
        return False

    wb = Workbook()
    wb.remove(wb.active)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E78")
    fills = {
        "GREEN": PatternFill("solid", fgColor="C6EFCE"),
        "YELLOW": PatternFill("solid", fgColor="FFEB9C"),
        "RED": PatternFill("solid", fgColor="F2DCDB"),
    }

    def add_sheet(name: str, rows: list[ScanRow]) -> None:
        ws = wb.create_sheet(name)
        ws.append([label for _, label in csv_columns(config)])
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
        for row in rows:
            ws.append([cell_value(row, key) for key, _ in csv_columns(config)])
            fill = fills.get(row.deal_confidence)
            if fill:
                for cell in ws[ws.max_row]:
                    cell.fill = fill
        for idx, (key, label) in enumerate(csv_columns(config), start=1):
            width = max(len(label) + 2, 14)
            if key in ("title_br", "sku_name", "main_risk", "recommended_action", "url"):
                width = 42
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"

    add_sheet("Real Opportunities", buckets["real_opportunities"])
    add_sheet("A conferir", buckets["review_required"])
    add_sheet("Rejected", buckets["rejected"])

    # Premissas — nunca esconder.
    ws = wb.create_sheet("Assumptions")
    ws.append(["Premissa", "Valor"])
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
    assumptions = [
        ("Fonte dos anúncios", source_desc),
        ("Referência US", ", ".join(config["sources"]["usa"])),
        ("Câmbio USD/BRL", config["currency"]["usd_brl"]),
        ("Modo de câmbio", config["currency"]["mode"]),
        ("Preço mínimo BR (R$)", config["filters"]["min_brazil_price_brl"]),
        ("Margem bruta mínima (GREEN)", f"{config['deal_criteria']['min_total_margin_pct']:.0%}"),
        ("Custos operacionais", "fora do scanner (operador calcula por fora)"),
        ("Margem líquida", "não calculada — só margem bruta"),
        *approval_totals(buckets["real_opportunities"]),
    ]
    route_label = (config.get("route") or {}).get("label")
    if route_label:
        assumptions.insert(0, ("Rota (compra → venda)", route_label))
    assumptions.append((
        "Ref. venda eBay",
        "informativa (menor anúncio ATIVO = pedida, não venda realizada); nunca classifica",
    ))
    for label, value in assumptions:
        ws.append([label, value])
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 48

    # Summary
    ws = wb.create_sheet("Summary", 0)
    ws.append(["Bucket", "Qtd"])
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
    for label, key in (
        ("Real Opportunities", "real_opportunities"),
        ("A conferir (fora do cálculo)", "review_required"),
        ("Rejected", "rejected"),
    ):
        ws.append([label, len(buckets[key])])
    ws.append(["TOTAL", sum(len(v) for v in buckets.values())])
    for kind, n in count_doubts(buckets["review_required"]):
        ws.append([f"A conferir: {kind}", n])
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 14

    no_formulas(wb)
    wb.save(path)
    return True


# --------------------------------------------------------------------------
# Orquestração
# --------------------------------------------------------------------------
REF_KIND_SOLD = "venda_realizada"
REF_KIND_BIN_FALLBACK = "bin_ativo_fallback"
DEFAULT_SOLD_FILE = "data/sold_reference.json"


def classification_reference_source(config: dict) -> str:
    """Fonte da referência que CLASSIFICA (margem/GREEN): 'tcg' (default,
    comportamento histórico: One Piece), 'ebay' (menor anúncio ATIVO no eBay US) ou
    'ebay_sold' (VENDA REALIZADA no eBay US, mediana 90d — perfil Pokémon desde
    2026-11-16: "preço no TCGplayer não é referência de venda, eBay vende muito
    barato"). Chave ausente/inválida = 'tcg'.

    Histórico: 2026-08-15 o perfil OP virou 'ebay'; 2026-09-02 voltou a 'tcg'."""
    src = str((config.get("references") or {}).get("classification_source") or "tcg").lower()
    return src if src in ("tcg", "ebay", "ebay_sold") else "tcg"


def classification_reference_label(config: dict) -> str:
    src = classification_reference_source(config)
    if src == "ebay_sold":
        return "eBay US (venda realizada, mediana 90d)"
    return "eBay US (menor anúncio ativo)" if src == "ebay" else "TCGPlayer"


# Menos vendas que isto = sem preço de referência (Diretor, 25/12). O corte é só aqui; pode subir (ex.: 5).
MIN_SALES_FOR_PRICE = 3


def load_classification_reference(config: dict, script_dir: Path) -> tuple[dict, dict]:
    """Carrega a referência de CLASSIFICAÇÃO conforme o config.

    Retorna (ref_data, prices): `prices` = {sku_id: usd} e `ref_data` carrega o
    `captured_at` — o freshness guard (apply_freshness_downgrade) é o MESMO nos
    modos. No modo 'ebay' só entram SKUs com status 'ok' e preço; SKU sem
    anúncio plausível fica SEM referência -> RED sem_referencia_us (honesto,
    nunca inventamos preço)."""
    refs = config.get("references") or {}
    if classification_reference_source(config) == "ebay_sold":
        return load_sold_classification_reference(config, script_dir)
    if classification_reference_source(config) == "ebay":
        rel = refs.get("ebay_file") or ebay_reference_settings(config)["reference_file"]
        ref_data = load_json(script_dir / rel, rel)
        prices = {
            sid: float(entry["usd"])
            for sid, entry in (ref_data.get("entries") or {}).items()
            if isinstance(entry, dict) and entry.get("status") == "ok" and entry.get("usd")
        }
        return ref_data, prices
    rel = refs.get("us_file") or "data/us_reference.json"
    ref_data = load_json(script_dir / rel, rel)
    return ref_data, ref_data.get("prices", {})


def load_sold_classification_reference(config: dict, script_dir: Path) -> tuple[dict, dict]:
    """Modo `ebay_sold`: a referência que CLASSIFICA é a VENDA REALIZADA
    (data/sold_reference.json, lib/sold_reference — mediana na janela).
    SKU sem nenhuma venda cai no menor BIN ativo (ebay_reference.json) como
    FALLBACK marcado (`ref_kind: bin_ativo_fallback`; `sold_reference.
    fallback_to_active_bin`, default True) — classifica, mas apply_sold_reference_
    guards nunca deixa GREEN. Sem nenhum dos dois: sem entrada -> RED
    sem_referencia_us. Arquivos ausentes = vazio honesto (aviso), nunca sys.exit.
    Nunca inventa preço."""
    from lib.sold_reference import sold_ref_cfg

    refs = config.get("references") or {}
    c = sold_ref_cfg(config)
    sold_rel = refs.get("sold_file") or DEFAULT_SOLD_FILE
    bin_rel = refs.get("ebay_file") or ebay_reference_settings(config)["reference_file"]
    sold = load_json_optional(script_dir / sold_rel)
    bin_data = load_json_optional(script_dir / bin_rel) or {}
    if sold is None:
        print(f"  [aviso] referência de venda realizada ausente ({sold_rel}) — rode "
              "build_sold_reference.py; neste scan só o menor BIN ativo (fallback, nunca GREEN).")
    entries: dict[str, dict] = {}
    for sid, e in ((sold or {}).get("entries") or {}).items():
        if (not isinstance(e, dict) or e.get("status") != "ok" or not e.get("usd")
                or not (e.get("url") or "").strip()):
            continue
        entries[sid] = {
            "usd": float(e["usd"]), "url": e.get("url") or "", "status": "ok",
            "ref_kind": REF_KIND_SOLD, "sold_n": int(e.get("n") or 0),
            "last_sold": e.get("last_sold") or "", "thin": bool(e.get("thin")),
            # Arquivo anterior a 2026-12-22 não tem n_unit: `n` inclui venda em lote.
            "n_unit": (e["n_unit"] if e.get("n_unit") is not None
                       else int(e.get("n") or 0) - int(e.get("from_lot_n") or 0)),
        }
        # A entrada fica (link das vendas; não cai no anúncio ativo), só o preço sai.
        if entries[sid]["n_unit"] < MIN_SALES_FOR_PRICE:
            entries[sid]["usd"] = None
    if c.get("fallback_to_active_bin", True):
        for sid, b in (bin_data.get("entries") or {}).items():
            # anúncio ativo SEM url não serve de fallback: a entrega exige o link de referência
            if (sid in entries or not isinstance(b, dict) or b.get("status") != "ok"
                    or not b.get("usd") or not (b.get("url") or "").strip()):
                continue
            entries[sid] = {
                "usd": float(b["usd"]), "url": b.get("url") or "", "status": "ok",
                "ref_kind": REF_KIND_BIN_FALLBACK, "sold_n": 0, "last_sold": "", "thin": True,
            }
    ref_data = {
        "captured_at": (sold or {}).get("captured_at") or bin_data.get("captured_at") or "",
        "entries": entries,
        # O config manda: arquivo gerado com um mínimo menor não afrouxa a regra de hoje.
        "min_sales_for_green": max(int((sold or {}).get("min_sales_for_green") or 0),
                                   int(c["min_sales_for_green"])),
        "_missing_sold": sold is None,
    }
    prices = {sid: e["usd"] for sid, e in entries.items() if e["usd"]}
    return ref_data, prices


def reference_rebuild_hint(config: dict) -> str:
    """Comando certo p/ refrescar a referência de classificação (mensagens)."""
    return {"ebay_sold": "build_sold_reference.py", "ebay": "build_ebay_reference.py"}.get(
        classification_reference_source(config), "build_us_reference.py")


def reference_age_days(captured_at: str | None) -> int | None:
    """Idade (em dias INTEIROS) da referência US a partir do `captured_at` do
    us_reference.json. None se ausente/ilegível (não força rebaixamento).

    `.days` trunca pra baixo: uma referência de 14,5 dias retorna 14. Logo o
    threshold `max_reference_age_days: N` tolera até quase N+1 dias — lenient por
    até 1 dia, nunca mais estrito. Imaterial no fluxo diário; relevante só se
    alguém setar N muito pequeno."""
    if not captured_at:
        return None
    try:
        dt = datetime.strptime(captured_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - dt).days


def _downgrade_to_review(row: ScanRow, risk: str, action: str, kind: str) -> None:
    """GREEN -> YELLOW com o motivo novo, sem apagar o aviso que uma guarda anterior anexou
    depois de " | " (ex.: referência descolada do TCGplayer)."""
    notes = row.main_risk.split(" | ")[1:]
    if _is_regua(row):   # segue RED, mas a dúvida tira a margem
        row.doubt_kind, row.main_risk, row.recommended_action = kind, risk, action
        return
    _para_conferir(row, kind)
    row.main_risk = " | ".join([risk, *notes])
    row.recommended_action = action


def apply_freshness_downgrade(rows: list, ref_data: dict, config: dict) -> int | None:
    """Freshness guard FP-safe: referência US velha pode inflar margem em GREEN
    falso (o modo de falha histórico dos tins). Acima de `max_reference_age_days`,
    rebaixa CADA GREEN -> YELLOW (revisão manual), movendo-o p/ o bucket
    `review_required` com main_risk/recommended_action explicando o motivo.

    Nunca cria deal nem mexe em YELLOW/RED: só pede conferência do preço atual.
    Muta `rows` in-place. Retorna a idade (dias) da referência se ela estiver
    vencida, senão None (caller usa p/ logar). Caminho ÚNICO compartilhado entre
    o single-source (run) e o orquestrador (run_all_sources) — sem duplicar lógica.
    """
    ref_age = reference_age_days(ref_data.get("captured_at"))
    max_age = config.get("deal_criteria", {}).get("max_reference_age_days", 14)
    ref_stale = ref_age is not None and ref_age > max_age
    if not ref_stale:
        return None
    ref_label = classification_reference_label(config)
    rebuild = reference_rebuild_hint(config)
    for row in rows:
        if row.deal_confidence == "GREEN" or _is_regua(row):
            # Rebaixa GREEN -> YELLOW (revisão) quando a referência está velha:
            # o sinal de margem pode estar desatualizado. Move p/ o bucket de
            # revisão (review_required) p/ o operador conferir o preço atual.
            _downgrade_to_review(
                row,
                f"Referência US defasada ({ref_age}d) — margem pode estar desatualizada; "
                f"confira o preço atual ({ref_label}) antes de comprar.",
                f"Refrescar referência ({rebuild}) e reconferir",
                "referência velha",
            )
    return ref_age


def apply_sell_ref_plausibility_guard(rows: list, tcg_prices: dict | None, config: dict,
                                      ref_data: dict | None = None) -> dict | None:
    """Guard de plausibilidade da referência de VENDA (modos ebay e ebay_sold; no
    ebay_sold, 2026-11-16, vale p/ a mediana de venda realizada).

    Caso real (IB-07, 2026-08-24): o TCGplayer desabou de ~US$160 p/ ~US$37
    (restock), mas o menor anúncio ATIVO no eBay seguia US$78,50 — pedida órfã
    que não repreçou. Como o perfil OP classifica pelo eBay, o scan entregou
    94% de margem num produto cuja margem vs TCG era NEGATIVA. O guard de
    anúncio-lixo do builder só barra pedida ABAIXO de 50% da ref TCG; este é o
    simétrico do lado de cima.

    Regra (só com classification_source=ebay E deal_criteria.
    max_sell_ref_vs_tcg_ratio setado): pedida eBay > ratio × ref TCG ->
      - margem vs TCG < min_total  -> GREEN vira RED `ref_venda_descolada_tcg`
        (padrão margem_anomala: RED auditável, nunca YELLOW — invariante);
      - margem vs TCG >= min_total -> GREEN fica (o deal sobrevive mesmo pela
        referência conservadora), com nota anexada ao main_risk;
      - YELLOW continua YELLOW (já é conferência manual), com o mesmo aviso
        anexado ao main_risk: a margem mostrada pode ser miragem.

    FP-safe: nunca cria deal, nunca muda a cor de YELLOW/RED nem toca linha sem match HIGH;
    SKU sem preço TCG fica intacto (contado em `sem_tcg` — nunca inventamos
    preço). Roda ANTES do apply_freshness_downgrade (que só toca GREEN, então
    o RED daqui prevalece). Muta `rows` in-place; retorna stats ou None se o
    guard estiver inativo (modo tcg, sem ratio, sem preços TCG). `ref_data` diz, por
    SKU, se a referência é venda ou anúncio ativo (fallback), só para o texto do aviso.
    """
    if classification_reference_source(config) not in ("ebay", "ebay_sold") or not tcg_prices:
        return None
    sold_mode = classification_reference_source(config) == "ebay_sold"
    entries = (ref_data or {}).get("entries") or {}
    max_ratio = config.get("deal_criteria", {}).get("max_sell_ref_vs_tcg_ratio")
    if max_ratio is None:
        return None
    max_ratio = float(max_ratio)
    min_total = config["deal_criteria"]["min_total_margin_pct"]
    stats = {"checked": 0, "downgraded": 0, "yellow_avisados": 0, "sem_tcg": 0}
    for row in rows:
        if ((row.deal_confidence not in ("GREEN", "YELLOW") and not _is_regua(row)) or row.match_confidence != "HIGH"
                or not row.sku_id or not row.us_price_usd):
            continue
        tcg_usd = tcg_prices.get(row.sku_id)
        if not tcg_usd:
            stats["sem_tcg"] += 1
            continue
        stats["checked"] += 1
        if row.us_price_usd <= max_ratio * float(tcg_usd):
            continue
        if (entries.get(row.sku_id) or {}).get("ref_kind") == REF_KIND_BIN_FALLBACK:
            kind = "Anúncio ativo no eBay (pedida)"
        else:
            kind = "Venda realizada" if sold_mode else "Pedida eBay"
        margin_vs_tcg = gross_margin(row.price_brl, float(tcg_usd) * config["currency"]["usd_brl"])
        orphan = "" if kind == "Venda realizada" else " — pedida órfã que não acompanhou queda de preço?"
        contra_tcg = ("ainda passa" if margin_vs_tcg >= min_total else "não atinge") + f" o mínimo de {min_total:.0%}"
        risk = (f"{kind} US$ {row.us_price_usd:.2f} descolada da ref TCG US$ {float(tcg_usd):.2f} "
                f"(>{max_ratio:.1f}x{orphan}); a margem vs TCG {contra_tcg}")
        action = "Conferir preço atual no TCGplayer/eBay antes de considerar o deal"
        if row.deal_confidence == "YELLOW":
            stats["yellow_avisados"] += 1
            row.main_risk = f"{row.main_risk} | {risk}"
            row.recommended_action = f"{row.recommended_action} | {action}"
            continue
        if _is_regua(row):   # o motivo de rejeição continua o corte; a dúvida tira a margem
            row.doubt_kind, row.main_risk, row.recommended_action = "referência divergente do TCGplayer", risk, action
            continue
        stats["downgraded"] += 1
        row.deal_confidence = "RED"
        row.bucket = "rejected"
        row.doubt_kind = "referência divergente do TCGplayer"
        row.reject_reason = "ref_venda_descolada_tcg"
        row.main_risk = risk
        row.recommended_action = action
    return stats


def mark_no_tcg_compare(rows: list, tcg_prices: dict, config: dict) -> None:
    """A comparação com o TCGplayer não pode ser pulada em silêncio (TCG vencido, ausente ou sem o SKU)."""
    if (config.get("deal_criteria") or {}).get("max_sell_ref_vs_tcg_ratio") is None:
        return
    for row in rows:
        if (row.sku_id and row.us_price_usd and not tcg_prices.get(row.sku_id)
                and (row.deal_confidence in ("GREEN", "YELLOW") or _is_regua(row))):
            add_notice(row, NOTICE_NO_TCG)


def load_and_apply_sell_ref_guard(rows: list, config: dict, script_dir: Path,
                                  ref_data: dict | None = None) -> dict | None:
    """Caminho ÚNICO (single-source e orquestrador) do guard de plausibilidade:
    carrega os preços TCG do references.us_file (que segue existindo no modo
    eBay — é o mesmo arquivo do piso anti-lixo do build_ebay_reference) e
    aplica o guard, com UMA linha auditável de status. Arquivo ausente =
    no-op honesto (nunca crash)."""
    if classification_reference_source(config) not in ("ebay", "ebay_sold"):
        return None
    rel = (config.get("references") or {}).get("us_file") or "data/us_reference.json"
    us_data = load_json_optional(script_dir / rel)
    tcg_prices = (us_data or {}).get("prices") or {}
    # Frescor do PRÓPRIO us_file (review 2026-08-28): snapshot TCG velho aqui
    # geraria RED `ref_venda_descolada_tcg` errado — a miragem na direção
    # contrária. Mesma semântica leniente do apply_freshness_downgrade (idade
    # None = desconhecida, não bloqueia); acima da validade o guard é PULADO
    # com aviso alto — referência de sanidade velha nunca rebaixa deal.
    us_age = reference_age_days((us_data or {}).get("captured_at"))
    max_age = config.get("deal_criteria", {}).get("max_reference_age_days", 14)
    if us_age is not None and us_age > max_age:
        print(f"  [guard] plausibilidade da pedida eBay PULADA — {rel} defasado "
              f"({us_age}d > {max_age}d): snapshot TCG velho não pode rebaixar deal. "
              "Rode build_us_reference.py e re-rode o scan.")
        mark_no_tcg_compare(rows, {}, config)
        return None
    stats = apply_sell_ref_plausibility_guard(rows, tcg_prices, config, ref_data)
    mark_no_tcg_compare(rows, tcg_prices, config)
    if stats is None:
        if config.get("deal_criteria", {}).get("max_sell_ref_vs_tcg_ratio") is not None:
            print(f"  [guard] plausibilidade da pedida eBay PULADA — {rel} ausente/vazio "
                  "(rode build_us_reference.py p/ habilitar o cruzamento com o TCG)")
        return None
    age_txt = "?" if us_age is None else str(us_age)
    print(f"  [guard] plausibilidade pedida eBay vs TCG (ref {age_txt}d): "
          f"{stats['checked']} GREEN/YELLOW checados · "
          f"{stats['downgraded']} descolados -> RED · {stats['yellow_avisados']} YELLOW avisados · "
          f"{stats['sem_tcg']} sem preço TCG")
    return stats


# --------------------------------------------------------------------------
# Lado de VENDA (eBay US) — enriquecimento INFORMATIVO pós-classificação
# --------------------------------------------------------------------------
def ebay_reference_settings(config: dict) -> dict:
    """Bloco route.extra_sell_references.ebay do config, com defaults seguros.

    Config sem o bloco = comportamento de sempre (tenta o arquivo default;
    ausente -> no-op). `enabled: false` desliga explicitamente."""
    route = config.get("route") or {}
    ebay = (route.get("extra_sell_references") or {}).get("ebay") or {}
    return {
        "enabled": bool(ebay.get("enabled", True)),
        "reference_file": ebay.get("reference_file") or "data/ebay_reference.json",
        "label": ebay.get("label") or "menor anúncio ativo eBay US (pedida, não venda realizada)",
        "max_age_days": ebay.get("max_age_days", 7),
    }


def apply_ebay_reference(rows: list, ebay_data: dict | None, config: dict) -> dict:
    """Anexa a referência do lado de VENDA (eBay US) às linhas com match HIGH.

    Regra dura: NUNCA muda deal_confidence/bucket/main_risk/reject_reason —
    a classificação segue 100% TCGplayer. Só preenche os campos ebay_* (pedida,
    não venda realizada; margem venda informativa).
    Muta `rows` in-place; retorna contadores p/ o banner (auditável)."""
    if not ebay_data:
        return {"loaded": False}
    entries = ebay_data.get("entries") or {}
    stats = {"loaded": True, "ok": 0, "sem": 0, "outros": 0,
             "age_days": reference_age_days(ebay_data.get("captured_at"))}
    fx = config["currency"]["usd_brl"]
    for row in rows:
        if not row.sku_id:            # NONE/REVIEW: sem SKU único, sem referência
            continue
        entry = entries.get(row.sku_id)
        if entry is None:
            row.ebay_status = "sem_referencia_ebay"
            stats["sem"] += 1
            continue
        status = entry.get("status") or ""
        if status == "ok" and entry.get("usd"):
            row.ebay_price_usd = float(entry["usd"])
            row.ebay_url = entry.get("url") or ""
            row.ebay_status = "ok"
            ebay_brl, ebay_margin = compute_ebay_margin(row.price_brl, row.ebay_price_usd, fx)
            row.ebay_price_brl = ebay_brl
            row.ebay_margin_pct = ebay_margin
            stats["ok"] += 1
        else:
            row.ebay_status = status or "sem_referencia_ebay"
            stats["outros"] += 1
    return stats


def load_and_apply_ebay(rows: list, config: dict, script_dir: Path) -> tuple[dict | None, dict]:
    """Caminho ÚNICO (single-source e orquestrador): carrega o ebay_reference
    do config (opcional — ausente = no-op honesto) e enriquece as linhas.
    Retorna (ebay_data, stats) e imprime UMA linha auditável de status."""
    settings = ebay_reference_settings(config)
    if not settings["enabled"]:
        print("  [ebay] referência de venda desligada no config (route.extra_sell_references.ebay.enabled=false)")
        return None, {"loaded": False}
    ebay_data = load_json_optional(script_dir / settings["reference_file"])
    stats = apply_ebay_reference(rows, ebay_data, config)
    if not stats.get("loaded"):
        print(f"  [ebay] sem referência de venda ({settings['reference_file']} ausente) — "
              "colunas eBay vazias; rode build_ebay_reference.py p/ preencher (informativa).")
        return None, stats
    age = stats.get("age_days")
    age_txt = f"capturada há {age}d" if age is not None else "idade desconhecida"
    print(f"  [ebay] lado de venda: {settings['label']} — "
          f"{stats['ok']} ok / {stats['sem']} sem ref / {stats['outros']} outros · {age_txt}")
    max_age = settings["max_age_days"]
    if age is not None and max_age is not None and age > max_age:
        print(f"  [ebay][aviso] referência eBay tem {age}d (> {max_age}) — é informativa "
              "(nada é rebaixado), mas rode build_ebay_reference.py p/ refrescar.")
    return ebay_data, stats


RISK_AMOSTRA_FINA = ("Referência de venda com amostra fina ({n} venda(s) avulsa(s) < {min_n}) — a mediana pode não "
                     "representar o mercado; conferir as vendas no eBay antes de comprar")
ACTION_AMOSTRA_FINA = "Conferir as vendas realizadas no eBay (link) antes de comprar"
RISK_REF_PEDIDA = ("Sem venda realizada no eBay US: referência é o menor anúncio ATIVO (US$ {usd:.2f}) — "
                   "pedida, não venda; conferir o preço real de venda antes de comprar")
ACTION_REF_PEDIDA = "Conferir vendas recentes do produto no eBay antes de comprar"


def apply_sold_reference_guards(rows: list, ref_data: dict | None, config: dict) -> dict:
    """Modo `ebay_sold`: GREEN só com VENDA REALIZADA e amostra suficiente.
      - referência de fallback no BIN ativo (pedida) -> YELLOW review_required;
      - menos de MIN_SALES_FOR_PRICE vendas nem chega aqui: não tem preço (ver load_classification_reference);
      - daí até min_sales_for_green - 1 é régua: margem à vista, fora dos aprovados.
    RED/YELLOW e a margem oficial ficam intocados (é confiança, não preço — mesmo
    padrão do freshness guard). No-op fora do modo ebay_sold. Retorna contadores."""
    stats = {"bin_fallback": 0, "amostra_fina": 0}
    if classification_reference_source(config) != "ebay_sold":
        return stats
    entries = (ref_data or {}).get("entries") or {}
    from lib.sold_reference import sold_ref_cfg
    min_n = int((ref_data or {}).get("min_sales_for_green")
                or sold_ref_cfg(config)["min_sales_for_green"])
    for row in rows:
        if not row.sku_id or (row.deal_confidence != "GREEN" and not _is_regua(row)):
            continue
        e = entries.get(row.sku_id)
        if not e or e.get("status") != "ok":
            continue
        kind = e.get("ref_kind") or ""
        if kind not in (REF_KIND_SOLD, REF_KIND_BIN_FALLBACK) and row.deal_confidence == "GREEN":
            _fora_das_aprovadas(row, "checagem_de_vendas_nao_rodou", "Referência sem venda realizada identificada")
        n_unit = int(e["n_unit"] if e.get("n_unit") is not None else e.get("sold_n") or 0)
        if kind == REF_KIND_BIN_FALLBACK:
            _downgrade_to_review(row, RISK_REF_PEDIDA.format(usd=float(e.get("usd") or 0.0)),
                                 ACTION_REF_PEDIDA, "sem venda: referência é anúncio ativo")
            stats["bin_fallback"] += 1
        elif kind == REF_KIND_SOLD and (e.get("thin") or n_unit < min_n):
            risk = RISK_AMOSTRA_FINA.format(n=n_unit, min_n=min_n)
            if row.deal_confidence == "GREEN":       # a de margem baixa já está fora
                row.deal_confidence, row.bucket, row.reject_reason = "RED", "rejected", "poucas_vendas"
                row.main_risk = " | ".join([risk, *row.main_risk.split(" | ")[1:]])
                row.recommended_action = ACTION_AMOSTRA_FINA
            stats["amostra_fina"] += 1
    return stats


def load_and_apply_sold(rows: list, ref_data: dict | None, config: dict,
                        script_dir: Path) -> dict | None:
    """Caminho ÚNICO (single-source e orquestrador) do modo `ebay_sold`: aplica os
    guards de confiança e materializa nas linhas o tipo de referência, nº de vendas,
    link da venda (ou do anúncio ativo do fallback) e o TCGplayer INFORMATIVO
    (us_file: preço, R$ e margem bruta vs TCG). Não muda classificação além dos
    guards. No-op (None) fora do modo ebay_sold. Roda ANTES do freshness guard."""
    if classification_reference_source(config) != "ebay_sold":
        return None
    guards = apply_sold_reference_guards(rows, ref_data, config)
    entries = (ref_data or {}).get("entries") or {}
    refs = config.get("references") or {}
    tcg = load_json_optional(script_dir / (refs.get("us_file") or "data/us_reference.json")) or {}
    tcg_prices = tcg.get("prices") or {}
    fx = config["currency"]["usd_brl"]
    stats = {"venda": 0, "bin_fallback": 0, "sem": 0, **guards}
    for row in rows:
        if not row.sku_id:
            continue
        e = entries.get(row.sku_id)
        if e and e.get("status") == "ok":
            row.ref_kind = e.get("ref_kind") or ""
            row.sold_n = int(e.get("sold_n") or 0)
            row.sold_last = e.get("last_sold") or ""
            row.sold_url = e.get("url") or ""
            if e["usd"] is None and row.reject_reason == "sem_referencia_us":
                _para_conferir(row, f"sem referência: só {e['n_unit']} venda(s)")
                row.reject_reason, row.main_risk, row.recommended_action = "", row.doubt_kind, ACTION_AMOSTRA_FINA
            stats["venda" if row.ref_kind == REF_KIND_SOLD else "bin_fallback"] += 1
        else:
            stats["sem"] += 1
        t = tcg_prices.get(row.sku_id)
        if t:
            row.tcg_ref_usd = float(t)
            row.tcg_ref_brl, row.tcg_margin_pct = compute_ebay_margin(row.price_brl, float(t), fx)
    print(f"  [venda] referência de venda realizada: {stats['venda']} linhas com venda · "
          f"{stats['bin_fallback']} em fallback (BIN ativo, nunca GREEN) · {stats['sem']} sem referência · "
          f"{guards['amostra_fina']} fora dos aprovados por amostra fina · "
          f"{guards['bin_fallback']} GREEN->YELLOW por fallback")
    return stats


def run(args: argparse.Namespace) -> int:
    config = load_yaml(Path(args.config), "config.yaml")
    game = resolve_game(args, config)
    fx_source = resolve_fx_rate(config)
    config["currency"]["_source"] = fx_source
    print(f"  [fx] cambio USD/BRL: {fx_source}")
    registry_data = load_yaml(Path(args.registry), "sku_registry.yaml")
    registry = build_registry(registry_data)

    try:
        listings, source_desc = load_listings(
            args.source, Path(args.mock), config, registry_raw=registry_data.get("skus", []),
        )
    except NotImplementedError as exc:
        print(f"ERRO: {exc}")
        return 2
    except SourceBlockedError as exc:
        # Fonte bloqueada por proteção EXTERNA (Cloudflare WAF / IP reputation).
        # O pipeline está OK; o site é que nega acesso. Condição não-fatal:
        # as outras fontes (--source amazon/liga) seguem operacionais.
        print()
        print("=" * 64)
        print(f"  FONTE BLOQUEADA (externo, não é bug do scanner)")
        print("=" * 64)
        print(f"  Fonte   : {exc.source}")
        print(f"  Motivo  : {exc.detail}")
        if exc.hint:
            print(f"  Nota    : {exc.hint}")
        print("=" * 64)
        return 0

    if not listings:
        # Fonte respondeu mas veio vazia (seletor quebrado, inventário vazio).
        # Isto É um problema real — não confundir com block externo acima.
        print("ERRO: nenhum anúncio carregado — fonte vazia ou quebrada.")
        return 1

    # Referência US de CLASSIFICAÇÃO — independente da fonte BR. Default =
    # TCGPlayer (references.us_file); perfis podem trocar p/ eBay via
    # references.classification_source: ebay (One Piece, operador 2026-08-15).
    ref_data, us_reference = load_classification_reference(config, SCRIPT_DIR)
    print(f"  [ref] classificação vs {classification_reference_label(config)} "
          f"({len(us_reference)} SKUs com preço)")

    rows: list[ScanRow] = []
    for item in listings:
        qty_raw = item.get("qty_avail")
        qty_avail: int | None
        try:
            qty_avail = int(qty_raw) if qty_raw is not None else None
        except (TypeError, ValueError):
            qty_avail = None
        row = ScanRow(
            listing_id=str(item.get("id", "")),
            title_br=item.get("title", ""),
            source=item.get("source", args.source),
            seller=item.get("seller", ""),
            url=item.get("url", ""),
            price_brl=_parse_price(item.get("price_brl", 0.0)),
            qty_avail=qty_avail,
            readings_differ=bool(item.get("readings_differ")),
        )
        classify(row, registry, us_reference, config)
        rows.append(row)

    # Guard de plausibilidade da pedida eBay vs ref TCG (modo eBay apenas) —
    # ANTES do freshness: o RED `ref_venda_descolada_tcg` prevalece sobre o
    # rebaixamento GREEN->YELLOW de referência velha.
    load_and_apply_sell_ref_guard(rows, config, SCRIPT_DIR, ref_data)

    # Modo ebay_sold: guards de confiança (amostra fina / fallback nunca GREEN) +
    # colunas de venda/TCG informativo — ANTES do freshness.
    load_and_apply_sold(rows, ref_data, config, SCRIPT_DIR)
    apply_sales_check(rows, ref_data, config)

    # Freshness guard — referência US velha pode inflar margem em GREEN falso (o
    # modo de falha histórico dos tins). Acima da validade, rebaixa GREEN->YELLOW
    # (revisão manual). FP-safe: nunca cria deal, só pede conferência do preço atual.
    stale_age = apply_freshness_downgrade(rows, ref_data, config)
    if stale_age is not None:
        max_age = config.get("deal_criteria", {}).get("max_reference_age_days", 14)
        print(
            f"  [aviso] referência US tem {stale_age} dias (> {max_age}) — GREEN serão "
            f"rebaixados p/ YELLOW (conferência). Rode {reference_rebuild_hint(config)} p/ refrescar."
        )

    # Lado de VENDA (eBay US via Probstein) — enriquecimento INFORMATIVO:
    # preenche as colunas ebay_* sem tocar em classificação/margem oficial.
    load_and_apply_ebay(rows, config, SCRIPT_DIR)
    blank_doubts(rows)

    buckets = {"real_opportunities": [], "review_required": [], "rejected": []}
    for row in rows:
        buckets[output_bucket(row)].append(row)
    # Ordena cada balde por margem total desc — os maiores deltas saltam primeiro.
    for key in buckets:
        buckets[key].sort(
            key=lambda r: r.total_margin_pct if r.total_margin_pct is not None else -1,
            reverse=True,
        )

    # Diretório novo por run — cada scan é fresco, nada de misturar resultados.
    # Raiz por JOGO (Pokémon = results/ histórico; One Piece = results/onepiece/).
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = results_root_for(game, SCRIPT_DIR) / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    for key in buckets:
        write_csv(buckets[key], out_dir / f"{key}.csv", csv_columns(config))

    xlsx_path = out_dir / f"sealed_scan_{stamp}.xlsx"
    xlsx_ok = write_xlsx(buckets, config, source_desc, xlsx_path)

    print()
    print("=" * 64)
    print("  TCG SEALED ARBITRAGE SCANNER")
    print("=" * 64)
    print(f"  Fonte             : {source_desc}")
    route_label = (config.get("route") or {}).get("label")
    if route_label:
        print(f"  Rota              : {route_label}")
    print(f"  Referência US     : {', '.join(config['sources']['usa'])}")
    print(f"  Câmbio USD/BRL    : {config['currency']['usd_brl']:.4f}  [{config['currency'].get('_source', 'manual')}]")
    print(f"  Anúncios lidos    : {len(rows)}")
    print(f"  SKUs no registry  : {len(registry)}")
    print("-" * 64)
    print(f"  Oportunidades reais (GREEN) : {len(buckets['real_opportunities'])}")
    print(f"  A conferir (fora do cálculo): {len(buckets['review_required'])}")
    print(f"  Rejeitados                  : {len(buckets['rejected'])}")
    print("-" * 64)
    for row in buckets["real_opportunities"]:
        print(f"  GREEN  {row.listing_id}  {row.sku_name}")
        print(f"         compra R$ {row.price_brl:.2f} | margem venda "
              f"{row.total_margin_pct:.1%} | ROI {row.roi_pct:.1%}")
    for row in buckets["review_required"]:
        print(f"  YELLOW {row.listing_id}  {row.title_br}  [{row.match_confidence}]")
    print("-" * 64)
    print(f"  Resultados em: {out_dir}")
    if xlsx_ok:
        print(f"  XLSX         : {xlsx_path.name}")
    print("=" * 64)
    return 0


def main() -> None:
    from lib.console import harden_stdout
    harden_stdout()  # console Windows cp1252 quebra em títulos Liga/PT-BR
    parser = argparse.ArgumentParser(description="TCG Sealed Arbitrage Scanner (Brasil -> EUA)")
    parser.add_argument("--game", default=None, choices=sorted(GAME_PROFILES),
                        help="perfil de jogo (default: game: do --config, senão pokemon; "
                             "define config/registry/results)")
    parser.add_argument("--source", default="mock",
                        choices=["mock", "amazon", "olx", "mercadolivre", "liga"],
                        help="fonte dos anúncios (default: mock)")
    parser.add_argument("--config", default=None,
                        help="caminho do config.yaml (default: do --game)")
    parser.add_argument("--registry", default=None,
                        help="caminho do sku_registry.yaml (default: do --game)")
    parser.add_argument("--mock", default=str(SCRIPT_DIR / "mock_data" / "liga_listings.json"),
                        help="caminho do JSON de anúncios mockados")
    args = parser.parse_args()
    args.game = resolve_cli_game(args)
    profile = GAME_PROFILES[args.game]
    if not args.config:
        args.config = str(SCRIPT_DIR / profile["config"])
    if not args.registry:
        args.registry = str(SCRIPT_DIR / profile["registry"])
    sys.exit(run(args))


if __name__ == "__main__":
    main()
