"""Inventario: estaciones, POIs, carreteras y catálogos de tipos (SCD tipo 1).

El inventario se descarga completo en cada ejecución (pocos registros), así que
staging lo trata como «última versión gana»: upsert por id. La paginación de
/roads repite registros en los bordes de página; aquí se deduplica por id.
"""
from .catalog import CORRECT, rule
from .rules import (POI_COLS, POI_RULES, ROAD_COLS, ROAD_RULES, STATION_COLS, STATION_RULES,
                    Reject, run_rules, text)
from .stats import quarantine_record

SPEC = {
    "stations": {"table": "staging.stg_stations", "key": "station_id", "rules": STATION_RULES, "cols": STATION_COLS},
    "pois": {"table": "staging.stg_pois", "key": "poi_id", "rules": POI_RULES, "cols": POI_COLS},
    "roads": {"table": "staging.stg_roads", "key": "road_id", "rules": ROAD_RULES, "cols": ROAD_COLS},
}
TYPES = {"poi_types": "staging.stg_poi_types", "road_types": "staging.stg_road_types"}
ORDER = ["stations", "poi_types", "road_types", "pois", "roads"]


@rule("R-INV-01", "inventory", CORRECT, "Deduplicar el inventario por id",
      "Paginación de /roads repite y omite tramos: 278 de 5.507 (5 %) con limit=20 (Fase 1, Duplicados)")
def dedupe_by_id(rows, key, seen, ctx):
    """Devuelve (filas únicas, nº de repetidas). `seen` acumula los ids ya vistos en la ejecución."""
    unique = {}
    repeated = 0
    for r in rows:
        k = r[key]
        if k in unique or k in seen:
            repeated += 1
        unique[k] = r          # la última versión gana
    seen.update(unique)
    if repeated:
        ctx.hit("R-INV-01", repeated)
    return list(unique.values()), repeated


def items_of(payload):
    """Las páginas de inventario son {'items': [...], ...}; los catálogos, listas."""
    if isinstance(payload, dict):
        return payload.get("items") or []
    return payload if isinstance(payload, list) else []


def process_inventory_response(store, ctx, resp, entity, stats):
    spec = SPEC[entity]
    ctx.source_response_id = resp["response_id"]
    rows, quarantined = [], []
    items = items_of(resp["payload"])
    for i, raw in enumerate(items):
        stats.records_in += 1
        try:
            row = run_rules(spec["rules"], raw, ctx)
        except Reject as rej:
            ctx.hit(rej.rule_id)
            stats.quarantined += 1
            quarantined.append(quarantine_record(raw, rej, resp, i, ctx.run_id))
            continue
        row.update(run_id=ctx.run_id, source_response_id=resp["response_id"])
        rows.append(row)
    seen = ctx.inventory_seen.setdefault(entity, set())
    unique, repeated = dedupe_by_id(rows, spec["key"], seen, ctx)
    # las repetidas dentro de la misma página no se escriben dos veces
    stats.skipped_existing += len(rows) - len(unique)
    stats.staged += store.upsert(spec["table"], unique, spec["key"], cols=spec["cols"])
    if quarantined:
        store.quarantine(entity, quarantined)


def process_types_response(store, ctx, resp, entity, stats):
    """Catálogos /pois/types ({value,label}) y /roads/types (cadenas o {value})."""
    rows = []
    for item in items_of(resp["payload"]):
        stats.records_in += 1
        value = text(item.get("value") if isinstance(item, dict) else item)
        if value is None:
            stats.skipped_existing += 1       # sin valor no hay nada que guardar
            continue
        label = text(item.get("label")) if isinstance(item, dict) else None
        rows.append({"value": value, "label": label, "run_id": ctx.run_id,
                     "source_response_id": resp["response_id"]})
    stats.staged += store.upsert(TYPES[entity], rows, "value", cols=("value", "label", "run_id", "source_response_id"))
