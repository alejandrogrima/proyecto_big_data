"""Modo --seed: llena raw con los ficheros ya descargados en la Fase 1 (datos_aruba/).

Así nadie del equipo tiene que bajar siete años de la API. El resultado es
el mismo que el de una carga completa:
- Inventario: una fila por fichero, con la forma de una página de la API.
- Lecturas: readings.csv se carga con COPY y se agrupa EN SQL en ventanas de
  `window_days` por estación, alineadas con history_start (las mismas que usa
  la extracción). Se quitan las filas repetidas por id que dejó la Fase 1.
- Eventos: events.json agrupado igual por started_at.
- Watermark de cada serie = último registro + 1 s. La siguiente ejecución
  incremental pide a la API solo lo posterior.
Todas las filas llevan source = 'seed' y request_url = 'seed://...'.
"""
import csv
import json
import os
import re
from datetime import datetime, timedelta

from .runlog import RunStats
from .timeutils import UTC, iso, parse_ts
from .windows import Window

INVENTORY_FILES = {"stations": "stations.json", "pois": "pois.json", "roads": "roads.json",
                   "poi_types": "poi_types.json", "road_types": "road_types.json"}
TEXT_COLUMNS = {"id", "station_id", "timestamp"}


def _file_meta(path, records):
    mtime = datetime.fromtimestamp(os.path.getmtime(path), UTC)
    return {"url": f"seed://datos_aruba/{os.path.basename(path)}", "params": {}, "status": 200,
            "attempts": 0, "elapsed_ms": None, "extracted_at": iso(mtime)}


def seed_inventory(store, run_id, folder, stats, log):
    for endpoint, fname in INVENTORY_FILES.items():
        path = os.path.join(folder, fname)
        if not os.path.exists(path):
            log.warning("seed: no existe %s, se omite %s", fname, endpoint)
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if endpoint.endswith("_types"):
            payload, n = data, len(data)
        else:
            payload = {"items": data, "total": len(data), "limit": len(data), "offset": 0, "has_more": False}
            n = len(data)
        st = stats.get(endpoint)
        st["responses_new"] += store.save_response(
            run_id, endpoint, "*", _file_meta(path, n), json.dumps(payload, ensure_ascii=False), n,
            page=1, page_size=n, source="seed")
        st.update(status="ok", records=n, unique_ids=n)
        log.info("seed %s: %d registros", endpoint, n)


def seed_readings(store, run_id, folder, cfg, stats, log):
    path = os.path.join(folder, "readings.csv")
    if not os.path.exists(path):
        log.warning("seed: no existe readings.csv, se omiten las lecturas")
        return
    with open(path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f))
    if not TEXT_COLUMNS <= set(header) or not all(re.fullmatch(r"[a-z_]+", c) for c in header):
        raise ValueError(f"Cabecera inesperada en readings.csv: {header}")

    days = cfg["timeseries"]["readings"]["window_days"]
    origin = cfg["time"]["history_start"]
    interval = f"{days} days"
    cols_def = ", ".join(f"{c} text" for c in header)
    fields = ", ".join(f"'{c}', {c}" if c in TEXT_COLUMNS else f"'{c}', NULLIF({c}, '')::numeric"
                       for c in header)

    log.info("seed readings: COPY de %s (%.0f MB)...", path, os.path.getsize(path) / 1e6)
    store.execute(f"DROP TABLE IF EXISTS raw._seed_readings; CREATE UNLOGGED TABLE raw._seed_readings ({cols_def})")
    store.copy_csv("raw._seed_readings", header, path)
    n_csv = store.query("SELECT count(*) FROM raw._seed_readings")[0][0]
    log.info("seed readings: %d filas en el CSV; agrupando en ventanas de %d días...", n_csv, days)

    store.execute(f"""
        WITH dedup AS (SELECT DISTINCT ON (id) * FROM raw._seed_readings ORDER BY id),
        typed AS (SELECT station_id, "timestamp"::timestamptz AS ts,
                         jsonb_build_object({fields}) AS rec FROM dedup),
        lim AS (SELECT station_id, max(ts) + interval '1 second' AS wm FROM typed GROUP BY 1),
        agg AS (SELECT station_id, date_bin(%s::interval, ts, %s::timestamptz) AS wf,
                       count(*) AS n, jsonb_agg(rec ORDER BY ts DESC) AS payload
                  FROM typed GROUP BY 1, 2)
        INSERT INTO raw.api_responses
              (run_id, source, endpoint, entity, request_url, request_params, window_from, window_to,
               http_status, attempts, extracted_at, record_count, saturated, payload, payload_sha256)
        SELECT %s, 'seed', 'readings', a.station_id, 'seed://datos_aruba/readings.csv', '{{}}'::jsonb,
               a.wf, LEAST(a.wf + %s::interval, l.wm), 200, 0, now(), a.n, false, a.payload,
               encode(sha256(convert_to(a.payload::text, 'UTF8')), 'hex')
          FROM agg a JOIN lim l USING (station_id)
        ON CONFLICT DO NOTHING""", (interval, origin, run_id, interval))

    store.execute("""
        INSERT INTO meta.watermarks (endpoint, entity, last_loaded_to, run_id)
        SELECT 'readings', station_id, max("timestamp"::timestamptz) + interval '1 second', %s
          FROM raw._seed_readings GROUP BY station_id
        ON CONFLICT (endpoint, entity) DO UPDATE SET
          last_loaded_to = GREATEST(meta.watermarks.last_loaded_to, EXCLUDED.last_loaded_to),
          updated_at = now(), run_id = EXCLUDED.run_id""", (run_id,))

    for sid, n, files, wm in store.query("""
            SELECT r.entity, sum(r.record_count), count(*), w.last_loaded_to
              FROM raw.api_responses r JOIN meta.watermarks w
                ON w.endpoint = 'readings' AND w.entity = r.entity
             WHERE r.run_id = %s AND r.endpoint = 'readings' GROUP BY 1, 4""", (run_id,)):
        st = stats.get("readings", sid)
        st.update(status="ok", records=int(n), responses_new=int(files), windows_ok=int(files),
                  watermark_after=iso(parse_ts(wm)))
    n_unique = sum(s["records"] for (ep, _), s in stats.items.items() if ep == "readings")
    log.info("seed readings: %d lecturas únicas (%d repetidas por id descartadas)", n_unique, n_csv - n_unique)
    store.execute("DROP TABLE IF EXISTS raw._seed_readings")


def seed_events(store, run_id, folder, cfg, stats, log):
    path = os.path.join(folder, "events.json")
    if not os.path.exists(path):
        log.warning("seed: no existe events.json, se omiten los eventos")
        return
    with open(path, encoding="utf-8") as f:
        events = list({e["id"]: e for e in json.load(f)}.values())
    if not events:
        return
    ecfg = cfg["timeseries"]["events"]
    size = timedelta(days=ecfg["window_days"])
    origin = parse_ts(cfg["time"]["history_start"])
    last = max(parse_ts(e["started_at"]) for e in events) + timedelta(seconds=1)
    buckets = {}
    for e in events:
        ts = parse_ts(e["started_at"])
        k = int((ts - origin) / size)
        buckets.setdefault(k, []).append(e)
    st = stats.get("events")
    meta = _file_meta(path, len(events))
    for k in sorted(buckets):
        w = Window(origin + k * size, min(origin + (k + 1) * size, last))
        recs = sorted(buckets[k], key=lambda e: e["started_at"], reverse=True)
        st["responses_new"] += store.save_response(
            run_id, "events", "*", meta, json.dumps(recs, ensure_ascii=False), len(recs),
            window=w, source="seed", advance_watermark=True)
        st["windows_ok"] += 1
    st.update(status="ok", records=len(events), watermark_after=iso(last))
    log.info("seed events: %d eventos en %d ventanas · watermark %s", len(events), len(buckets), iso(last))


def run_seed(store, run_id, folder, cfg, log):
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"No existe la carpeta {folder} (descomprime datos_aruba.zip)")
    stats = RunStats()
    seed_inventory(store, run_id, folder, stats, log)
    seed_readings(store, run_id, folder, cfg, stats, log)
    seed_events(store, run_id, folder, cfg, stats, log)
    return stats
