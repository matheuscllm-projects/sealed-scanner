#!/usr/bin/env python3
"""build_delivery_xlsx.py — XLSX condensado p/ entrega (Drive via MCP).

Lê o unified_deals.csv de um scan e gera um XLSX pequeno só com os deals
ACIONÁVEIS (GREEN + YELLOW) + aba Resumo. O arquivo cheio (~800 linhas, a
maioria RED) é grande demais pra upload inline do MCP; este condensado cabe.

Uso: python scripts/build_delivery_xlsx.py [<dir do scan>] [<saida.xlsx>]
     (sem args: usa o results/unified_* mais recente; saida em TEMP)
"""
from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from snapshot import (NO_SALES, _apply_doubt, _bucket_from_confidence, _row_margin, _to_float, aviso,  # noqa: E402
                      roi_aquisicao, sold_link, tcg_link)

COLS = [
    ("Confiança do deal", "Tier"),
    ("Fonte", "Fonte"),
    ("Produto (canônico)", "Produto"),
    ("Tipo", "Tipo"),
    ("Preço BR (R$)", "BR R$"),
    ("Qtd disponível", "Qtd"),     # estoque do vendedor — importamos em LOTE, nunca 1 unid
    ("Preço US (R$)", "US R$"),
    ("Margem venda %", "Margem venda %"),   # sobre a venda: decide o corte
    ("ROI aquisição %", "ROI %"),           # sobre a compra: informativo
    # Margem líquida REMOVIDA (operador 2026-06-02): sem saber frete real +
    # tamanho do lote por remessa, o líquido é um número fabricado. Não exibir.
    ("Confiança do match", "Match"),
    ("Risco principal", "Risco"),           # por que conferir: item sem preço depende deste texto
    ("URL", "URL"),
    ("Link da referência", "Link da referência"),
    ("Link TCG", "Link TCG"),
    ("Motivo da conferência", "Motivo da conferência"),
    ("Aviso", "Aviso"),
]
FILLS = {
    "GREEN": PatternFill("solid", fgColor="C6EFCE"),
}


def latest_scan_dir() -> Path:
    dirs = sorted((ROOT / "results").glob("unified_*"), key=lambda d: d.stat().st_mtime, reverse=True)
    if not dirs:
        sys.exit("ERRO: nenhum results/unified_* encontrado.")
    return dirs[0]


def _margin(row: dict) -> float:
    m = _row_margin(row)          # converte CSV antigo (base compra) antes de ordenar
    return m if m is not None else -999.0


def main() -> None:
    scan_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_scan_dir()
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir()) / "sealed_delivery.xlsx"
    src = scan_dir / "unified_deals.csv"
    rows = list(csv.DictReader(src.open(encoding="utf-8")))
    for r in rows:
        r["_bucket"] = _bucket_from_confidence(r.get("Confiança do deal"))
        _apply_doubt(r)
        r["Link da referência"], r["Link TCG"] = sold_link(r)[1] or tcg_link(r), tcg_link(r)
    sel = sorted((r for r in rows if r["_bucket"] == "real_opportunities"), key=lambda r: -_margin(r))
    conferir = [r for r in rows if r["_bucket"] == "review_required"]   # ordem da coleta, sem margem

    wb = Workbook()
    ws = wb.active
    ws.title = "Deals (GREEN)"
    ws.append([lbl for _, lbl in COLS])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in sel:
        if not r.get("Margem venda %") and _row_margin(r) is not None:   # CSV antigo
            roi = roi_aquisicao(_to_float(r.get("Preço BR (R$)")), _to_float(r.get("Preço US (R$)")))
            r["Margem venda %"] = f"{_row_margin(r):.2f}"
            r["ROI aquisição %"] = "" if roi is None else f"{roi:.2f}"
        ws.append([r.get(k, "") for k, _ in COLS])
        fill = FILLS.get(r["Confiança do deal"])
        if fill:
            for c in ws[ws.max_row]:
                c.fill = fill
    for i, (_, lbl) in enumerate(COLS, 1):
        ws.column_dimensions[get_column_letter(i)].width = 60 if lbl == "Risco" else max(10, min(44, len(lbl) + 4))
    ws.freeze_panes = "A2"

    wsc = wb.create_sheet("A conferir")
    wsc.append([lbl for _, lbl in COLS])
    for c in wsc[1]:
        c.font = Font(bold=True)
    for r in conferir:
        wsc.append([r.get(k, "") for k, _ in COLS])

    green, yellow = len(sel), len(conferir)
    ws2 = wb.create_sheet("Resumo")
    summary = [
        ("Scan", scan_dir.name),
        ("GREEN", green),
        ("A conferir (fora do cálculo)", yellow),
        ("Aprovadas sem checagem de vendas", sum(NO_SALES in aviso(r) for r in sel)),
        ("Aprovadas com vendas conferidas", sum(NO_SALES not in aviso(r) for r in sel)),
        ("RED (não incluídos)", len(rows) - len(sel) - len(conferir)),
        ("Total linhas scan", len(rows)),
    ]
    for k, v in summary:
        ws2.append([k, v])
    for i in range(1, len(summary) + 1):
        ws2[f"A{i}"].font = Font(bold=True)

    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print(f"OK | GREEN={green} YELLOW={yellow} | {out} | {out.stat().st_size} bytes")
    print(f"PATH={out}")


if __name__ == "__main__":
    main()
