"""Acceso a PostgreSQL para la transformación (staging, quarantine y meta).

Mismo patrón que el bloque de extracción: toda la lógica vive en funciones puras y
este módulo es la única parte que habla con la base de datos. Los tests usan
`tests/transform/memory_store.py`, que implementa esta misma interfaz en memoria.

Transacciones: ningún método hace commit. El orquestador hace `commit()` una vez por
respuesta de raw, junto con el avance del watermark: o se guarda todo (staging, cuarentena
y watermark) o nada. Una ejecución cortada se reanuda exactamente donde se quedó.
"""
import json

from .config import DDL_PATH

TS_COLS = ("reading_id", "station_id", "ts_utc", "temperature_c", "humidity_pct", "wind_speed_kmh",
           "wind_direction_deg", "pressure_hpa", "precipitation_mm", "visibility_km", "uv_index")
QUARANTINE_COLS = ("source_record_id", "rule_id", "reason", "payload", "source_response_id", "run_id")
QUARANTINE_ENTITIES = ("stations", "pois", "roads", "readings", "events")


class StagingStore:
    def __init__(self, conn):
        self.conn = conn
        self._n = 0

    # ------------------------------------------------------------- helpers
    def _exec(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def _all(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def init_schema(self):
        with open(DDL_PATH, encoding="utf-8") as f:
            self._exec(f.read())
        self.conn.commit()

    # ---------------------------------------------------------------- meta
    def start_run(self, run_id, mode, args):
        self._exec("""INSERT INTO meta.transform_runs (run_id, mode, args) VALUES (%s, %s, %s::jsonb)
                      ON CONFLICT (run_id) DO UPDATE SET mode = EXCLUDED.mode, args = EXCLUDED.args,
                           started_at = now(), finished_at = NULL, status = 'running', error_summary = NULL""",
                   (run_id, mode, json.dumps(args, default=str)))
        self.conn.commit()

    def finish_run(self, run_id, status, error_summary):
        self._exec("""UPDATE meta.transform_runs SET finished_at = now(), status = %s, error_summary = %s
                       WHERE run_id = %s""", (status, error_summary, run_id))
        self.conn.commit()

    def get_watermark(self, name):
        rows = self._all("SELECT last_response_id FROM meta.stage_watermarks WHERE name = %s", (name,))
        return rows[0][0] if rows else 0

    def set_watermark(self, name, response_id, run_id):
        self._exec("""INSERT INTO meta.stage_watermarks (name, last_response_id, run_id) VALUES (%s, %s, %s)
                      ON CONFLICT (name) DO UPDATE SET
                        last_response_id = GREATEST(meta.stage_watermarks.last_response_id, EXCLUDED.last_response_id),
                        updated_at = now(), run_id = EXCLUDED.run_id""", (name, response_id, run_id))

    def reset_watermarks(self, names=None):
        if names:
            self._exec("DELETE FROM meta.stage_watermarks WHERE name = ANY(%s)", (list(names),))
        else:
            self._exec("DELETE FROM meta.stage_watermarks")
        self.conn.commit()

    def sync_catalog(self, rules):
        for r in rules:
            self._exec("""INSERT INTO meta.rule_catalog (rule_id, entity, action, title, problem, function, test)
                          VALUES (%s,%s,%s,%s,%s,%s,%s)
                          ON CONFLICT (rule_id) DO UPDATE SET entity = EXCLUDED.entity, action = EXCLUDED.action,
                            title = EXCLUDED.title, problem = EXCLUDED.problem, function = EXCLUDED.function,
                            test = EXCLUDED.test, updated_at = now()""",
                       (r.rule_id, r.entity, r.action, r.title, r.problem, r.function, r.test))
        self.conn.commit()

    def save_rule_results(self, run_id, hits, rules):
        for rule_id, n in hits.items():
            info = rules.get(rule_id)
            self._exec("""INSERT INTO meta.rule_results (run_id, rule_id, entity, records_affected)
                          VALUES (%s,%s,%s,%s)
                          ON CONFLICT (run_id, rule_id) DO UPDATE SET records_affected = EXCLUDED.records_affected""",
                       (run_id, rule_id, info.entity if info else "?", n))
        self.conn.commit()

    def save_entity_stats(self, run_id, entity, st):
        self._exec("""INSERT INTO meta.transform_entities
                        (run_id, entity, status, responses, records_in, staged, skipped_existing, quarantined,
                         moved_to_quarantine, ignored_conflicts, error)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                      ON CONFLICT (run_id, entity) DO UPDATE SET
                        status = EXCLUDED.status, responses = EXCLUDED.responses, records_in = EXCLUDED.records_in,
                        staged = EXCLUDED.staged, skipped_existing = EXCLUDED.skipped_existing,
                        quarantined = EXCLUDED.quarantined, moved_to_quarantine = EXCLUDED.moved_to_quarantine,
                        ignored_conflicts = EXCLUDED.ignored_conflicts, error = EXCLUDED.error""",
                   (run_id, entity, st.status, st.responses, st.records_in, st.staged, st.skipped_existing,
                    st.quarantined, st.moved_to_quarantine, st.ignored_conflicts, st.error))
        self.conn.commit()

    def save_diagnostic(self, run_id, name, result):
        self._exec("INSERT INTO meta.diagnostics (run_id, name, result) VALUES (%s,%s,%s::jsonb)",
                   (run_id, name, json.dumps(result, default=str)))
        self.conn.commit()

    # ----------------------------------------------------------------- raw
    def iter_responses(self, endpoints, after_id, batch=3):
        """Respuestas de raw con response_id > after_id, en orden, de `batch` en `batch`."""
        last = after_id
        while True:
            rows = self._all("""SELECT response_id, run_id, endpoint, entity, extracted_at, source, payload
                                  FROM raw.api_responses
                                 WHERE endpoint = ANY(%s) AND response_id > %s
                                   AND http_status BETWEEN 200 AND 299
                                 ORDER BY response_id LIMIT %s""", (list(endpoints), last, batch))
            self.conn.commit()      # no dejar una transacción abierta mientras se procesa
            if not rows:
                return
            for rid, run, ep, ent, ext, src, payload in rows:
                yield {"response_id": rid, "run_id": run, "endpoint": ep, "entity": ent,
                       "extracted_at": ext, "source": src, "payload": payload}
            last = rows[-1][0]

    def max_response_id(self, endpoints):
        rows = self._all("SELECT COALESCE(max(response_id), 0) FROM raw.api_responses WHERE endpoint = ANY(%s)",
                         (list(endpoints),))
        return rows[0][0]

    # ------------------------------------------------------------- escritura
    def _copy_rows(self, table, cols, rows):
        with self.conn.cursor() as cur:
            with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row([r.get(c) for c in cols])

    def upsert(self, table, rows, key, update=True, cols=None):
        """Inserta en bloque (COPY -> tabla temporal -> INSERT ... ON CONFLICT).

        update=True: actualiza la fila si la clave `key` ya existe (inventario, eventos).
        update=False: ignora las filas que choquen con cualquier clave única (lecturas).
        Devuelve cuántas filas se han escrito. Las geometrías van como EWKT (texto).
        """
        if not rows:
            return 0
        cols = list(cols or rows[0].keys())
        self._n += 1
        tmp = f"_tmp_{self._n}"
        with self.conn.cursor() as cur:
            cur.execute(f"CREATE TEMP TABLE {tmp} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP")
        self._copy_rows(tmp, cols, rows)
        col_list = ", ".join(cols)
        if update:
            sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != key)
            sql = (f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM {tmp} "
                   f"ON CONFLICT ({key}) DO UPDATE SET {sets}")
        else:
            sql = f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM {tmp} ON CONFLICT DO NOTHING"
        n = self._exec(sql)
        self._exec(f"DROP TABLE {tmp}")
        return n

    def quarantine(self, entity, records):
        """Una tabla de cuarentena por entidad: registro original + rule_id + motivo + run_id."""
        if entity not in QUARANTINE_ENTITIES:
            raise ValueError(f"Entidad sin tabla de cuarentena: {entity}")
        if not records:
            return 0
        self._n += 1
        tmp = f"_tmpq_{self._n}"
        self._exec(f"""CREATE TEMP TABLE {tmp} (source_record_id text, rule_id text, reason text,
                       payload jsonb, source_response_id bigint, run_id text) ON COMMIT DROP""")
        self._copy_rows(tmp, QUARANTINE_COLS, records)
        n = self._exec(f"""INSERT INTO quarantine.{entity} ({', '.join(QUARANTINE_COLS)})
                           SELECT {', '.join(QUARANTINE_COLS)} FROM {tmp}
                           ON CONFLICT (source_record_id, rule_id) DO NOTHING""")
        self._exec(f"DROP TABLE {tmp}")
        return n

    # ----------------------------------------------------------------- lectura
    def ids(self, table, col):
        return {str(r[0]) for r in self._all(f"SELECT {col} FROM {table}")}

    def readings_between(self, station_id, ts_from, ts_to):
        rows = self._all(f"""SELECT {', '.join(TS_COLS)} FROM staging.stg_readings
                              WHERE station_id = %s AND ts_utc BETWEEN %s AND %s""",
                         (station_id, ts_from, ts_to))
        out = []
        for r in rows:
            d = dict(zip(TS_COLS, r))
            d["reading_id"], d["station_id"] = str(d["reading_id"]), str(d["station_id"])
            out.append(d)
        return out

    def delete_readings(self, ids):
        return self._exec("DELETE FROM staging.stg_readings WHERE reading_id = ANY(%s::uuid[])", (list(ids),))

    def flag_station_outliers(self, ts_from, ts_to, max_deviation, min_stations):
        """Recalcula is_station_outlier en [ts_from, ts_to). Devuelve cuántas lecturas hay marcadas ahí."""
        meds = ", ".join(f"percentile_cont(0.5) WITHIN GROUP (ORDER BY {v}) AS m_{v}" for v in max_deviation)
        cond = " OR ".join(f"abs(r.{v} - med.m_{v}) > {float(t)}" for v, t in max_deviation.items())
        first = next(iter(max_deviation))
        self._exec(f"""
            WITH med AS (
                SELECT ts_utc, {meds} FROM staging.stg_readings
                 WHERE ts_utc >= %(a)s AND ts_utc < %(b)s
                 GROUP BY ts_utc HAVING count({first}) >= %(n)s),
            calc AS (
                SELECT r.reading_id, COALESCE(({cond}), false) AS flag
                  FROM staging.stg_readings r JOIN med USING (ts_utc)
                 WHERE r.ts_utc >= %(a)s AND r.ts_utc < %(b)s)
            UPDATE staging.stg_readings r SET is_station_outlier = calc.flag
              FROM calc WHERE r.reading_id = calc.reading_id AND r.is_station_outlier IS DISTINCT FROM calc.flag""",
                   {"a": ts_from, "b": ts_to, "n": min_stations})
        return self._all("""SELECT count(*) FROM staging.stg_readings
                             WHERE is_station_outlier AND ts_utc >= %s AND ts_utc < %s""", (ts_from, ts_to))[0][0]

    # ----------------------------------------------------------------- eventos
    def current_versions(self, event_ids):
        if not event_ids:
            return {}
        rows = self._all("""SELECT event_id, version_no, valid_from, resolved_at_utc, is_active
                              FROM staging.stg_event_history
                             WHERE is_current AND event_id = ANY(%s::uuid[])""", (list(event_ids),))
        return {str(r[0]): {"version_no": r[1], "valid_from": r[2], "resolved_at_utc": r[3], "is_active": r[4]}
                for r in rows}

    def write_versions(self, closing, new_rows):
        """Cierra las versiones vigentes y añade las nuevas (en este orden: índice único parcial)."""
        if closing:
            with self.conn.cursor() as cur:
                cur.executemany("""UPDATE staging.stg_event_history SET is_current = false, valid_to = %s
                                    WHERE event_id = %s AND version_no = %s AND is_current""",
                                [(valid_to, eid, ver) for eid, ver, valid_to in closing])
        if new_rows:
            from .lifecycle import HISTORY_COLS
            self._copy_rows("staging.stg_event_history", HISTORY_COLS, new_rows)

    def elapsed_active_events(self, now):
        rows = self._all("""SELECT event_id, started_at_utc, resolved_at_utc, resolved_at_local, severity, version_no
                              FROM staging.stg_events
                             WHERE is_active AND resolved_at_utc IS NOT NULL AND resolved_at_utc <= %s""", (now,))
        keys = ("event_id", "started_at_utc", "resolved_at_utc", "resolved_at_local", "severity", "version_no")
        return [dict(zip(keys, (str(r[0]),) + tuple(r[1:]))) for r in rows]

    def update_event_state(self, rows):
        if rows:
            with self.conn.cursor() as cur:
                cur.executemany("""UPDATE staging.stg_events SET is_active = %s, duration_h = %s,
                                          observed_at = %s, version_no = %s WHERE event_id = %s""",
                                [(r["is_active"], r["duration_h"], r["observed_at"], r["version_no"], r["event_id"])
                                 for r in rows])

    # ------------------------------------------------------------ diagnósticos
    def uv_profile_by_month(self, tz):
        rows = self._all("""SELECT to_char(date_trunc('month', ts_utc AT TIME ZONE %(tz)s), 'YYYY-MM') AS m,
                                   extract(hour FROM ts_utc AT TIME ZONE %(tz)s)::int AS h, avg(uv_index)
                              FROM staging.stg_readings GROUP BY 1, 2""", {"tz": tz})
        out = {}
        for m, h, v in rows:
            out.setdefault(m, {})[h] = float(v) if v is not None else 0.0
        return out

    def daily_profile(self, tz):
        rows = self._all("""SELECT extract(hour FROM ts_utc AT TIME ZONE %(tz)s)::int AS h,
                                   avg(temperature_c), avg(humidity_pct), avg(uv_index)
                              FROM staging.stg_readings GROUP BY 1""", {"tz": tz})
        out = {"temperature_c": {}, "humidity_pct": {}, "uv_index": {}}
        for h, t, hu, uv in rows:
            out["temperature_c"][h], out["humidity_pct"][h], out["uv_index"][h] = float(t), float(hu), float(uv)
        return out
