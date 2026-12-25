#!/usr/bin/env python3
"""
snapshot.py — gera a TABELA DE ENTREGA em Markdown a partir do scan.

⭐ ESTE É O GERADOR CANÔNICO E OBRIGATÓRIO DA ENTREGA (ver README invariante #7).
Quando for entregar o resultado de um scan ao operador, há **um caminho só**:
rode este script sobre o `unified_deals.csv` da run e cole/mostre o markdown
que ele gerou — NUNCA monte a tabela à mão. O formato (colunas, ordem, links,
quantidades, flags de suspeita) é a única fonte de verdade do layout.

⭐ MODELO DE ENTREGA (2026-06-20, padrão MYP cross-scanner — operador):
A entrega é **AGRUPADA POR PRODUTO** (SKU canônico), não uma lista plana de
anúncios. Cada produto traz, no estilo da tabela do MYP:
  - Status (🟢 GREEN / 🟡 YELLOW / 🔴 RED),
  - Produto canônico (nome) + Tipo,
  - **Ref. Nacional (R$)** = menor preço BR disponível agora (melhor entrada),
  - **Ref. TCG (R$)** = preço de referência TCGplayer Market (US$→R$),
  - Margem venda % (decide o corte) e ROI aquisição % (informativo) + Δ R$/unid,
    calculados na Ref. Nacional vs a referência de venda,
  - **Qtd total disp.** (soma do estoque de todas as ofertas) + **Nº ofertas**,
  - coluna `Links` combinada `[oferta](url_BR) · [TCG](url_tcg)`.
E, logo abaixo de cada produto acionável, o **detalhamento das quantidades e
preços disponíveis de cada unidade** (escada de ofertas): por anúncio, o
vendedor, a fonte, a quantidade disponível e o preço BR — porque o operador
importa em LOTE e quer ver cada unidade disponível e seu preço.

Lê o `unified_deals.csv` produzido por `run_all_sources.py` (a saída canônica
do orquestrador). Se não houver `unified_deals.csv`, cai pros CSVs por bucket
legados (`real_opportunities.csv` etc.) só por compatibilidade.

Uso:
    python scripts/snapshot.py
        # -> usa o results/unified_* mais recente
        # -> escreve snapshots/scan-YYYY-MM-DD-HHMM.md
    python scripts/snapshot.py --scan-dir results/unified_20260615_154401
        # -> aponta um diretório de scan específico
    python scripts/snapshot.py --all
        # -> agrega TODAS as runs em results/ (modo legado por-bucket)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from urllib.parse import quote

import yaml

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
OUT_DIR = ROOT / "snapshots"
REGISTRY = ROOT / "sku_registry.yaml"

# Perfis por jogo (espelho do GAME_PROFILES do scanner — o snapshot é
# standalone de propósito): raiz de resultados própria por jogo, registry
# próprio (links TCG), tag/título próprios. Pokémon = paths históricos.
GAME_PROFILES = {
    "pokemon": {"results_subdir": "", "registry": "sku_registry.yaml",
                "tag": "pokemon", "title_suffix": "", "file_infix": ""},
    "onepiece": {"results_subdir": "onepiece", "registry": "sku_registry_onepiece.yaml",
                 "tag": "onepiece", "title_suffix": " — One Piece",
                 "file_infix": "onepiece-"},
}


def load_tcg_product_ids(registry_path: Path | None = None) -> dict[str, int]:
    path = registry_path or REGISTRY
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: dict[str, int] = {}
    for sku in data.get("skus", []) or []:
        sid = sku.get("id")
        pid = sku.get("tcgplayer_product_id")
        if sid and pid:
            out[sid] = pid
    return out


TCG_PRODUCT_IDS = load_tcg_product_ids()


def results_root_for(game: str) -> Path:
    sub = GAME_PROFILES[game]["results_subdir"]
    return RESULTS / sub if sub else RESULTS


def latest_unified_dir(results_root: Path | None = None) -> Path | None:
    root = results_root if results_root is not None else RESULTS
    dirs = sorted(root.glob("unified_*"), key=lambda d: d.stat().st_mtime, reverse=True)
    return dirs[0] if dirs else None


def load_run_meta(scan_dir: Path | None) -> dict:
    """run_meta.json do run (rota + referências), escrito por run_all_sources.
    Tolerante: runs antigos não têm o arquivo -> {} (cabeçalho degrada limpo)."""
    if not scan_dir:
        return {}
    p = scan_dir / "run_meta.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


DISCARD_LABELS = {
    "sem_match_no_registry": "fora do catálogo",
    "idioma_nao_ingles": "outro idioma",
    "produto_aberto_usado": "aberto/usado",
    "nao_e_selado": "carta avulsa ou acessório",
    "lacre_nao_confirmado": "sem prova de lacre",
    "relacrado_ou_replica": "relacrado ou réplica",
    "parte_do_produto": "meia caixa",
}


def coverage_gaps(meta: dict) -> list[str]:
    """Fontes que falharam, vieram vazias ou incompletas neste run (run_meta.json)."""
    out: list[str] = []
    for src_info in meta.get("source_status") or []:
        name, status = src_info.get("source", "?"), src_info.get("status")
        if status == "blocked":
            out.append(f"{name}: bloqueada pelo site")
        elif status == "failed":
            out.append(f"{name}: falhou")
        elif not src_info.get("n_listings"):
            out.append(f"{name}: nenhum anúncio")
        out.extend(f"{name}: {g}" for g in src_info.get("gaps") or [])
    return [_cell(x) for x in out]


def _age_days(iso: str) -> int | None:
    try:
        dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return (datetime.now(timezone.utc) - dt).days


def _bucket_from_confidence(conf: str) -> str:
    """Mapeia a coluna `Confiança do deal` (GREEN/YELLOW/RED) do unified_deals.csv
    para o nome de bucket interno usado pelo resto do snapshot."""
    return {
        "GREEN": "real_opportunities",
        "YELLOW": "review_required",
        "RED": "rejected",
    }.get((conf or "").strip().upper(), "rejected")


def margem_venda(compra, ref) -> float | None:
    """Margem VENDA em % = (referência - compra) / referência. None sem os dois preços."""
    if not compra or not ref or compra <= 0 or ref <= 0:
        return None
    return (ref - compra) / ref * 100.0


def roi_aquisicao(compra, ref) -> float | None:
    """ROI em % = (referência - compra) / compra. Informativo: nunca filtra nem ordena."""
    if not compra or not ref or compra <= 0 or ref <= 0:
        return None
    return (ref - compra) / compra * 100.0


def _row_margin(r: dict) -> float | None:
    """Margem venda da linha. CSV anterior a 2026-12-22 traz "Margem total %" na base
    COMPRA: convertida por X/(1+X), nunca misturada com a base nova."""
    v = _to_float(r.get("Margem venda %"))
    if v is not None:
        return v
    antiga = _to_float(r.get("Margem total %"))
    return None if antiga is None or antiga <= -100 else antiga / (1.0 + antiga / 100.0)


_MARGIN_KEYS = ("Margem venda %", "Margem total %", "ROI aquisição %", "Lucro bruto (R$)",
                "Margem vs eBay %", "Margem vs TCG %")


def _apply_doubt(r: dict) -> None:
    """Linha a conferir (status gravado pelo scanner; CSV antigo: YELLOW ou margem suspeita em RED)
    fica sem margem e fora da conta."""
    if (r["_bucket"] == "review_required" or (r.get("Motivo da conferência") or "").strip()
            or (r.get("Motivo de rejeição") or "").strip() in ("margem_anomala", "ref_venda_descolada_tcg")):
        r["_bucket"], r["_total"] = "review_required", None
        for k in _MARGIN_KEYS:
            if k in r:
                r[k] = ""


NO_SALES = "sem checagem de vendas"
_AVISO_REASONS = ("poucas_vendas", "referencia_nao_e_mercado", "checagem_de_vendas_nao_rodou")


def aviso(r: dict) -> str:
    return (r.get("Aviso") or "").strip()


def approval_line(rows: list[dict]) -> str:
    ok = [r for r in rows if r["_bucket"] == "real_opportunities"]
    sem = sum(NO_SALES in aviso(r) for r in ok)
    return f"Aprovadas com vendas conferidas: {len(ok) - sem} · aprovadas sem checagem de vendas: {sem}"


def notice_lines(rows: list[dict], sold_mode: bool = False) -> list[str]:
    """Todo aviso do CSV/XLSX fora da lista "A conferir" (que já mostra o risco de cada linha)."""
    avisadas = [r for r in rows if r["_bucket"] != "review_required"
                and (aviso(r) or (r.get("Motivo de rejeição") or "").strip() in _AVISO_REASONS)]
    lines = [f"_{approval_line(rows)}_", ""]
    if not avisadas:
        return lines
    lines += ["## ⚠️ Avisos por anúncio", "", "| Onde | Título | Status | Aviso | Links |", "|---|---|---|---|---|"]
    for r in avisadas:
        risco = (r.get("Risco principal") or "").strip() if r.get("Motivo de rejeição") in _AVISO_REASONS else ""
        lines.append(f"| {src(r)} | {_cell(r.get('Título (BR)') or '')} | {_bucket_label(r['_bucket'], r.get('_total'))} | "
                     f"{_cell(' — '.join(filter(None, (aviso(r), risco))))} | {links_cell(r, sold_mode=sold_mode)} |")
    return lines + [""]


def doubt_lines(rows: list[dict], sold_mode: bool = False) -> list[str]:
    """Lista à parte: os dois preços, os dois links e o motivo, na ordem da coleta."""
    doubts = [r for r in rows if r["_bucket"] == "review_required"]
    lines = ["## 🟡 A conferir (fora do cálculo de arbitragem)", ""]
    if not doubts:
        return lines + ["_Nenhum anúncio a conferir._", ""]
    kinds = Counter((r.get("Motivo da conferência") or "").strip() or "sem motivo registrado" for r in doubts)
    lines += ["Por motivo: " + " · ".join(f"{k} {n}" for k, n in kinds.most_common()), "",
              "| Onde | Título | Produto | Preço BR (R$) | Ref. (R$) | Motivo | Links |",
              "|---|---|---|---:|---:|---|---|"]
    for r in doubts:
        motivo = " — ".join(filter(None, ((r.get("Motivo da conferência") or "").strip(),
                                         (r.get("Risco principal") or "").strip(), aviso(r))))
        lines.append(f"| {src(r)} | {_cell(r.get('Título (BR)') or '')} | {_cell(r.get('Produto (canônico)') or '-')} | "
                     f"{fmt_brl(r.get('Preço BR (R$)'))} | {fmt_brl(r.get('Preço US (R$)'))} | {_cell(motivo)} | "
                     f"{links_cell(r, sold_mode=sold_mode)} |")
    return lines + [""]


def _is_unpriced_product(r: dict) -> bool:
    """Produto reconhecido mas sem margem: match ambíguo ou SKU sem referência.
    Aparece na entrega com "-" (antes sumia em silêncio)."""
    return (r["_bucket"] == "review_required"
            or (r.get("Motivo de rejeição") or "").strip() == "sem_referencia_us")


def count_discarded(scan_dir: Path) -> dict[str, int]:
    """Anúncios fora da entrega, por motivo (sem match, outro idioma, usado...)."""
    p = scan_dir / "unified_deals.csv"
    out: dict[str, int] = {}
    if not p.exists():
        return out
    with p.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            r["_bucket"] = _bucket_from_confidence(r.get("Confiança do deal"))
            if _row_margin(r) is None and not _is_unpriced_product(r):
                motivo = (r.get("Motivo de rejeição") or "").strip() or "sem_margem"
                out[motivo] = out.get(motivo, 0) + 1
    return out


def collect_rows_unified(scan_dir: Path, include_unpriced: bool = False) -> list[dict]:
    """Lê o unified_deals.csv (saída canônica de run_all_sources.py). Com
    `include_unpriced` entram também os produtos sem margem calculável."""
    p = scan_dir / "unified_deals.csv"
    if not p.exists():
        return []
    rows: list[dict] = []
    with p.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            r["_bucket"] = _bucket_from_confidence(r.get("Confiança do deal"))
            r["_total"] = _row_margin(r)
            _apply_doubt(r)
            if r["_total"] is None and not (include_unpriced and _is_unpriced_product(r)):
                continue
            rows.append(r)
    rows.sort(key=lambda r: r["_total"] if r["_total"] is not None else -1e9, reverse=True)
    return rows


def collect_rows_legacy(latest_only: bool = False,
                        results_root: Path | None = None) -> list[dict]:
    """Modo legado: agrega os CSVs por bucket (real_opportunities.csv etc.)
    produzidos pelo `sealed_arbitrage_scanner.py` (1 fonte por vez)."""
    rows: list[dict] = []
    root = results_root if results_root is not None else RESULTS
    dirs = sorted(root.glob("*/"))
    if latest_only and dirs:
        dirs = [dirs[-1]]
    for d in dirs:
        for fn in ["real_opportunities.csv", "review_required.csv", "rejected.csv"]:
            p = d / fn
            if not p.exists():
                continue
            with p.open(encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    r["_bucket"] = fn.replace(".csv", "")
                    r["_total"] = _row_margin(r)
                    _apply_doubt(r)
                    if r["_total"] is None and not _is_unpriced_product(r):
                        continue
                    rows.append(r)
    rows.sort(key=lambda r: r["_total"] if r["_total"] is not None else -1e9, reverse=True)
    return rows


def _bucket_label(bucket: str, margin: float | None) -> str:
    if bucket == "real_opportunities":
        return "🟢 GREEN"
    if bucket == "review_required":
        return "🟡 YELLOW"
    if (margin or 0) >= 30:
        return "🟠 RED+"
    if (margin or 0) >= 0:
        return "🔴 RED"
    return "⚫ RED–"


def src(r: dict) -> str:
    aid = r.get("ID Anúncio", "")
    if aid.startswith("LIGA-"):
        return "Liga"
    if aid.startswith("OLX-"):
        return "OLX"
    if aid.startswith("AMZ-") or aid.startswith("AMAZON-"):
        return "Amazon"
    fonte = (r.get("Fonte") or "").strip()
    return fonte or "?"


def tcg_link(r: dict) -> str:
    sku = (r.get("SKU") or "").strip()
    pid = TCG_PRODUCT_IDS.get(sku)
    if pid:
        return f"https://www.tcgplayer.com/product/{pid}"
    return ""


def ebay_link(r: dict) -> str:
    """URL do menor anúncio ativo no eBay US (coluna `eBay URL` do CSV, escrita
    pelo pipeline a partir do ebay_reference.json). Vazia = sem link (nunca
    inventamos URL — sem referência eBay a célula simplesmente não tem [eBay])."""
    return (r.get("eBay URL") or "").strip()


def _to_float(v):
    if v in (None, "", "-", "?"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt_brl(v) -> str:
    if v in (None, "", "-"):
        return "-"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"R$ {f:.2f}".replace(".", ",")


def fmt_pct(v) -> str:
    if v in (None, "", "-"):
        return "-"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:.1f}%".replace(".", ",")


def _cell(text: str) -> str:
    """Texto de terceiro (título, vendedor) no markdown: sem partir a linha nem virar link ou HTML."""
    limpo = str(text).translate(str.maketrans("|[]<>`", "/()‹›'")).replace("://", ": //")
    limpo = re.sub(r"(?i)www\.", "www .", limpo).replace("@", " (at) ")   # o GitHub liga sozinho
    return " ".join(re.sub(r"%(?=%)", "% ", limpo).split())   # "%%" abre comentário no Obsidian


def fmt_qty(v) -> str:
    """Qtd disponível (estoque do vendedor). '?' quando o adapter não parseou."""
    if v in (None, "", "-"):
        return "?"
    try:
        return str(int(float(v)))
    except (TypeError, ValueError):
        return str(v)


def is_suspect(r: dict) -> bool:
    """True quando o deal precisa de conferência manual antes de comprar:
    match ambíguo (YELLOW) ou risco sinalizado (margem anômala / variante
    trocada). O scanner não casa por engano — mas marca pra revisão."""
    if r["_bucket"] == "review_required":
        return True
    risco = (r.get("Risco principal") or "").lower()
    return any(t in risco for t in ("anômal", "anomal", "trocad", "variante", "verifique", "confirm"))


import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from lib.chat_format import reference_price
from lib.new_sets import notes as new_set_notes

def md_link(label: str, url: str) -> str:
    """Link markdown clicável. Percent-encoda chars inválidos (espaço, aspas,
    apóstrofo, parênteses) sem re-encodar %XX existentes — o site Liga One Piece
    emite URLs com espaço cru no `prod=` e link com espaço não abre a página na
    entrega. Parênteses ((ING), (Kit Pré-Lançamento)) também são encodados: em
    `[label](url)` o `)` cru fecha o link no primeiro parêntese e o wrap `<url>`
    não é respeitado por todo renderizador (operador viu oferta truncada no
    remote-control, 2026-08-04) — %28/%29 abre igual no site. O adapter já
    sanitiza na coleta (liga_adapter._sanitize_product_url); aqui é a mesma
    defesa pra CSVs antigos re-snapshotados."""
    if not url or not url.lower().startswith(("http://", "https://")):
        return label
    url = quote(url, safe="%/?&=:+,*")
    return f"[{label}]({url})"


def sold_link(r: dict) -> tuple[str, str]:
    """(rótulo, url) do link eBay no modo `ebay_sold`: a VENDA mais recente
    (`Venda eBay URL`, rótulo "eBay vendido"); no fallback do menor anúncio ativo
    (`Tipo de referência: bin_ativo_fallback`) ou sem a coluna, o anúncio ativo
    ("eBay ativo" — honesto: não é venda). Vazio = sem link (nunca inventamos)."""
    url = (r.get("Venda eBay URL") or "").strip()
    kind = (r.get("Tipo de referência") or "").strip()
    if url:
        return ("eBay ativo" if kind == "bin_ativo_fallback" else "eBay vendido"), url
    bin_url = ebay_link(r)
    return ("eBay ativo", bin_url) if bin_url else ("", "")


def links_cell(r: dict, sold_mode: bool = False) -> str:
    """Coluna `Links` combinada (modelo de tabela do MYP, padrão cross-scanner —
    operador 2026-06-19): `[oferta](url_BR) · [TCG](url_tcg) · [eBay](url_ebay)`
    numa célula só. `oferta` = anúncio BR (Liga/OLX/Amazon/ML); `TCG` = página
    TCGplayer de referência (classificação); `[eBay]` = menor anúncio ativo no
    eBay US, o mercado de VENDA (via Probstein) — informativo, presente só
    quando a referência eBay do run cobriu o SKU. Só inclui o que existir;
    sem nenhum, vira '—'. (Contrato atualizado em 2026-08-03: 3º link [eBay].)"""
    parts = []
    liga_url = (r.get("URL") or "").strip()
    tcg_url = tcg_link(r)
    ebay_url = ebay_link(r)
    if sold_mode:
        # Modo ebay_sold (Pokémon, 2026-11-16): `[oferta] · [eBay vendido] · [TCG]` —
        # a referência que classifica é a venda; o TCG segue em TODA linha.
        label, url = sold_link(r)
        if liga_url:
            parts.append(md_link("oferta", liga_url))
        if url:
            parts.append(md_link(label, url))
        if tcg_url:
            parts.append(md_link("TCG", tcg_url))
        return " · ".join(parts) if parts else "—"
    if liga_url:
        parts.append(md_link("oferta", liga_url))
    if tcg_url:
        parts.append(md_link("TCG", tcg_url))
    if ebay_url:
        parts.append(md_link("eBay", ebay_url))
    return " · ".join(parts) if parts else "—"


# ──────────────────────────────────────────────────────────────────────────
# Agrupamento por produto (SKU canônico) — modelo de entrega 2026-06-20
# ──────────────────────────────────────────────────────────────────────────
def _group_key(r: dict) -> str:
    """Chave de agrupamento: SKU canônico. Anúncios sem SKU (ambíguos / sem
    match) caem num pseudo-grupo por título pra não serem perdidos."""
    sku = (r.get("SKU") or "").strip()
    if sku:
        return f"sku::{sku}"
    prod = (r.get("Produto (canônico)") or "").strip()
    if prod:
        return f"prod::{prod}"
    return f"titulo::{(r.get('Título (BR)') or '?').strip()}"


_BUCKET_RANK = {"real_opportunities": 0, "review_required": 1, "rejected": 2}


def group_products(rows: list[dict], sold_mode: bool = False) -> list[dict]:
    """Agrupa anúncios pelo produto canônico e consolida, por grupo:

      - melhor bucket (GREEN > YELLOW > RED),
      - **referência nacional** = menor preço BR disponível agora (melhor entrada),
      - mediana BR (contexto do mercado nacional),
      - **referência TCG** (US$ e R$) — única por SKU,
      - margem na referência nacional + Δ R$/unid,
      - quantidade total disponível (soma) e nº de ofertas,
      - a oferta "líder" (mais barata) p/ o link da coluna Links,
      - a escada de ofertas (todas as unidades disponíveis, BR asc).

    Linha a conferir não entra em grupo nenhum (ver `doubt_lines`), e ofertas, unidades e mediana
    contam só as do mesmo status da referência: a de régua não soma no total do produto aprovado.

    Retorna a lista ordenada pela melhor margem desc.
    """
    groups: dict[str, list[dict]] = {}
    for r in (r for r in rows if r.get("_bucket") != "review_required"):
        groups.setdefault(_group_key(r), []).append(r)

    out: list[dict] = []
    for key, listings in groups.items():
        # escada de unidades disponíveis: BR asc (mais barata primeiro)
        ladder = sorted(
            listings,
            key=lambda x: (_to_float(x.get("Preço BR (R$)")) is None, _to_float(x.get("Preço BR (R$)")) or 0.0),
        )

        # Oferta de REFERÊNCIA = a mais barata que é um deal AUTO-CONSISTENTE
        # (tem preço BR **E** referência TCG na MESMA linha). Todo o cabeçalho do
        # produto — preço nacional, margem, Δ, status e link — sai DESSA única
        # oferta. Nunca cruzamos campos de anúncios diferentes: senão a linha
        # mostraria uma margem (ex.: BR de um anúncio × TCG de outro) que não
        # existe em nenhuma oferta real e o link levaria a um preço diferente do
        # exibido. Fallback: a mais barata, se nenhuma tiver referência TCG.
        #
        # ⭐ Dentre as válidas, prefira o MELHOR bucket (GREEN > YELLOW > RED) antes
        # de "a mais barata". Senão uma oferta RED barata anômala (ex.: acessório
        # mal-casado a R$64 com margem 1600% que o scanner já marcou margem_anomala,
        # ou um anúncio abaixo do preço mínimo) viraria a referência, herdaria o
        # bucket RED pro grupo INTEIRO e ESCONDERIA ofertas GREEN legítimas do mesmo
        # produto da entrega. A oferta mais barata sempre tem a MAIOR margem, então
        # uma RED-mais-barata só acontece por motivo NÃO-margem (anômala / abaixo do
        # mínimo / sem ref) — exatamente os casos a pular como referência. `valid`
        # herda a ordem BR-asc do `ladder`, então o primeiro do melhor bucket é a
        # entrada mais barata daquele bucket (auto-consistência preservada).
        valid = [
            x for x in ladder
            if _to_float(x.get("Preço BR (R$)")) is not None
            and _to_float(x.get("Preço US (R$)")) is not None
        ]
        if valid:
            best_rank = min(_BUCKET_RANK.get(x.get("_bucket"), 9) for x in valid)
            ref = next(x for x in valid if _BUCKET_RANK.get(x.get("_bucket"), 9) == best_rank)
        else:
            ref = ladder[0] if ladder else listings[0]

        counted = [x for x in listings if x.get("_bucket") == ref.get("_bucket")]
        br_prices = [p for p in (_to_float(x.get("Preço BR (R$)")) for x in counted) if p is not None]
        qtys = [q for q in (_to_float(x.get("Qtd disponível")) for x in counted) if q is not None]
        qtd_partial = len(qtys) < len(counted)

        br_ref = _to_float(ref.get("Preço BR (R$)"))
        tcg_brl = _to_float(ref.get("Preço US (R$)"))
        margem = margem_venda(br_ref, tcg_brl)
        delta = tcg_brl - br_ref if margem is not None else None
        if margem is None:
            margem = ref.get("_total")

        # Lado de VENDA (eBay US) — da MESMA oferta de referência do grupo
        # (nunca cruzamos campos de anúncios diferentes). Colunas informativas;
        # CSV antigo sem as colunas eBay -> None -> células '-'.
        ebay_usd = _to_float(ref.get("eBay menor anúncio (US$)"))
        ebay_brl = _to_float(ref.get("eBay menor anúncio (R$)"))
        ebay_margem = margem_venda(br_ref, ebay_brl)

        # Modo ebay_sold: "Preço US" é a VENDA; o TCGplayer informativo vem das colunas
        # `Ref. TCG`. Margem vs TCG recalculada na MESMA oferta de referência.
        tcg_info_brl = _to_float(ref.get("Ref. TCG (R$)"))
        tcg_info_margem = margem_venda(br_ref, tcg_info_brl)

        out.append(
            {
                "sold_mode": sold_mode,
                "ref_kind": (ref.get("Tipo de referência") or "").strip(),
                "sold_n": (ref.get("Nº vendas") or "").strip(),
                "sold_last": (ref.get("Última venda") or "").strip(),
                "tcg_info_usd": _to_float(ref.get("Ref. TCG (US$)")),
                "tcg_info_brl": tcg_info_brl,
                "tcg_info_margem": tcg_info_margem,
                "key": key,
                "produto": ref.get("Produto (canônico)") or "(ambíguo)",
                "tipo": (ref.get("Tipo") or "").strip() or "—",
                "colecao": (ref.get("Coleção") or "").strip() or "—",
                "sku": (ref.get("SKU") or "").strip(),
                "bucket": ref.get("_bucket", "rejected"),
                "br_ref": br_ref,            # referência nacional (oferta válida mais barata)
                "br_max": max(br_prices) if br_prices else None,
                "br_median": median(br_prices) if br_prices else None,
                "tcg_usd": _to_float(ref.get("Preço US (US$)")),
                "tcg_brl": tcg_brl,          # referência TCGplayer (R$)
                "ebay_usd": ebay_usd,        # menor anúncio ativo eBay US (US$)
                "ebay_brl": ebay_brl,        # idem em R$ (câmbio do scan)
                "ebay_margem": ebay_margem,  # informativa; nunca classifica
                "margem": margem,
                "roi": roi_aquisicao(br_ref, tcg_brl),
                "delta": delta,
                "qtd_total": int(sum(qtys)) if qtys else None,
                "qtd_partial": qtd_partial,  # algum anúncio sem estoque parseado
                "n_ofertas": len(counted),
                "ref": ref,
                "leader": ref,               # alias retrocompat (== ref)
                "ladder": ladder,
                "suspect": any(is_suspect(x) for x in listings),
            }
        )

    out.sort(key=lambda g: (g["margem"] if g["margem"] is not None else -1e9), reverse=True)
    return out


def group_status_label(g: dict) -> str:
    note = aviso(g.get("ref") or {}) if g["bucket"] == "real_opportunities" else ""
    return _bucket_label(g["bucket"], g["margem"]) + (f" · {note}" if note else "")


def fmt_qtd_total(g: dict) -> str:
    """Qtd total do produto. `N+?` quando algum anúncio não teve estoque parseado
    (a soma é um piso, não um total exato); `?` quando nenhum teve."""
    t = g.get("qtd_total")
    if t is None:
        return "?"
    return f"{t}+?" if g.get("qtd_partial") else str(t)


def group_links_cell(g: dict) -> str:
    """Links combinados do grupo: oferta da unidade de REFERÊNCIA (a mais barata
    com referência TCG — a mesma que dá o preço/margem do cabeçalho) + TCG."""
    return links_cell(g["ref"], sold_mode=g.get("sold_mode", False))


def sold_price_cell(g: dict) -> str:
    """'Venda eBay (R$)': mediana 90d linkada à venda mais recente (ou ao anúncio
    ativo do fallback). Sem link -> '(sem link de referência)' (reference_price)."""
    return reference_price(fmt_brl(g["tcg_brl"]), sold_link(g["ref"])[1])


def sold_n_cell(g: dict) -> str:
    """'Nº vendas': n da mediana; fallback no anúncio ativo = '0 · pedida'."""
    if g.get("ref_kind") == "bin_ativo_fallback":
        return "0 · pedida"
    return g.get("sold_n") or "-"


def tcg_info_cell(g: dict) -> str:
    return reference_price(fmt_brl(g["tcg_info_brl"]), tcg_link(g["ref"]))


def group_risco(g: dict) -> str:
    """Avisos distintos do grupo, o da oferta de referência primeiro. O risco de uma oferta
    RED só aparece quando não há outra a conferir: ela não está à venda na entrega."""
    ref = g.get("ref")
    ofertas = sorted(g["ladder"], key=lambda x: x is not ref)
    suspeitas = [x for x in ofertas if is_suspect(x)]
    vivas = [x for x in suspeitas if x["_bucket"] != "rejected"] or suspeitas
    avisos: dict[str, str] = {}
    for x in ofertas:
        risco = (x.get("Risco principal") or "").strip()
        if x is ref and x["_bucket"] == "real_opportunities" and not is_suspect(x):
            risco = risco.partition(" | ")[2]      # verde: só a nota, não o texto padrão
        elif not any(x is v for v in vivas):
            continue
        if risco:       # o mesmo aviso com outra margem não é outro aviso
            avisos.setdefault(re.sub(r"-?[\d.,]+%", "%", risco), risco)
    return " · ".join(avisos.values()) or "match ambíguo (1 anúncio casa com 2+ SKUs)"


# ──────────────────────────────────────────────────────────────────────────
# 3ª tabela: Decisão de venda (análise técnica US) — ADITIVA (2026-08-29)
# ──────────────────────────────────────────────────────────────────────────
def analysis_for_scan(results_root: Path, scan_dir_used: Path | None) -> dict | None:
    """analysis.json do `analysis_*` mais recente CUJO scan_dir casa a run
    entregue (gerado por analyze_sealed.py). Sem artefato casando → None e a
    entrega sai BYTE-IDÊNTICA à de sempre (travado em teste). Qualquer erro de
    leitura = None (a análise é informativa; nunca derruba a entrega)."""
    if scan_dir_used is None:
        return None
    try:
        dirs = sorted(results_root.glob("analysis_*"),
                      key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for d in dirs:
        p = d / "analysis.json"
        # try POR ARQUIVO: um analysis.json truncado (run interrompida) não
        # pode esconder um artefato VÁLIDO mais antigo do mesmo scan.
        try:
            if not p.exists():
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("scan_dir") == scan_dir_used.name:
            return data
    return None


def analysis_section_lines(analysis: dict) -> list[str]:
    """Seção "Decisão de venda" — o render vem de lib/analysis/report.py
    (fonte única de formato; aqui só embutimos). lib ausente → seção vazia."""
    import sys as _sys
    root = str(ROOT)
    if root not in _sys.path:
        _sys.path.insert(0, root)
    try:
        from lib.analysis.report import decision_table_lines
    except ImportError:
        return []
    lines = ["## 📊 Decisão de venda por produto (análise técnica US — informativa)", ""]
    lines.extend(decision_table_lines(analysis))
    lines.append("")
    lines.append(
        "_Classificação TÉCNICA (rótulos neutros) da camada de análise "
        "(`analyze_sealed.py`): 🟢 JANELA_VENDA = listar ao chegar (~ciclo de "
        f"{analysis.get('cycle_days', '?')}d) · 🔵 MANTER_xxD = segurar além do "
        "ciclo · ⛔ EVITAR_COMPRA = lucro líquido negativo hoje e em todos os "
        "horizontes · ⚪ DADOS_INSUFICIENTES = sem base (nunca estimamos no "
        "chute). Lucros LÍQUIDOS usam o fator agregado "
        f"×{analysis.get('net_factor', '?')} — diferente da margem BRUTA das "
        "tabelas acima, que segue intocada. NÃO altera GREEN/YELLOW/RED. "
        "Detalhe completo (sinais, cenários, evidências): "
        "`python scripts/analysis_report.py`. Decisão de capital é do operador._"
    )
    lines.append("")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(description="Gera a tabela de ENTREGA (Markdown) do scan de selados.")
    ap.add_argument(
        "--scan-dir",
        help="Diretório de uma run específica (ex.: results/unified_20260615_154401). "
             "Default: o results/unified_* mais recente.",
    )
    ap.add_argument(
        "--all",
        action="store_true",
        help="Modo legado: agrega TODAS as runs por bucket (real_opportunities.csv etc.).",
    )
    ap.add_argument(
        "--latest",
        action="store_true",
        help="(legado, com --all) só a run mais recente por bucket.",
    )
    ap.add_argument(
        "--game",
        default="pokemon",
        choices=sorted(GAME_PROFILES),
        help="perfil de jogo: define a raiz de resultados (results/ vs "
             "results/onepiece/), o registry dos links TCG e a tag/título.",
    )
    args = ap.parse_args()

    game = args.game
    profile = GAME_PROFILES[game]
    global TCG_PRODUCT_IDS
    if game != "pokemon":
        # Links TCG do registry do jogo. Só dentro do main(): o dict módulo-level
        # continua o Pokémon default (testes o monkeypatcham via setitem).
        TCG_PRODUCT_IDS = load_tcg_product_ids(ROOT / profile["registry"])
    results_root = results_root_for(game)

    legacy = False
    scan_dir_used: Path | None = None
    if args.all:
        rows = collect_rows_legacy(latest_only=args.latest, results_root=results_root)
        legacy = True
        scope = "última run (legado)" if args.latest else "todas as runs em `results/` (legado)"
    else:
        scan_dir = Path(args.scan_dir) if args.scan_dir else latest_unified_dir(results_root)
        if scan_dir is None:
            # Sem unified_* — cai pro legado por-bucket pra não falhar silenciosamente.
            rows = collect_rows_legacy(latest_only=True, results_root=results_root)
            legacy = True
            scope = "última run (legado — sem unified_deals.csv)"
        else:
            rows = collect_rows_unified(scan_dir, include_unpriced=True)
            scan_dir_used = scan_dir
            scope = f"`{scan_dir.name}`"
            if not rows:
                raise SystemExit(
                    f"ERRO: {scan_dir / 'unified_deals.csv'} não tem linhas válidas. "
                    "Rode `python run_all_sources.py` primeiro."
                )
    meta = load_run_meta(scan_dir_used)
    # Modo da referência de CLASSIFICAÇÃO deste run (run_meta.json): 'tcg'
    # (default/histórico) ou 'ebay' (perfil One Piece, operador 2026-08-15 —
    # "para one piece vamos tomar como referência eBay apenas"). No modo ebay
    # as colunas "Preço US" do CSV JÁ carregam o eBay; aqui só rotulamos certo
    # e suprimimos o par informativo eBay (seria duplicata da referência).
    ref_mode = (meta.get("classification_reference") or "tcg").strip().lower()
    ebay_is_ref = ref_mode == "ebay"
    sold_is_ref = ref_mode == "ebay_sold"
    ref_name = "eBay" if ebay_is_ref else "TCG"
    if sold_is_ref:
        ref_name = "venda eBay"
    min_n = meta.get("min_sales_for_green") or 2      # run de antes de 2026-12-22 usava 2

    OUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    out = OUT_DIR / f"scan-{profile['file_infix']}{stamp}.md"

    groups = group_products(rows, sold_mode=sold_is_ref)

    # Contagens por anúncio (referência) e por produto (entrega).
    n_green = sum(1 for r in rows if r["_bucket"] == "real_opportunities")
    n_yellow = sum(1 for r in rows if r["_bucket"] == "review_required")
    n_red = sum(1 for r in rows if r["_bucket"] == "rejected")
    g_green = sum(1 for g in groups if g["bucket"] == "real_opportunities")
    g_red = sum(1 for g in groups if g["bucket"] == "rejected")
    n_counted = n_green + n_red

    lines: list[str] = []
    lines.append("---")
    lines.append("tags:")
    lines.append("  - tcg")
    lines.append("  - arbitragem")
    lines.append(f"  - {profile['tag']}")
    lines.append("  - selado")
    lines.append("  - scan")
    lines.append(f"date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}")
    lines.append(f"hora: {datetime.now(timezone.utc).strftime('%H:%M UTC')}")
    lines.append(f"green: {g_green}")
    lines.append(f"yellow: {n_yellow}")
    lines.append(f"red: {g_red}")
    lines.append("---")
    lines.append("")
    lines.append(f"# Scan TCG Sealed{profile['title_suffix']} — {stamp}")
    lines.append("")
    sources_seen = sorted({src(r) for r in rows})
    ref_desc = ("eBay US menor anúncio ativo (classificação — operador 2026-08-15)"
                if ebay_is_ref else "TCGPlayer Market via tcgcsv.com")
    if sold_is_ref:
        ref_desc = ("eBay US VENDA REALIZADA, mediana 90d (classificação — operador 2026-11-16); "
                    "TCGPlayer = informativo")
    lines.append(
        f"**Fontes BR**: {' + '.join(sources_seen) if sources_seen else '—'} · "
        f"**Referência US**: {ref_desc} · **Escopo**: {scope}"
    )
    lines.append("")
    # ── Rota (compra → venda) + status da referência de VENDA (informativa) ──
    route_label = (meta.get("route_label") or "").strip()
    if route_label:
        lines.append(f"**Rota**: {route_label}")
    if sold_is_ref:
        sold_cap = (meta.get("us_ref_captured_at") or "").strip()
        sold_age = _age_days(sold_cap)
        sold_age_txt = f"capturada há {sold_age}d" if sold_age is not None else "idade desconhecida"
        n_venda = len({g["sku"] for g in groups if g["ref_kind"] == "venda_realizada"})
        n_fb = len({g["sku"] for g in groups if g["ref_kind"] == "bin_ativo_fallback"})
        lines.append(
            "**Venda (classifica)**: venda REALIZADA no eBay US, mediana 90d, só vendas nos EUA — "
            f"{sold_age_txt} · {n_venda} produto(s) com venda · {n_fb} em fallback "
            "(menor anúncio ativo = pedida, nunca GREEN)"
        )
    ebay_cap = (meta.get("ebay_ref_captured_at") or "").strip()
    if ebay_cap:
        stats = meta.get("ebay_stats") or {}
        total = sum(int(stats.get(k) or 0) for k in ("ok", "sem", "outros"))
        age = _age_days(ebay_cap)
        age_txt = f"capturado há {age}d" if age is not None else "idade desconhecida"
        lines.append(
            "**Venda (informativa)**: menor anúncio ativo eBay US "
            f"(pedida, não venda realizada) — {age_txt} · "
            f"{int(stats.get('ok') or 0)}/{total or '?'} SKUs com referência"
        )
    else:
        lines.append(
            "**Venda (informativa)**: eBay sem referência neste scan "
            + ("(rode `build_ebay_reference.py` — menor anúncio ativo = fallback p/ SKU sem venda)"
               if sold_is_ref else
               "(rode `build_ebay_reference.py` — opcional; nada muda na classificação)")
        )
    fx = _to_float(meta.get("fx"))
    if fx:
        fx_src = str(meta.get("fx_source") or "")
        lines.append(f"**Câmbio**: US$ 1 = {fmt_brl(fx)}")
        if "fallback" in fx_src:
            lines.append(
                "⚠️ **A cotação do dia não abriu**: o câmbio acima é o valor fixo do config, que "
                "pode estar velho. Confira o dólar antes de confiar nas margens.")
    gaps = coverage_gaps(meta)
    if gaps:
        lines.append("⚠️ **Coleta incompleta** (pode faltar oferta): " + " · ".join(gaps))
    lines.extend(new_set_notes(meta))
    lines.append("")
    lines.append(
        f"**Produtos**: 🟢 GREEN = {g_green} · 🔴 RED = {g_red} · **Total produtos** = {len(groups)} "
        f"_(consolidados de {n_counted} anúncios: {n_green} GREEN / {n_red} RED)_ · "
        f"🟡 A conferir: {n_yellow} anúncio(s), fora do cálculo"
    )
    discarded = count_discarded(scan_dir_used) if scan_dir_used else {}
    if discarded:
        lines.append("")
        lines.append(
            f"_Fora da tabela, {sum(discarded.values())} anúncio(s) sem produto reconhecido: "
            + " · ".join(f"{DISCARD_LABELS.get(k, k)} {v}"
                         for k, v in sorted(discarded.items(), key=lambda kv: -kv[1])) + "._")
    lines.append("")

    # ── Entrega AGRUPADA POR PRODUTO: GREEN + YELLOW (acionáveis) ──
    actionable = [g for g in groups if g["bucket"] == "real_opportunities"]
    lines.append("## 🟢 Produtos acionáveis (GREEN)")
    lines.append("")
    if not actionable:
        lines.append("> Nenhum produto GREEN neste scan.")
    else:
        if sold_is_ref:
            lines.append(
                "| # | Status | Produto (EN) | Tipo | Ref. Nacional (R$) | Venda eBay (R$) | Nº vendas | "
                "Margem venda % | ROI aquisição % | Ref. TCG (R$) | Margem vs TCG % | Δ R$/unid | Qtd total | Ofertas | ⚠️ | Links |"
            )
            lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        elif ebay_is_ref:
            lines.append(
                "| # | Status | Produto (EN) | Tipo | Ref. Nacional (R$) | Ref. eBay (R$) | "
                "Margem venda % | ROI aquisição % | Δ R$/unid | Qtd total | Ofertas | ⚠️ | Links |"
            )
            lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|")
        else:
            lines.append(
                "| # | Status | Produto (EN) | Tipo | Ref. Nacional (R$) | Ref. TCG (R$) | "
                "Ref. eBay (R$) | Margem venda % | ROI aquisição % | Margem vs eBay % | Δ R$/unid | "
                "Qtd total | Ofertas | ⚠️ | Links |"
            )
            lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
        for i, g in enumerate(actionable, start=1):
            flag = "⚠️" if g["suspect"] else ""
            if sold_is_ref:
                lines.append(
                    f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | {g['tipo']} | "
                    f"{fmt_brl(g['br_ref'])} | {sold_price_cell(g)} | {sold_n_cell(g)} | "
                    f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | {tcg_info_cell(g)} | {fmt_pct(g['tcg_info_margem'])} | "
                    f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                    f"{g['n_ofertas']} | {flag} | {group_links_cell(g)} |"
                )
            elif ebay_is_ref:
                lines.append(
                    f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | {g['tipo']} | "
                    f"{fmt_brl(g['br_ref'])} | {reference_price(fmt_brl(g['tcg_brl']), ebay_link(g['ref']) if ebay_is_ref else tcg_link(g['ref']))} | "
                    f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | "
                    f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                    f"{g['n_ofertas']} | {flag} | {group_links_cell(g)} |"
                )
            else:
                lines.append(
                    f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | {g['tipo']} | "
                    f"{fmt_brl(g['br_ref'])} | {reference_price(fmt_brl(g['tcg_brl']), ebay_link(g['ref']) if ebay_is_ref else tcg_link(g['ref']))} | {reference_price(fmt_brl(g['ebay_brl']), ebay_link(g['ref']))} | "
                    f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | {fmt_pct(g['ebay_margem'])} | "
                    f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                    f"{g['n_ofertas']} | {flag} | {group_links_cell(g)} |"
                )

        # ── Detalhamento: quantidades e preços disponíveis de CADA unidade ──
        lines.append("")
        lines.append("### Quantidades e preços disponíveis por unidade")
        lines.append("")
        lines.append(
            "Cada produto acionável e a escada de ofertas (cada anúncio = uma unidade "
            "disponível, com vendedor, estoque e preço BR). Importamos em LOTE."
        )
        lines.append("")
        for i, g in enumerate(actionable, start=1):
            ref_tcg = reference_price(fmt_brl(g["tcg_brl"]), ebay_link(g["ref"]) if ebay_is_ref else tcg_link(g["ref"]))
            if sold_is_ref:
                ref_tcg = (f"{sold_price_cell(g)} (n={g['sold_n'] or '-'}) · Ref. TCG "
                           f"{tcg_info_cell(g)}")
            med = fmt_brl(g["br_median"])
            lines.append(
                f"**#{i} — {g['produto']}** · {g['tipo']} · Coleção: {g['colecao']} · "
                f"Ref. {ref_name} {ref_tcg} · Ref. Nacional (menor) {fmt_brl(g['br_ref'])} · "
                f"mediana BR {med} · {g['n_ofertas']} oferta(s) · Qtd total "
                f"{fmt_qtd_total(g)}"
            )
            lines.append("")
            if sold_is_ref:
                # contrato duro: toda linha com [oferta] E link de referência
                lines.append("| Status | Vendedor | Fonte | Qtd disp. | Preço BR (R$) | Margem venda % | ROI aquisição % | Links |")
                lines.append("|---|---|---|---:|---:|---:|---:|---|")
            else:
                lines.append("| Status | Vendedor | Fonte | Qtd disp. | Preço BR (R$) | Margem venda % | ROI aquisição % | Oferta |")
                lines.append("|---|---|---|---:|---:|---:|---:|---|")
            for x in g["ladder"]:
                vendedor = _cell(x.get("Vendedor") or "") or "—"
                oferta_url = (x.get("URL") or "").strip()
                oferta = md_link("oferta", oferta_url) if oferta_url else "—"
                if sold_is_ref:
                    oferta = links_cell(x, sold_mode=True)
                lines.append(
                    f"| {' · '.join(filter(None, (_bucket_label(x['_bucket'], x.get('_total')), aviso(x))))} | {vendedor} | {src(x)} | {fmt_qty(x.get('Qtd disponível'))} | "
                    f"{fmt_brl(x.get('Preço BR (R$)'))} | {fmt_pct(x.get('_total'))} | {fmt_pct(roi_aquisicao(_to_float(x.get('Preço BR (R$)')), _to_float(x.get('Preço US (R$)'))))} | {oferta} |"
                )
            lines.append("")

        # Notas de suspeita por produto (motivo da flag ⚠️).
        suspects = [(i, g) for i, g in enumerate(actionable, start=1) if g["suspect"]]
        if suspects:
            lines.append("**⚠️ Conferir manualmente antes de comprar:**")
            lines.append("")
            for i, g in suspects:
                lines.append(f"- **#{i}** {_cell(g['produto'])}: {_cell(group_risco(g))}")
            lines.append("")

    lines.extend(notice_lines(rows, sold_is_ref))
    lines.extend(doubt_lines(rows, sold_is_ref))

    # ── Ranking completo por produto (todos, incl. RED) — referência ──
    lines.append("## Ranking completo por produto (do mais vantajoso pro menos; RED fica sem posição)")
    lines.append("")
    if sold_is_ref:
        lines.append(
            "| # | Status | Produto (EN) | Ref. Nacional (R$) | Venda eBay (R$) | Nº vendas | "
            "Margem venda % | ROI aquisição % | Ref. TCG (R$) | Margem vs TCG % | Δ R$/unid | Qtd total | Ofertas | Links |"
        )
        lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    elif ebay_is_ref:
        lines.append(
            "| # | Status | Produto (EN) | Ref. Nacional (R$) | Ref. eBay (R$) | "
            "Margem venda % | ROI aquisição % | Δ R$/unid | Qtd total | Ofertas | Links |"
        )
        lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
    else:
        lines.append(
            "| # | Status | Produto (EN) | Ref. Nacional (R$) | Ref. TCG (R$) | "
            "Ref. eBay (R$) | Margem venda % | ROI aquisição % | Δ R$/unid | Qtd total | Ofertas | Links |"
        )
        lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for i, g in enumerate(groups, start=1):
        if g["bucket"] != "real_opportunities":
            i = "—"
        if sold_is_ref:
            lines.append(
                f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | "
                f"{fmt_brl(g['br_ref'])} | {sold_price_cell(g)} | {sold_n_cell(g)} | "
                f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | {tcg_info_cell(g)} | {fmt_pct(g['tcg_info_margem'])} | "
                f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                f"{g['n_ofertas']} | {group_links_cell(g)} |"
            )
        elif ebay_is_ref:
            lines.append(
                f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | "
                f"{fmt_brl(g['br_ref'])} | {reference_price(fmt_brl(g['tcg_brl']), ebay_link(g['ref']) if ebay_is_ref else tcg_link(g['ref']))} | "
                f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | "
                f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                f"{g['n_ofertas']} | {group_links_cell(g)} |"
            )
        else:
            lines.append(
                f"| {i} | {group_status_label(g)} | {_cell(g['produto'])[:60]} | "
                f"{fmt_brl(g['br_ref'])} | {reference_price(fmt_brl(g['tcg_brl']), ebay_link(g['ref']) if ebay_is_ref else tcg_link(g['ref']))} | {reference_price(fmt_brl(g['ebay_brl']), ebay_link(g['ref']))} | "
                f"{fmt_pct(g['margem'])} | {fmt_pct(g['roi'])} | "
                f"{fmt_brl(g['delta'])} | {fmt_qtd_total(g)} | "
                f"{g['n_ofertas']} | {group_links_cell(g)} |"
            )

    lines.append("")
    # ── 3ª tabela (ADITIVA): decisão de venda, quando a análise do MESMO scan
    # existir (analyze_sealed.py). Sem artefato → nada muda na entrega.
    analysis = analysis_for_scan(results_root, scan_dir_used)
    if analysis is not None:
        lines.extend(analysis_section_lines(analysis))
    lines.append("## Notas")
    lines.append("")
    lines.append("- A entrega é **agrupada por produto** (SKU canônico): cada linha consolida todas as ofertas BR do mesmo produto. O nº entre parênteses no topo mostra quantos anúncios brutos viraram quantos produtos.")
    lines.append(f"- **Ref. Nacional (R$)** = preço da oferta de REFERÊNCIA = a unidade mais barata que tem referência {ref_name} (a mesma oferta que dá a margem e o link da linha — nunca cruzamos preço de um anúncio com referência de outro). A `mediana BR` no detalhamento dá o contexto de mercado nacional; a escada mostra unidades ainda mais baratas que eventualmente estejam sem referência.")
    if sold_is_ref:
        lines.append("- **Venda eBay (R$)** = MEDIANA das vendas REALIZADAS do produto em inglês no eBay US nos últimos 90 dias (só vendas nos EUA, lote normalizado por unidade, sem frete), em R$ ao câmbio do scan — a **referência única de classificação** deste perfil (operador 2026-11-16: \"preço no TCGplayer não é referência de venda, eBay vende muito barato\"). O valor é linkado à venda mais recente.")
        lines.append(f"- **Nº vendas** = quantas vendas entraram na mediana. Menos de {min_n} vendas avulsas (lote não conta) = amostra fina, nunca GREEN (com 1 ou 2 vendas sai sem referência, na lista a conferir; de 3 para cima é régua, com a margem à vista). `0 · pedida` = SEM venda no período: a referência é o menor anúncio ATIVO (pedida, não venda) — marcado, nunca GREEN. SKU sem venda e sem anúncio fica RED sem referência.")
        lines.append("- **Ref. TCG (R$)** e **Margem vs TCG %** = TCGplayer Market (US$→R$), coluna INFORMATIVA para validar o preço: nunca classifica.")
    elif ebay_is_ref:
        lines.append("- **Ref. eBay (R$)** = menor anúncio ATIVO no eBay US (Buy It Now, item nos EUA; PEDIDA, não venda realizada; sem frete), convertido pra R$ pelo câmbio do scan — a **referência única de classificação** deste perfil (operador 2026-08-15). SKU sem anúncio plausível fica sem referência → RED.")
    else:
        lines.append("- **Ref. TCG (R$)** = TCGPlayer Market price (US$) convertido pra R$ pelo câmbio do scan — a referência internacional de revenda.")
    lines.append("- **Qtd total** = soma do estoque de TODAS as ofertas do produto (importamos em LOTE). **Ofertas** = nº de anúncios. `N+?` quando algum anúncio não teve estoque parseado (a soma é um piso); `?` quando nenhum teve.")
    lines.append("- O bloco **Quantidades e preços disponíveis por unidade** lista, por produto, CADA anúncio (vendedor, fonte, qtd e preço BR) — a escada de unidades disponíveis, da mais barata pra mais cara.")
    if sold_is_ref:
        lines.append("- **Links** = `[oferta](anúncio BR mais barato) · [eBay vendido](venda mais recente — a referência; `[eBay ativo]` quando não há venda e a referência é o anúncio ativo) · [TCG](página TCGplayer)` em TODA linha (modelo MYP). As demais ofertas estão no detalhamento, também com os links.")
    elif ebay_is_ref:
        lines.append("- **Links** = `[oferta](anúncio BR mais barato) · [TCG](página TCGplayer, validação secundária) · [eBay](menor anúncio ativo US — a referência)` numa coluna só (modelo MYP). A oferta linkada é a unidade de menor preço; as demais estão no detalhamento.")
    else:
        lines.append("- **Links** = `[oferta](anúncio BR mais barato) · [TCG](página TCGplayer) · [eBay](menor anúncio ativo US)` numa coluna só (modelo MYP). A oferta linkada é a unidade de menor preço; as demais estão no detalhamento. O `[eBay]` só aparece quando a referência de venda cobriu o SKU.")
    lines.append(f"- **Margem venda %** = (Ref. {ref_name} − Ref. Nacional) / Ref. {ref_name} × 100: quanto do preço de venda sobra. É ela que decide o corte de 30%. **ROI aquisição %** = o mesmo lucro sobre o preço de COMPRA, só informativo. As duas são brutas, SEM taxas/frete (o operador calcula por fora). Relatórios até 22/12/2026 usavam a base compra e não são comparáveis.")
    if not ebay_is_ref and not sold_is_ref:
        lines.append("- **Ref. eBay (R$)** e **Margem vs eBay %** = lado de VENDA (eBay US, onde se vende via Probstein): menor anúncio ATIVO — é PEDIDA, não venda realizada, e NÃO inclui frete. Colunas INFORMATIVAS: nunca mudam a classificação GREEN/YELLOW/RED, que segue 100% a Ref. TCG.")
        lines.append("- Referência eBay vem de `build_ebay_reference.py` (opcional). Sem ela, as colunas eBay ficam `-` e nada mais muda.")
    lines.append(f"- **Δ R$/unid** = Ref. {ref_name} R$ − Ref. Nacional R$, em reais por unidade do produto.")
    lines.append("- **🟡 A conferir** = anúncio em dúvida (match ambíguo, título ou idioma duvidoso, quantidade, menos de 3 vendas (sem referência), referência velha/ativa/divergente, margem anômala, preço ilegível): fica sem margem e fora de aprovados, posições e totais. **Régua não é dúvida**: abaixo de 30% sai RED, com a margem, sem posição.")
    if sold_is_ref:
        lines.append(f"- **GREEN** = margem venda ≥ 30% vs a VENDA realizada (pelo menos {min_n} vendas avulsas, referência do dia) · **YELLOW** = a conferir, fora do cálculo · **RED** = < 30%, sem match ou sem referência. (Selado NÃO tem piso de preço.)")
    else:
        lines.append("- **GREEN** = margem venda ≥ 30% · **YELLOW** = a conferir, fora do cálculo · **RED** = < 30%, sem match ou sem referência US. (Selado NÃO tem piso de preço — o piso R$50 vale só para cartas avulsas.)")
    lines.append("- Sem recomendação de compra — o operador decide capital.")
    lines.append("")
    lines.append(f"Gerado em {datetime.now(timezone.utc).isoformat(timespec='seconds')} via `scripts/snapshot.py`")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Snapshot escrito em {out}")
    print(
        f"  {g_green} GREEN, {g_red} RED produtos (de {n_counted} anúncios) · "
        f"{n_yellow} anúncio(s) a conferir"
        + (" (modo legado por-bucket)" if legacy else "")
    )


if __name__ == "__main__":
    main()
