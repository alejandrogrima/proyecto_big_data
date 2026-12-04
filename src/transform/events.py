"""Eventos: raw (/events y /events/{id}) -> staging.stg_events + stg_event_history (+ quarantine.events)."""
from collections import defaultdict

from .catalog import QUARANTINE, document_rule, rule
from .lifecycle import close_elapsed, record_versions
from .rules import EVENT_COLS, EVENT_RULES, Reject, run_rules
from .stats import quarantine_from_row, quarantine_record

document_rule(
    "R-EVT-13", "events", "El radio (radius_m) no coincide con el área de la descripción",
    "radius_m no coincide con el área que indica la descripción del evento (Fase 1, sección 4 y pregunta abierta al cliente)",
    "config/transform.json (se conserva radius_m tal cual; pendiente del cliente)")


@rule("R-EVT-12", "events", QUARANTINE, "Eventos duplicados con distinto id",
      "El 31/10/2026 hay 67 eventos, más del doble de lo normal (Fase 1, 2.7 y Duplicados)")
def drop_content_duplicates(rows, quarantined, resp, stats, ctx):
    """Dos eventos con el mismo contenido (tipo, inicio, posición, título) pero distinta id son el
    mismo evento duplicado: se conserva la id menor y el otro va a cuarentena.
    Solo compara dentro de la misma respuesta (las dos copias caen en la misma ventana)."""
    if not ctx.cfg["events"].get("content_duplicates", True):
        return rows
    groups = defaultdict(list)
    for r in rows:
        groups[(r["type"], r["started_at_utc"], r["latitude"], r["longitude"], r["title"])].append(r)
    kept = []
    for grp in groups.values():
        grp.sort(key=lambda r: r["event_id"])
        kept.append(grp[0])
        for dup in grp[1:]:
            ctx.hit("R-EVT-12")
            stats.quarantined += 1
            quarantined.append(quarantine_from_row(
                {k: dup.get(k) for k in EVENT_COLS}, "R-EVT-12",
                f"Mismo contenido que el evento {grp[0]['event_id']} con distinta id", dup["event_id"],
                resp["response_id"], ctx.run_id))
    return kept


def process_events_response(store, ctx, resp, stats, log):
    payload = resp["payload"]
    records = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
    ctx.source_response_id = resp["response_id"]
    ctx.observed_at = resp["extracted_at"]
    rows, quarantined = [], []
    for i, raw in enumerate(records):
        stats.records_in += 1
        try:
            row = run_rules(EVENT_RULES, raw, ctx)
        except Reject as rej:
            ctx.hit(rej.rule_id)
            stats.quarantined += 1
            quarantined.append(quarantine_record(raw, rej, resp, i, ctx.run_id))
            continue
        row.update(version_no=None, run_id=ctx.run_id, source_response_id=resp["response_id"])
        rows.append(row)

    # misma id dos veces en la respuesta: gana la última
    unique = {}
    for r in rows:
        if r["event_id"] in unique:
            stats.skipped_existing += 1
        unique[r["event_id"]] = r
    rows = drop_content_duplicates(list(unique.values()), quarantined, resp, stats, ctx)

    keep = record_versions(store, ctx, rows, stats)
    stats.staged += store.upsert("staging.stg_events", keep, "event_id", cols=EVENT_COLS)
    if quarantined:
        store.quarantine("events", quarantined)
    ctx.observed_at = None


def finish_events(store, ctx, log):
    """Cierra los eventos activos cuyo fin previsto ya pasó (nueva versión activo -> resuelto)."""
    n = close_elapsed(store, ctx)
    if n:
        log.info("events: %d eventos activos pasan a resueltos (fin previsto ya pasado)", n)
    return n
