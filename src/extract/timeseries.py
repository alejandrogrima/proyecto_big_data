"""Endpoints time-gated: lecturas por estación y eventos.

1. Inicio = watermark (o history_start la primera vez, o en modo full).
   En eventos, el inicio se adelanta `reread_days` (7): un evento activo puede
   cambiar su fin previsto. No es un solape de ventanas sino una relectura; la
   fila nueva solo entra en raw si el contenido ha cambiado.
2. Fin = ahora - safety_lag, redondeado a 5 min (no se piden datos a medio escribir).
3. Ventanas semiabiertas [ini, fin) de `window_days`, contiguas.
4. Si una respuesta llega al tope (`limit`), puede faltar lo más antiguo de la
   ventana (la API ordena de más reciente a más antiguo): se parte en dos y se repite.
5. Cada ventana se guarda con su watermark en una transacción (checkpoint).
6. Si una ventana falla tras los reintentos, esa serie se detiene: su watermark
   se queda en la última ventana guardada y la siguiente ejecución sigue desde ahí.
"""
import json
from collections import deque
from datetime import timedelta

from .http_client import ApiError
from .timeutils import floor_to, iso, now_utc, parse_ts
from .windows import build_windows


def _meta(resp):
    return {"url": resp.url, "params": resp.params, "status": resp.status,
            "attempts": resp.attempts, "elapsed_ms": resp.elapsed_ms, "extracted_at": iso(now_utc())}


def end_of_extraction(ctx):
    t = ctx.cfg["time"]
    end = parse_ts(ctx.until) if ctx.until else ctx.now - timedelta(minutes=t["safety_lag_minutes"])
    return floor_to(end, t["align_minutes"])


def start_of_extraction(ctx, endpoint, entity, ecfg):
    history = parse_ts(ctx.cfg["time"]["history_start"])
    if ctx.since:
        return parse_ts(ctx.since), None
    wm = ctx.store.get_watermark(endpoint, entity)
    if ctx.mode == "full" or wm is None:
        return history, wm
    reread = timedelta(days=ecfg.get("reread_days", 0))
    return max(history, wm - reread), wm


def extract_series(ctx, endpoint, entity, path, ecfg, extra_params=None):
    """Extrae una serie (una estación o todos los eventos). Devuelve los registros vistos."""
    st = ctx.stats.get(endpoint, entity)
    label = endpoint if entity == "*" else f"{endpoint}[{entity}]"
    start, wm = start_of_extraction(ctx, endpoint, entity, ecfg)
    end = end_of_extraction(ctx)
    st["watermark_before"] = iso(wm) if wm else None
    if start >= end:
        st["status"] = "up_to_date"
        ctx.log.info("%s al día (watermark %s)", label, iso(wm or start))
        return []

    size = timedelta(days=ecfg["window_days"])
    min_size = timedelta(minutes=ecfg["min_window_minutes"])
    cap = ecfg["limit"]
    queue = deque(build_windows(start, end, size))
    ctx.log.info("%s: %d ventanas [%s, %s)", label, len(queue), iso(start), iso(end))
    if ctx.dry_run:
        for w in list(queue)[:3]:
            ctx.log.info("  [dry-run] %s", w)
        st["status"] = "dry_run"
        return []

    seen = []
    fmt = ctx.cfg["time"]["param_format"]
    while queue:
        w = queue.popleft()
        params = dict(extra_params or {}, **{"from": w.start.strftime(fmt),
                                             "to": w.request_end.strftime(fmt), "limit": cap})
        try:
            resp = ctx.client.get(path, params)
        except ApiError as exc:
            st["status"] = "failed"
            st["errors"].append(f"{w}: {exc}")
            ctx.store.log_error(ctx.run_id, endpoint, entity, str(exc), w, exc.status, exc.attempts)
            ctx.log.error("%s se detiene en %s: %s. El watermark se queda en el último tramo "
                          "guardado; la próxima ejecución sigue desde ahí.", label, w, exc)
            break
        st["requests"] += 1
        records = json.loads(resp.body)
        n = len(records)

        if n >= cap and w.duration > min_size:
            left, right = w.split()
            queue.appendleft(right)
            queue.appendleft(left)
            st["windows_split"] += 1
            ctx.log.warning("%s %s devolvió %d (= tope): se parte en dos", label, w, n)
            continue
        saturated = n >= cap
        if saturated:
            st["windows_saturated"] += 1
            ctx.log.error("%s %s sigue en el tope con la ventana mínima: pueden faltar datos", label, w)

        outside = sum(1 for r in records
                      if r.get(ecfg["time_field"]) and not w.contains(parse_ts(r[ecfg["time_field"]])))
        if outside:
            ctx.log.warning("%s %s: %d registros fuera de la ventana", label, w, outside)

        st["responses_new"] += ctx.store.save_response(
            ctx.run_id, endpoint, entity, _meta(resp), resp.text, n, window=w,
            saturated=saturated, advance_watermark=True)
        st["windows_ok"] += 1
        st["records"] += n
        seen.extend(records)

    wm_after = ctx.store.get_watermark(endpoint, entity)
    st["watermark_after"] = iso(wm_after) if wm_after else None
    if st["status"] == "pending":
        st["status"] = "ok"
        ctx.log.info("%s: %d registros en %d ventanas · watermark %s", label, st["records"],
                     st["windows_ok"], st["watermark_after"])
    return seen


def extract_readings(ctx, station_ids):
    ecfg = ctx.cfg["timeseries"]["readings"]
    for sid in station_ids:
        extract_series(ctx, "readings", sid, ecfg["path"].format(station_id=sid), ecfg)


def extract_events(ctx):
    ecfg = ctx.cfg["timeseries"]["events"]
    events = extract_series(ctx, "events", "*", ecfg["path"], ecfg)
    if ecfg.get("fetch_active_details") and events and not ctx.dry_run:
        extract_active_details(ctx, events, ecfg)


def extract_active_details(ctx, events, ecfg):
    """GET /events/{id} de los eventos todavía activos (resolved_at nulo o en el futuro).

    Así raw guarda una versión de cada evento activo por ejecución, que es lo que
    staging necesita para el historial SCD2 de su ciclo de vida.
    """
    now = ctx.now
    active = [e["id"] for e in events
              if not e.get("resolved_at") or parse_ts(e["resolved_at"]) > now]
    active = list(dict.fromkeys(active))[: ecfg.get("max_details_per_run", 500)]
    if not active:
        ctx.log.info("event_detail: ningún evento activo")
        return
    st = ctx.stats.get("event_detail")
    for eid in active:
        try:
            resp = ctx.client.get(f"{ecfg['path']}/{eid}")
        except ApiError as exc:
            st["errors"].append(f"{eid}: {exc}")
            ctx.store.log_error(ctx.run_id, "event_detail", eid, str(exc), None, exc.status, exc.attempts)
            continue
        st["requests"] += 1
        st["responses_new"] += ctx.store.save_response(
            ctx.run_id, "event_detail", eid, _meta(resp), resp.text, 1)
        st["records"] += 1
    st["status"] = "ok" if not st["errors"] or st["records"] else "failed"
    ctx.log.info("event_detail: %d eventos activos consultados (%d errores)", st["records"], len(st["errors"]))
