"""Ciclo de vida de los eventos: estado actual + historial SCD2.

- staging.stg_events      = estado actual (una fila por evento).
- staging.stg_event_history = una fila por VERSIÓN. Una versión nueva aparece cuando
  cambia el fin previsto (resolved_at) o el estado (activo -> resuelto).

Limitación a documentar: la API no guarda historial de estados (Fase 1, 2.4.2). El
historial son las OBSERVACIONES de nuestra extracción: `valid_from` es el momento
en que lo vimos así (extracted_at de la respuesta de raw), no el momento real del cambio.
Con la carga --seed cada evento arranca con una sola versión; el historial se va
llenando con las relecturas semanales y el /events/{id} de los eventos activos.
"""
from .catalog import DERIVE, rule

HISTORY_COLS = ("event_id", "version_no", "valid_from", "valid_to", "is_current", "resolved_at_utc",
                "resolved_at_local", "is_active", "duration_h", "severity", "run_id", "source_response_id")


def history_row(r, version_no):
    return {"event_id": r["event_id"], "version_no": version_no, "valid_from": r["observed_at"],
            "valid_to": None, "is_current": True, "resolved_at_utc": r["resolved_at_utc"],
            "resolved_at_local": r["resolved_at_local"], "is_active": r["is_active"],
            "duration_h": r["duration_h"], "severity": r["severity"], "run_id": r["run_id"],
            "source_response_id": r["source_response_id"]}


@rule("R-EVT-11", "events", DERIVE, "Historial SCD2 de eventos (cada cambio de resolved_at o de estado)",
      "Un evento activo cambia su fin previsto y la API no guarda el historial (Fase 1, 2.4.2 y Actualidad; doc. F2: fact_event_history)")
def record_versions(store, ctx, rows, stats=None):
    """Compara cada evento con su versión vigente y escribe las versiones nuevas.

    Devuelve las filas que deben actualizar stg_events (las que NO son una observación
    más antigua que la versión vigente) con `version_no` rellenado.
    """
    tracked = ctx.cfg["events"]["tracked_fields"]
    current = store.current_versions([r["event_id"] for r in rows])
    closing, new_versions, keep = [], [], []
    for r in rows:
        cur = current.get(r["event_id"])
        if cur is None:
            version = 1
        elif r["observed_at"] < cur["valid_from"]:
            if stats:
                stats.skipped_existing += 1     # observación más antigua que la vigente: se ignora
            continue
        elif all(cur.get(f) == r.get(f) for f in tracked):
            r["version_no"] = cur["version_no"]  # sin cambios relevantes: no hay versión nueva
            keep.append(r)
            continue
        else:
            version = cur["version_no"] + 1
            closing.append((r["event_id"], cur["version_no"], r["observed_at"]))
            ctx.hit("R-EVT-11")
        if cur is None:
            ctx.hit("R-EVT-11")
        r["version_no"] = version
        new_versions.append(history_row(r, version))
        keep.append(r)
    store.write_versions(closing, new_versions)
    return keep


def close_elapsed(store, ctx):
    """Eventos que figuraban como activos y cuyo fin previsto ya pasó -> resueltos.

    Genera una versión nueva (estado activo -> resuelto) con valid_from = ahora (el
    momento en que el pipeline lo observa). Devuelve cuántos se han cerrado.
    """
    elapsed = store.elapsed_active_events(ctx.now)
    if not elapsed:
        return 0
    rows = []
    for e in elapsed:
        rows.append({**e, "is_active": False, "observed_at": ctx.now, "run_id": ctx.run_id,
                     "source_response_id": None,
                     "duration_h": (e["resolved_at_utc"] - e["started_at_utc"]).total_seconds() / 3600})
    kept = record_versions(store, ctx, rows)
    store.update_event_state(kept)
    return len(kept)
