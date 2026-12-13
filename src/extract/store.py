"""Acceso a PostgreSQL para la extracción: raw.api_responses y tablas meta.*.

Cada ventana se guarda en UNA transacción junto con el avance de su watermark:
o entran las dos cosas o ninguna. Así el watermark solo avanza si la carga de
esa ventana termina bien, y una ejecución cortada se reanuda exactamente donde
se quedó.
"""
import hashlib
import json
import os

from .timeutils import parse_ts

DDL_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "sql", "ddl", "01_meta_raw.sql")


def connect(dsn=None):
    """Conecta con psycopg 3.

    Orden: el dsn recibido, DATABASE_URL si existe, y si no las variables POSTGRES_*
    del .env (las mismas que usa docker compose y src/utils/db.py).
    """
    import psycopg  # import aquí: los tests unitarios no lo necesitan

    dsn = dsn or os.environ.get("DATABASE_URL")
    if dsn:
        return psycopg.connect(dsn)
    return psycopg.connect(host=os.environ.get("POSTGRES_HOST", "localhost"),
                           port=int(os.environ.get("POSTGRES_PORT", "5432")),
                           dbname=os.environ.get("POSTGRES_DB", "aruba"),
                           user=os.environ.get("POSTGRES_USER", "aruba"),
                           password=os.environ.get("POSTGRES_PASSWORD", ""))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PostgresStore:
    def __init__(self, conn):
        self.conn = conn

    # ------------------------------------------------------------- helpers
    def _exec(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)

    def _one(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def _all(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def init_schema(self):
        with open(DDL_PATH, encoding="utf-8") as f:
            self._exec(f.read())
        self.conn.commit()

    # ---------------------------------------------------------------- runs
    def start_run(self, run_id, mode, args):
        self._exec("INSERT INTO meta.pipeline_runs (run_id, mode, args) VALUES (%s, %s, %s::jsonb)",
                   (run_id, mode, json.dumps(args, default=str)))
        self.conn.commit()

    def finish_run(self, run_id, status, requests, retries, records, errors, error_summary):
        self._exec("""UPDATE meta.pipeline_runs
                         SET finished_at = now(), status = %s, requests = %s, http_retries = %s,
                             records = %s, errors = %s, error_summary = %s
                       WHERE run_id = %s""",
                   (status, requests, retries, records, errors, error_summary, run_id))
        self.conn.commit()

    def save_run_endpoint(self, run_id, endpoint, entity, st):
        self._exec("""INSERT INTO meta.run_endpoints
                        (run_id, endpoint, entity, status, requests, records, responses_new,
                         windows_ok, windows_split, windows_saturated, unique_ids, expected_total,
                         watermark_before, watermark_after, errors)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                      ON CONFLICT (run_id, endpoint, entity) DO UPDATE SET
                        status = EXCLUDED.status, requests = EXCLUDED.requests,
                        records = EXCLUDED.records, responses_new = EXCLUDED.responses_new,
                        windows_ok = EXCLUDED.windows_ok, windows_split = EXCLUDED.windows_split,
                        windows_saturated = EXCLUDED.windows_saturated,
                        unique_ids = EXCLUDED.unique_ids, expected_total = EXCLUDED.expected_total,
                        watermark_after = EXCLUDED.watermark_after, errors = EXCLUDED.errors""",
                   (run_id, endpoint, entity, st["status"], st["requests"], st["records"],
                    st["responses_new"], st["windows_ok"], st["windows_split"],
                    st["windows_saturated"], st.get("unique_ids"), st.get("expected_total"),
                    st.get("watermark_before"), st.get("watermark_after"),
                    json.dumps(st["errors"], default=str)))
        self.conn.commit()

    def log_error(self, run_id, endpoint, entity, message, window=None, status=None, attempts=None):
        self._exec("""INSERT INTO meta.run_errors
                        (run_id, endpoint, entity, window_from, window_to, http_status, attempts, message)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (run_id, endpoint, entity, window.start if window else None,
                    window.end if window else None, status, attempts, message[:2000]))
        self.conn.commit()

    # ---------------------------------------------------------- watermarks
    def get_watermark(self, endpoint, entity="*"):
        row = self._one("SELECT last_loaded_to FROM meta.watermarks WHERE endpoint = %s AND entity = %s",
                        (endpoint, entity))
        return parse_ts(row[0]) if row else None

    def reset_watermark(self, endpoint, entity=None):
        if entity is None:
            self._exec("DELETE FROM meta.watermarks WHERE endpoint = %s", (endpoint,))
        else:
            self._exec("DELETE FROM meta.watermarks WHERE endpoint = %s AND entity = %s", (endpoint, entity))
        self.conn.commit()

    def _upsert_watermark_sql(self):
        # GREATEST: el watermark nunca retrocede (p. ej. al releer eventos o en recargas puntuales)
        return """INSERT INTO meta.watermarks (endpoint, entity, last_loaded_to, run_id)
                  VALUES (%s, %s, %s, %s)
                  ON CONFLICT (endpoint, entity) DO UPDATE SET
                    last_loaded_to = GREATEST(meta.watermarks.last_loaded_to, EXCLUDED.last_loaded_to),
                    updated_at = now(), run_id = EXCLUDED.run_id"""

    # ------------------------------------------------------------------ raw
    def save_response(self, run_id, endpoint, entity, resp_meta, payload_text, record_count,
                      window=None, page=None, page_size=None, saturated=False, source="api",
                      advance_watermark=False):
        """Inserta una respuesta en raw (y, si toca, avanza el watermark) en una transacción.

        Devuelve True si la fila es nueva y False si ya existía idéntica (idempotencia).
        """
        sha = sha256_text(payload_text)
        with self.conn.cursor() as cur:
            cur.execute("""INSERT INTO raw.api_responses
                             (run_id, source, endpoint, entity, request_url, request_params,
                              window_from, window_to, page, page_size, http_status, attempts,
                              elapsed_ms, extracted_at, record_count, saturated, payload, payload_sha256)
                           VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                           ON CONFLICT DO NOTHING""",
                        (run_id, source, endpoint, entity, resp_meta["url"],
                         json.dumps(resp_meta.get("params") or {}, default=str),
                         window.start if window else None, window.end if window else None,
                         page, page_size, resp_meta.get("status", 200), resp_meta.get("attempts", 1),
                         resp_meta.get("elapsed_ms"), resp_meta["extracted_at"], record_count,
                         saturated, payload_text, sha))
            inserted = cur.rowcount == 1
            if advance_watermark and window is not None:
                cur.execute(self._upsert_watermark_sql(), (endpoint, entity, window.end, run_id))
        self.conn.commit()
        return inserted

    def set_watermark(self, endpoint, entity, value, run_id):
        self._exec(self._upsert_watermark_sql(), (endpoint, entity, value, run_id))
        self.conn.commit()

    def last_extracted_at(self, endpoint):
        """Fecha de la última descarga completa de un endpoint (None si no hay ninguna).

        No basta con mirar raw: si el inventario no ha cambiado, las respuestas son idénticas,
        no se guardan otra vez y raw sigue con la fecha de la primera descarga. Por eso cuenta
        también cada ejecución (no seed) en la que el endpoint terminó bien.
        """
        row = self._one("""SELECT GREATEST(
                                 (SELECT max(extracted_at) FROM raw.api_responses WHERE endpoint = %s),
                                 (SELECT max(p.started_at)
                                    FROM meta.run_endpoints e
                                    JOIN meta.pipeline_runs p USING (run_id)
                                   WHERE e.endpoint = %s AND e.status = 'ok' AND p.mode <> 'seed'))""",
                        (endpoint, endpoint))
        return parse_ts(row[0]) if row and row[0] else None

    def latest_inventory_ids(self, endpoint, id_field="id"):
        """Ids del último snapshot de inventario guardado (p. ej. estaciones para las lecturas)."""
        rows = self._all("""WITH last AS (
                               SELECT run_id FROM raw.api_responses
                                WHERE endpoint = %s ORDER BY extracted_at DESC LIMIT 1)
                            SELECT DISTINCT item ->> %s
                              FROM raw.api_responses r
                              JOIN last USING (run_id)
                              CROSS JOIN LATERAL jsonb_array_elements(
                                   CASE WHEN jsonb_typeof(r.payload) = 'array' THEN r.payload
                                        ELSE r.payload -> 'items' END) AS item
                             WHERE r.endpoint = %s
                             ORDER BY 1""", (endpoint, id_field, endpoint))
        return [r[0] for r in rows if r[0]]

    def coverage(self, endpoint):
        """Ventanas guardadas por entidad, para la auditoría de huecos y solapes."""
        return [(e, parse_ts(a), parse_ts(b), run, src) for e, a, b, run, src in self._all(
            """SELECT entity, window_from, window_to, run_id, source FROM raw.api_responses
                WHERE endpoint = %s AND window_from IS NOT NULL
                ORDER BY entity, window_from""", (endpoint,))]

    def saturated_windows(self, endpoint):
        return self._all("""SELECT entity, window_from, window_to FROM raw.api_responses
                             WHERE endpoint = %s AND saturated""", (endpoint,))

    # ----------------------------------------------------------------- seed
    def copy_csv(self, table, columns, path):
        """COPY de un CSV con cabecera a una tabla (para --seed de readings.csv)."""
        cols = ", ".join(columns)
        with self.conn.cursor() as cur:
            with cur.copy(f"COPY {table} ({cols}) FROM STDIN (FORMAT csv, HEADER true)") as cp:
                with open(path, "rb") as f:
                    while chunk := f.read(1 << 20):
                        cp.write(chunk)
        self.conn.commit()

    def execute(self, sql, params=None, commit=True):
        self._exec(sql, params)
        if commit:
            self.conn.commit()

    def query(self, sql, params=None):
        return self._all(sql, params)
