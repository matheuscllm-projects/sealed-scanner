#!/usr/bin/env python3
"""snapshot_friendly.py — versão de LEITURA FÁCIL da entrega, em linguagem simples.

Usa o MESMO scan, o mesmo agrupamento e os mesmos números do snapshot.py (a entrega
oficial). Até 2026-12-22 esta versão somava os CSVs por fonte de TODOS os scans antigos
e nunca lia o unified_deals.csv: misturava preço velho com novo.

Não recomenda compra: mostra a margem, o que conferir e os links. Só margem bruta
(taxa, frete e lote ficam fora do scanner).

Uso:
    python scripts/snapshot_friendly.py [--scan-dir results/unified_...] [--game pokemon]
    # escreve snapshots/scan-[jogo-]AAAA-MM-DD-HHMM-friendly.md
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import snapshot as snap  # noqa: E402

MAX_OFERTAS = 5
MAX_REPROVADOS = 20


def product_block(g: dict, rank: int) -> list[str]:
    """Um produto: referência de venda e até 5 ofertas, da mais barata pra mais cara. Só as
    ofertas com o MESMO status do produto: a barata reprovada (preço zero, variante trocada)
    apareceria em 1º lugar debaixo de "Passaram no corte"."""
    ofertas = [r for r in g["ladder"] if r["_bucket"] == g["bucket"]]
    if g["sold_mode"] and g["ref_kind"] == "bin_ativo_fallback":
        venda = "Preço pedido nos EUA (anúncio ativo, ninguém pagou ainda)"
    elif g["sold_mode"]:
        venda = f"Preço de venda nos EUA (mediana de {g['sold_n'] or '?'} venda(s) em 90 dias)"
    else:
        venda = "Referência nos EUA"
    out = [f"### {rank}. {snap._cell(g['produto'])}", "",
           f"- **{venda}**: {snap.fmt_brl(g['tcg_brl'])}",
           f"- **Ofertas**: {g['n_ofertas']} · **Unidades**: {snap.fmt_qtd_total(g)}", "",
           "| Onde | Preço no Brasil | Diferença por unidade | Margem venda % | ROI aquisição % | Links |",
           "|---|---:|---:|---:|---:|---|"]
    for r in ofertas[:MAX_OFERTAS]:
        br, us = snap._to_float(r.get("Preço BR (R$)")), snap._to_float(r.get("Preço US (R$)"))
        dif = us - br if br is not None and us is not None else None
        onde = f"{snap.src(r)} ({snap._cell(r.get('Vendedor') or '') or 'sem nome'})"
        if r["_bucket"] == "real_opportunities" and snap.aviso(r):
            onde += f" · {snap._cell(snap.aviso(r))}"
        out.append(
            f"| {onde} | {snap.fmt_brl(br)} | {snap.fmt_brl(dif)} | {snap.fmt_pct(r.get('_total'))} | "
            f"{snap.fmt_pct(snap.roi_aquisicao(br, us))} | {snap.links_cell(r, sold_mode=g['sold_mode'])} |")
    if resto := len(g["ladder"]) - len(ofertas[:MAX_OFERTAS]):
        out += ["", f"_Mais {resto} oferta(s) na entrega completa (mais caras ou com outro status)._"]
    if g["suspect"]:
        out += ["", f"> Conferir antes: {snap._cell(snap.group_risco(g))}"]
    return out + [""]


def render(groups: list[dict], meta: dict, scan_name: str, stamp: str, rows: list[dict] | None = None) -> str:
    by = {b: [g for g in groups if g["bucket"] == b]
          for b in ("real_opportunities", "rejected")}
    greens, reds = by.values()
    conferir = [r for r in rows or [] if r["_bucket"] == "review_required"]
    out = [f"# Scan de selados em linguagem simples ({stamp})", "", f"Scan lido: `{scan_name}`", ""]
    gaps = snap.coverage_gaps(meta)
    if gaps:
        out += ["⚠️ **Coleta incompleta** (pode faltar oferta): " + " · ".join(gaps), ""]
    for note in snap.new_set_notes(meta):
        out += [note, ""]
    if "fallback" in str(meta.get("fx_source") or ""):
        out += ["⚠️ **A cotação do dia não abriu**: foi usado o dólar fixo do config. "
                "Confira o câmbio antes de confiar nas margens.", ""]
    out += [f"- 🟢 **{len(greens)}** produto(s) passaram no corte de 30%",
            f"- 🟡 **{len(conferir)}** anúncio(s) a conferir, fora do cálculo",
            f"- 🔴 **{len(reds)}** produto(s) reprovados", "",
            "O scanner só mostra números e links. A decisão de comprar é sua.", ""]
    out += ["## 🟢 Passaram no corte", ""]
    if not greens:
        out += ["_Nenhum produto passou no corte neste scan._", ""]
    for i, g in enumerate(greens, start=1):
        out += product_block(g, i)
    sold = (meta.get("classification_reference") or "").strip().lower() == "ebay_sold"
    out += snap.notice_lines(rows or [], sold) + snap.doubt_lines(rows or [], sold)
    out += ["## 🔴 Reprovados", ""]
    if reds:
        out += ["| Produto | Ofertas | Menor preço | Margem venda % |", "|---|---:|---:|---:|"]
        out += [f"| {snap._cell(g['produto'])} | {g['n_ofertas']} | {snap.fmt_brl(g['br_ref'])} | "
                f"{snap.fmt_pct(g['margem'])} |" for g in reds[:MAX_REPROVADOS]]
        if len(reds) > MAX_REPROVADOS:
            out.append(f"| _mais {len(reds) - MAX_REPROVADOS} produto(s) na entrega completa_ | | | |")
    else:
        out.append("_Nenhum._")
    out += ["", "## Como ler", "",
            "- **Margem venda %**: quanto do preço de venda sobra. Compra 70, venda 100: margem 30%. "
            "É ela que decide o corte.",
            "- **ROI aquisição %**: o mesmo lucro dividido pelo que você pagou. Compra 70, venda 100: "
            "ROI 42,9%. Só informativo.",
            "- As duas são brutas: sem frete, taxa, IOF nem lote.",
            "- **🟡 A conferir**: há dúvida (produto, versão, idioma, quantidade ou um dos preços). Sem margem e fora "
            "da conta até você conferir.", ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Entrega em linguagem simples do último scan.")
    ap.add_argument("--scan-dir")
    ap.add_argument("--game", default="pokemon", choices=sorted(snap.GAME_PROFILES))
    args = ap.parse_args()
    profile = snap.GAME_PROFILES[args.game]
    if args.game != "pokemon":
        snap.TCG_PRODUCT_IDS = snap.load_tcg_product_ids(snap.ROOT / profile["registry"])
    scan_dir = (Path(args.scan_dir) if args.scan_dir
                else snap.latest_unified_dir(snap.results_root_for(args.game)))
    rows = snap.collect_rows_unified(scan_dir, include_unpriced=True) if scan_dir else []
    if not rows:
        print("Nenhum scan com linhas válidas em results/. Rode um scan primeiro.")
        return
    meta = snap.load_run_meta(scan_dir)
    sold = (meta.get("classification_reference") or "").strip().lower() == "ebay_sold"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    snap.OUT_DIR.mkdir(exist_ok=True)
    out = snap.OUT_DIR / f"scan-{profile['file_infix']}{stamp}-friendly.md"
    out.write_text(render(snap.group_products(rows, sold_mode=sold), meta, scan_dir.name, stamp, rows),
                   encoding="utf-8")
    print(f"Snapshot de leitura fácil escrito em {out}")


if __name__ == "__main__":
    main()
