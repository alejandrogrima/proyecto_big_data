"""Lecturas meteorológicas: raw (respuestas JSON) -> staging.stg_readings (+ quarantine.readings).

Por cada respuesta de raw (una ventana de una estación):
  1. cada lectura pasa por las reglas R-READ-01..06; las que fallan van a cuarentena;
  2. las que ya estaban en staging (misma id) se saltan: la carga es idempotente;
  3. si dos lecturas coinciden en (station_id, ts_utc) -> R-READ-07: se elige la serie
     coherente (ver series.py) y la otra va a cuarentena;
  4. se inserta el resto en bloque (COPY) y se avanza el watermark en la misma transacción.
Al final de la ejecución, R-READ-08 marca las lecturas que se desvían de las demás estaciones.
"""
from collections import defaultdict
from datetime import timedelta

from .catalog import FLAG, QUARANTINE, rule
from .rules import READING_COLS, READING_RULES, READING_VARS, Reject, run_rules
from .series import resolve_run
from .stats import quarantine_from_row, quarantine_record


def transform_reading(raw, ctx):
    return run_rules(READING_RULES, raw, ctx)


def _unambiguous_neighbor(index, start, step, direction, steps):
    """Primera lectura no duplicada a `step` de distancia, hasta `steps` instantes."""
    for k in range(1, steps + 1):
        row = index.get(start + direction * step * k)
        if row is not None:
            return row
    return None


@rule("R-READ-07", "readings", QUARANTINE, "Día duplicado: dos lecturas por (estación, instante)",
      "6.912 filas repetidas el 30-31/10/2026 con valores distintos (Fase 1, Duplicados; doc. F2: serie coherente con el día anterior y el siguiente)")
def resolve_station_duplicates(conflicts, unambiguous, ctx, log):
    """conflicts: {ts_utc: [filas candidatas]}; unambiguous: {ts_utc: fila no duplicada}.

    Devuelve {id_de_fila_perdedora: motivo} y {id_de_fila_ganadora}.
    """
    dcfg = ctx.cfg["readings"]["duplicates"]
    step = timedelta(minutes=dcfg["step_minutes"])
    ts_sorted = sorted(conflicts)
    runs, cur = [], []
    for ts in ts_sorted:
        if cur and ts - cur[-1] > step * 1.5:
            runs.append(cur)
            cur = []
        cur.append(ts)
    if cur:
        runs.append(cur)

    losers, winners = {}, set()
    for run in runs:
        steps = [sorted(conflicts[ts], key=lambda r: r["reading_id"]) for ts in run]
        prev_ref = _unambiguous_neighbor(unambiguous, run[0], step, -1, dcfg["context_steps"])
        next_ref = _unambiguous_neighbor(unambiguous, run[-1], step, +1, dcfg["context_steps"])
        chosen, margin = resolve_run(steps, prev_ref, next_ref, dcfg["features"])
        if prev_ref is None and next_ref is None:
            log.warning("Duplicados %s: tramo %s..%s sin lecturas limpias alrededor; se elige por continuidad interna",
                        steps[0][0]["station_id"], run[0], run[-1])
        elif margin < dcfg["min_margin"]:
            log.warning("Duplicados %s: tramo %s..%s con poca confianza (%.2f): las dos series encajan casi igual",
                        steps[0][0]["station_id"], run[0], run[-1], margin)
        else:
            log.info("Duplicados %s: tramo %s..%s resuelto (%d instantes, confianza %.2f)",
                     steps[0][0]["station_id"], run[0], run[-1], len(run), margin)
        for cands, win in zip(steps, chosen):
            winners.add(win["reading_id"])
            for c in cands:
                if c is not win:
                    losers[c["reading_id"]] = (f"Duplicado (station_id, ts_utc)=({c['station_id']}, {c['ts_utc'].isoformat()}): "
                                               f"se conserva la serie coherente con el día anterior y el siguiente "
                                               f"(confianza {margin:.2f})")
    return losers, winners


def _station_rows(store, ctx, sid, srows, stats, resp, quarantined, log):
    """Decide qué filas de una estación se insertan; devuelve la lista a insertar."""
    dcfg = ctx.cfg["readings"]["duplicates"]
    step = timedelta(minutes=dcfg["step_minutes"])
    pad = step * dcfg["context_steps"]
    lo, hi = min(r["ts_utc"] for r in srows), max(r["ts_utc"] for r in srows)
    existing = store.readings_between(sid, lo - pad, hi + pad)
    ex_ids = {e["reading_id"] for e in existing}
    ex_by_ts = {e["ts_utc"]: e for e in existing}

    fresh = []
    for r in srows:
        if r["reading_id"] in ex_ids:
            stats.skipped_existing += 1
        else:
            fresh.append(r)

    cands = defaultdict(list)
    for r in fresh:
        cands[r["ts_utc"]].append(r)
    unambiguous = dict(ex_by_ts)
    conflicts, to_insert = {}, []
    for ts, lst in cands.items():
        if ts in ex_by_ts:
            lst = lst + [ex_by_ts[ts]]
        if len(lst) == 1:
            to_insert.append(lst[0])
            unambiguous[ts] = lst[0]
        else:
            conflicts[ts] = lst
            unambiguous.pop(ts, None)

    if conflicts:
        losers, winners = resolve_station_duplicates(conflicts, unambiguous, ctx, log)
        ctx.hit("R-READ-07", len(losers))
        for ts, lst in conflicts.items():
            for c in lst:
                if c["reading_id"] in losers:
                    reason = losers[c["reading_id"]]
                    if c["reading_id"] in ex_ids:      # ya estaba en staging: se retira y pasa a cuarentena
                        store.delete_readings([c["reading_id"]])
                        stats.moved_to_quarantine += 1
                        quarantined.append(quarantine_from_row(
                            {k: c.get(k) for k in READING_COLS if k in c}, "R-READ-07", reason + " [fila retirada de staging]",
                            c["reading_id"], resp["response_id"], ctx.run_id))
                    else:
                        stats.quarantined += 1
                        quarantined.append(quarantine_record(c["_raw"], _Rej("R-READ-07", reason), resp, 0, ctx.run_id))
                elif c["reading_id"] not in ex_ids:
                    to_insert.append(c)
    return to_insert


class _Rej:
    def __init__(self, rule_id, reason):
        self.rule_id, self.reason = rule_id, reason


def process_readings_response(store, ctx, resp, stats, log):
    payload = resp["payload"]
    ctx.source_response_id = resp["response_id"]
    rows, quarantined, seen = [], [], set()
    for i, raw in enumerate(payload if isinstance(payload, list) else []):
        stats.records_in += 1
        try:
            row = transform_reading(raw, ctx)
        except Reject as rej:
            ctx.hit(rej.rule_id)
            stats.quarantined += 1
            quarantined.append(quarantine_record(raw, rej, resp, i, ctx.run_id))
            continue
        if row["reading_id"] in seen:           # la misma id dos veces en la respuesta
            stats.skipped_existing += 1
            continue
        seen.add(row["reading_id"])
        row.update(run_id=ctx.run_id, source_response_id=resp["response_id"], _raw=raw)
        rows.append(row)

    by_station = defaultdict(list)
    for r in rows:
        by_station[r["station_id"]].append(r)
    to_insert = []
    for sid, srows in by_station.items():
        to_insert += _station_rows(store, ctx, sid, srows, stats, resp, quarantined, log)

    inserted = store.upsert("staging.stg_readings", to_insert, None, update=False, cols=READING_COLS)
    stats.staged += inserted
    if inserted != len(to_insert):
        stats.ignored_conflicts += len(to_insert) - inserted
        log.error("readings: %d filas descartadas por clave única al insertar (respuesta %s)",
                  len(to_insert) - inserted, resp["response_id"])
    for r in to_insert:
        ctx.touch_ts(r["ts_utc"])
    if quarantined:
        store.quarantine("readings", quarantined)


@rule("R-READ-08", "readings", FLAG, "Lectura que se desvía de las demás estaciones",
      "Extremos de presión en una sola estación (985 hPa en Arikok frente a 1.014 en las vecinas) (Fase 1, Consistencia; doc. F2: caídas en una sola estación)")
def flag_station_outliers(store, ctx, log):
    """Marca is_station_outlier en las lecturas que se desvían de la mediana de TODAS las
    estaciones en el mismo instante. Se recalcula el rango de instantes cargado en esta ejecución.

    Decisión: se MARCA, no se manda a cuarentena. El documento propone cuarentena si se
    «desvía mucho»; aquí queda desactivada porque la Fase 1 concluye que son anomalías locales
    (tratarlas como tales) y quitarlas del hecho borraría los extremos que el análisis quiere ver.
    """
    lo, hi = ctx.ts_range
    ocfg = ctx.cfg["readings"]["station_outliers"]
    if lo is None or not ocfg["max_deviation"]:
        return 0
    bad = [v for v in ocfg["max_deviation"] if v not in READING_VARS]
    if bad:
        raise ValueError(f"station_outliers: variables desconocidas {bad}")
    chunk = timedelta(days=ocfg["chunk_days"])
    total, start = 0, lo
    while start <= hi:
        end = min(start + chunk, hi + timedelta(seconds=1))
        total += store.flag_station_outliers(start, end, ocfg["max_deviation"], ocfg["min_stations"])
        start = end
    ctx.hit("R-READ-08", total)
    log.info("R-READ-08: %d lecturas marcadas como desviadas de las demás estaciones", total)
    return total
