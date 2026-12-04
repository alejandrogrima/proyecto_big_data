"""Orquestación de la transformación: raw -> staging (+ quarantine) con watermark propio.

Orden: inventario (estaciones, tipos, POIs, carreteras) -> lecturas -> eventos. El inventario
va primero porque las reglas de integridad referencial lo consultan.
Cada respuesta de raw se procesa y su watermark avanza en la MISMA transacción.
"""
import logging
import time
from datetime import datetime, timezone

from .catalog import RULES, load_all_rules
from .config import load_config
from .context import make_ctx
from .diagnostics import run_diagnostics
from .events import finish_events, process_events_response
from .inventory import ORDER, SPEC, process_inventory_response, process_types_response
from .readings import flag_station_outliers, process_readings_response
from .stats import EntityStats

READINGS_ENDPOINTS = ["readings"]
EVENTS_ENDPOINTS = ["events", "event_detail"]
ALL_ENTITIES = ORDER + ["readings", "events"]


def _entity_endpoints(entity):
    return {"readings": READINGS_ENDPOINTS, "events": EVENTS_ENDPOINTS}.get(entity, [entity])


def _refresh_reference(store, ctx):
    ctx.station_ids = store.ids("staging.stg_stations", "station_id")
    ctx.road_ids = store.ids("staging.stg_roads", "road_id")
    ctx.poi_types = store.ids("staging.stg_poi_types", "value")
    ctx.road_types = store.ids("staging.stg_road_types", "value")


def run_transform(conn=None, run_id=None, mode="incremental", entities=None, cfg=None, store=None,
                  log=None, now=None, diagnose=False):
    """Transforma lo nuevo de raw y devuelve un resumen. Lo llama main.py.

    run_id: el de la ejecución del pipeline (el mismo que la extracción); si no se pasa, se crea uno.
    mode: 'incremental' (desde el watermark de staging) o 'full' (reprocesa todo raw; es idempotente).
    """
    from .store import StagingStore
    cfg = cfg or load_config()
    store = store or StagingStore(conn)
    log = log or logging.getLogger("transform")
    if run_id is None:
        from src.extract.runlog import new_run_id
        run_id = new_run_id()
    now = now or datetime.now(timezone.utc)
    entities = entities or ALL_ENTITIES
    t0 = time.time()

    load_all_rules()
    store.start_run(run_id, mode, {"entities": entities, "diagnose": diagnose})
    store.sync_catalog(RULES.values())
    if mode == "full":
        store.reset_watermarks(entities)
        log.info("Modo full: watermarks de staging reiniciados para %s (se reprocesa todo raw)", entities)

    ctx = make_ctx(cfg, run_id, now)
    summary = {"run_id": run_id, "mode": mode, "entities": {}, "status": "success"}
    try:
        for entity in [e for e in ALL_ENTITIES if e in entities]:
            _refresh_reference(store, ctx)
            st = EntityStats()
            summary["entities"][entity] = st
            if entity == "readings" and not ctx.station_ids:
                st.status, st.error = "skipped", "stg_stations está vacío: carga primero el inventario"
                log.error("readings omitido: %s", st.error)
                summary["status"] = "partial"
                store.save_entity_stats(run_id, entity, st)
                continue
            _run_entity(store, ctx, entity, st, log)
            store.save_entity_stats(run_id, entity, st)
            if st.status == "failed":
                summary["status"] = "partial"
        if "readings" in entities:
            flag_station_outliers(store, ctx, log)
            store.commit()
        if "events" in entities:
            finish_events(store, ctx, log)
            store.commit()
        if diagnose:
            summary["diagnostics"] = run_diagnostics(store, cfg, run_id, log)
        store.save_rule_results(run_id, ctx.hits, RULES)
        bad = [e for e, s in summary["entities"].items() if s.status not in ("ok", "skipped") or not s.reconciles()]
        if bad:
            log.warning("Entidades con error o que no cuadran: %s", bad)
            if summary["status"] == "success":
                summary["status"] = "partial"
        store.finish_run(run_id, summary["status"], None)
    except Exception as exc:
        store.rollback()
        log.exception("Transformación fallida: %s", exc)
        store.finish_run(run_id, "failed", str(exc)[:2000])
        summary["status"] = "failed"
        summary["error"] = str(exc)
    summary["rule_hits"] = dict(ctx.hits)
    summary["seconds"] = round(time.time() - t0, 1)
    return summary


def _run_entity(store, ctx, entity, st, log):
    endpoints = _entity_endpoints(entity)
    after = store.get_watermark(entity)
    batch = ctx.cfg["batch"]["responses_per_fetch"]
    st.status = "ok"
    try:
        for resp in store.iter_responses(endpoints, after, batch):
            if entity in SPEC:
                process_inventory_response(store, ctx, resp, entity, st)
            elif entity in ("poi_types", "road_types"):
                process_types_response(store, ctx, resp, entity, st)
            elif entity == "readings":
                process_readings_response(store, ctx, resp, st, log)
            else:
                process_events_response(store, ctx, resp, st, log)
            st.responses += 1
            store.set_watermark(entity, resp["response_id"], ctx.run_id)
            store.commit()
            if st.responses % 200 == 0:
                log.info("%s: %d respuestas procesadas (%d registros)", entity, st.responses, st.records_in)
        log.info("%s: %d respuestas · %d registros · %d staging · %d ya estaban · %d a cuarentena",
                 entity, st.responses, st.records_in, st.staged, st.skipped_existing, st.quarantined)
    except Exception as exc:       # esta entidad se detiene; el resto continúa; la siguiente ejecución sigue desde el watermark
        store.rollback()
        st.status, st.error = "failed", str(exc)[:1000]
        log.exception("%s falló: %s (el watermark se queda en la última respuesta guardada)", entity, exc)
