"""Alarme de lançamento novo: coleção com produto lacrado no TCGplayer e sem SKU no registry.

O registry é mantido à mão. Coleção que falta nele não vira oferta nem erro: some da entrega
em silêncio. `build_us_reference.py` (que já consulta o tcgcsv, gratuito, antes de todo scan)
chama `refresh()`; `run_all_sources.py` leva o resultado para o `run_meta.json`; as duas
entregas mostram no topo. Só avisa: não cadastra SKU, não muda match nem classificação.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

LOOKBACK_DAYS = 365      # coleção mais velha que isso e fora do registry é ausência deliberada
MAX_CHECK_AGE_DAYS = 7   # conferência mais velha que isso é avisada como velha

_SEALED_NAME_RE = re.compile(
    r"\b(booster|elite trainer|bundle|blister|collection|tin|box|deck|display|pack)\b", re.I)
_NOT_SEALED_RE = re.compile(r"\bcode card\b|\benergy\b", re.I)


def _is_sealed(product: dict, excluded_types: list[str]) -> bool:
    """Produto lacrado = nome de lacrado e sem número de carta. Tipo fora do escopo não conta."""
    name = str(product.get("name") or "")
    if any(str(d.get("name") or "").lower() == "number" for d in product.get("extendedData") or []):
        return False
    if not _SEALED_NAME_RE.search(name) or _NOT_SEALED_RE.search(name):
        return False
    return not any(re.search(rf"\b{re.escape(t)}\b", name, re.I) for t in excluded_types)


def find_new_sets(groups: list[dict], known: set[str], sealed_count, now: datetime,
                  ignored: set[str] = frozenset()) -> list[dict]:
    """Grupos recentes (ou ainda por sair) sem SKU no registry e com produto lacrado.

    `sealed_count(gid)` devolve o nº de lacrados, ou None se a consulta falhou: na dúvida avisa."""
    cutoff = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    out = []
    for g in groups:
        gid, published = str(g.get("groupId") or ""), str(g.get("publishedOn") or "")[:10]
        if not gid or gid in known or gid in ignored or published < cutoff:
            continue
        n = sealed_count(gid)
        if n == 0:
            continue
        out.append({"group_id": gid, "name": str(g.get("name") or gid),
                    "published_on": published, "n_sealed": n})
    return sorted(out, key=lambda s: s["published_on"], reverse=True)


def output_path(data_dir: Path, game: str) -> Path:
    return Path(data_dir) / f"new_sets_{game}.json"


def refresh(game: str, category_id: int, registry_skus: list[dict], config: dict,
            data_dir: Path, fetch_json) -> list[dict] | None:
    """Consulta o tcgcsv e grava `data/new_sets_<jogo>.json`. Nunca levanta: falha = None e o
    arquivo anterior fica, com a data da última conferência que deu certo."""
    base = f"https://tcgcsv.com/tcgplayer/{category_id}"
    try:
        known = {str(s["tcgplayer_group_id"]) for s in registry_skus if s.get("tcgplayer_group_id")}
        excluded = [str(t) for t in (config.get("scope") or {}).get("exclude") or []]
        ignored = {str(g) for g in (config.get("references") or {}).get("ignored_new_sets") or []}
        groups = [g for g in fetch_json(f"{base}/groups").get("results") or [] if g.get("groupId")]
        if not groups:
            print("  [aviso] lista de coleções do tcgcsv veio vazia: lançamento novo não conferido.")
            return None

        def sealed_count(gid: str) -> int | None:
            try:
                products = fetch_json(f"{base}/{gid}/products").get("results")
            except Exception:
                return None
            return None if products is None else sum(_is_sealed(p, excluded) for p in products)

        now = datetime.now(timezone.utc)
        found = find_new_sets(groups, known, sealed_count, now, ignored)
        path = output_path(data_dir, game)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "sets": found},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"  [aviso] lançamento novo não conferido ({type(exc).__name__}: {exc}).")
        return None
    for s in found:
        print(f"  [LANÇAMENTO NOVO fora da lista] {describe(s)} (grupo {s['group_id']})")
    return found


def load(data_dir: Path, game: str) -> dict:
    """Resultado gravado; {} quando nunca foi conferido ou o arquivo está ilegível."""
    try:
        data = json.loads(output_path(data_dir, game).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def describe(s: dict) -> str:
    y, m, d = (str(s.get("published_on") or "") + "--").split("-")[:3]
    verb = "sai em" if s["published_on"] > datetime.now(timezone.utc).strftime("%Y-%m-%d") else "saiu em"
    n = s.get("n_sealed")
    count = f", {n} produto(s) lacrado(s)" if n else ""
    return f"{s['name']} ({verb} {d}/{m}/{y}{count})"


def notes(meta: dict) -> list[str]:
    """Linhas para o topo da entrega, a partir do run_meta. Run antigo, sem o campo: nada."""
    if "new_sets" not in meta:
        return []
    info = meta["new_sets"] or {}
    out = []
    if sets := info.get("sets"):
        out.append("🆕 **Lançamento novo fora da lista** (o scanner ainda não procura estes "
                   "produtos; peça para cadastrar): " + " · ".join(describe(s) for s in sets))
    try:
        checked = datetime.strptime(info["checked_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - checked).days
    except (KeyError, TypeError, ValueError):
        age = None
    if age is None:
        out.append("⚠️ **Lançamentos novos não conferidos**: a lista de coleções do TCGplayer não abriu ou ainda não foi consultada.")
    elif age > MAX_CHECK_AGE_DAYS:
        out.append(f"⚠️ **Lançamentos novos conferidos há {age} dias**: pode haver coleção mais nova fora da lista.")
    return out
