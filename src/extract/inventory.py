"""Inventario (estaciones, POIs, carreteras y catálogos de tipos): carga completa.

La paginación de /roads repite y omite registros (ORDER BY no único en la API,
Fase 1). Solución heredada de descarga_incremental.py: si una pasada no consigue
tantos ids únicos como anuncia `total`, se repite con otros tamaños de página,
que desplazan los bordes y sacan los que faltaban. Cada página se guarda en raw.
"""
import json

from .timeutils import iso, now_utc


def _meta(resp):
    return {"url": resp.url, "params": resp.params, "status": resp.status,
            "attempts": resp.attempts, "elapsed_ms": resp.elapsed_ms, "extracted_at": iso(now_utc())}


def extract_catalog(ctx, name, path):
    """Endpoint pequeño sin paginación (p. ej. /pois/types)."""
    st = ctx.stats.get(name)
    resp = ctx.client.get(path)
    st["requests"] += 1
    payload = json.loads(resp.body)
    n = len(payload) if isinstance(payload, list) else 1
    st["responses_new"] += ctx.store.save_response(ctx.run_id, name, "*", _meta(resp), resp.text, n)
    st.update(status="ok", records=n)
    ctx.log.info("%s: %d registros", name, n)
    return payload


def extract_paginated(ctx, name, path, page_size, retry_sizes):
    """Recorre todas las páginas; repite con otros `limit` hasta tener `total` ids únicos."""
    st = ctx.stats.get(name)
    items, total = {}, None
    sizes = [page_size] + [page_size + d if d < 0 else d for d in retry_sizes]
    for size in [s for s in dict.fromkeys(sizes) if s and s > 0]:
        if total is not None and len(items) >= total:
            break
        offset, page = 0, 1
        before = len(items)
        while True:
            resp = ctx.client.get(path, {"limit": size, "offset": offset})
            st["requests"] += 1
            body = json.loads(resp.body)
            page_items = body.get("items", [])
            total = body.get("total", total)
            st["responses_new"] += ctx.store.save_response(
                ctx.run_id, name, "*", _meta(resp), resp.text, len(page_items),
                page=page, page_size=size)
            for it in page_items:
                items[it["id"]] = it
            if not body.get("has_more") or not page_items:
                break
            offset += size
            page += 1
        ctx.log.info("%s: pasada limit=%d -> %d/%s únicos (+%d)", name, size, len(items), total,
                     len(items) - before)

    st.update(status="ok", records=len(items), unique_ids=len(items), expected_total=total)
    if total is not None and len(items) < total:
        msg = f"{name}: faltan {total - len(items)} de {total} tras todas las pasadas"
        st["errors"].append(msg)
        ctx.log.warning(msg)
    return list(items.values())
