"""MODELO Y CARGA (Persona D) — staging → dw (modelo en estrella).

Lo llama main.py como  load.run(conn, run_id)  después de transform y antes de quality.

Qué hace, en una sola transacción:
  1. Dimensiones (sql/load/dimensions.sql)      upsert por clave natural
  2. Eventos e historial (sql/load/events.sql)  upsert + versiones nuevas
  3. Lecturas (sql/load/readings.sql)           en incremental, solo lo que staging cargó desde la última marca
  4. Servicios cercanos (sql/load/nearest_poi.sql)
  5. Cuadre de recuentos staging ↔ dw: si falta algo, la carga falla (no se pierde nada en silencio)
Cada paso deja su resumen en meta.dw_load_steps (lo usa el informe de calidad).

Idempotente: dos ejecuciones seguidas con el mismo staging dejan dw igual.
Ajustes (tipos de servicio cercano, N) en config/load.json.
"""
import json
import re
import time
from pathlib import Path

from psycopg import sql as pgsql

from src.utils.config import ROOT
from src.utils.logger import get_logger

log = get_logger(__name__)

SQL_DIR = ROOT / "sql" / "load"
CONFIG_FILE = ROOT / "config" / "load.json"
FILES = ["dimensions.sql", "events.sql", "readings.sql", "nearest_poi.sql"]
DEFAULTS = {"nearest_poi_types": ["hospital", "shelter"], "nearest_poi_top_n": 3}

STEP_RE = re.compile(r"^-- @step (\w+)[ \t]*$", re.MULTILINE)

# Ventana de lecturas de esta carga (alias r = staging.stg_readings)
READINGS_SCOPE = ("r.loaded_at > COALESCE(:wm_from, '-infinity'::timestamptz) "
                  "AND r.loaded_at <= COALESCE(:wm_to, '-infinity'::timestamptz)")

# paso -> (filas que debían llegar, de ellas cuántas están ya en dw). Deben ser iguales.
CHECKS = {
    "fact_events": (
        "SELECT count(*) FROM staging.stg_events",
        "SELECT count(*) FROM staging.stg_events e JOIN dw.fact_events f USING (event_id)"),
    "fact_event_history_insert": (
        "SELECT count(*) FROM staging.stg_event_history",
        "SELECT count(*) FROM staging.stg_event_history s JOIN dw.fact_events e ON e.event_id = s.event_id "
        "JOIN dw.fact_event_history h ON h.event_key = e.event_key AND h.version_no = s.version_no"),
    "fact_readings": (
        f"SELECT count(*) FROM staging.stg_readings r WHERE {READINGS_SCOPE}",
        f"SELECT count(*) FROM staging.stg_readings r JOIN dw.dim_station st ON st.station_id = r.station_id "
        f"JOIN dw.fact_readings f ON f.station_key = st.station_key AND f.reading_ts_utc = r.ts_utc "
        f"WHERE {READINGS_SCOPE}"),
}


def load_config(path: Path = CONFIG_FILE) -> dict:
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    return cfg


def split_steps(text: str) -> list[tuple[str, str]]:
    """Separa un fichero .sql en [(nombre_del_paso, sentencia)] usando los marcadores '-- @step nombre'."""
    marcas = list(STEP_RE.finditer(text))
    pasos = []
    for i, m in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(text)
        sentencia = text[m.end():fin].strip()
        # quita comentarios sueltos que queden al final (preceden al siguiente marcador)
        lineas = sentencia.splitlines()
        while lineas and lineas[-1].lstrip().startswith("--"):
            lineas.pop()
        pasos.append((m.group(1), "\n".join(lineas).strip()))
    return pasos


def render(text: str, params: dict, context=None) -> str:
    """Sustituye :nombre por el valor como literal SQL seguro (solo los nombres de params; no toca '::')."""
    for nombre, valor in params.items():
        literal = pgsql.Literal(valor).as_string(context)
        text = re.sub(rf"(?<![:\w]):{nombre}\b", lambda _m, lit=literal: lit, text)
    return text


def _mode(conn, run_id: str) -> str:
    row = conn.execute("SELECT mode FROM meta.pipeline_runs WHERE run_id = %s", (run_id,)).fetchone()
    return row[0] if row else "incremental"


def _get_watermark(conn, name: str):
    row = conn.execute("SELECT last_loaded_at FROM meta.dw_watermarks WHERE name = %s", (name,)).fetchone()
    return row[0] if row else None


def _set_watermark(conn, name: str, value, run_id: str) -> None:
    conn.execute(
        """INSERT INTO meta.dw_watermarks (name, last_loaded_at, run_id) VALUES (%s, %s, %s)
           ON CONFLICT (name) DO UPDATE
              SET last_loaded_at = EXCLUDED.last_loaded_at, run_id = EXCLUDED.run_id, updated_at = now()""",
        (name, value, run_id))


def _save_step(conn, run_id, step, affected, expected, present, seconds) -> None:
    conn.execute(
        """INSERT INTO meta.dw_load_steps (run_id, step, rows_affected, rows_expected, rows_present, seconds)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (run_id, step) DO UPDATE
              SET rows_affected = EXCLUDED.rows_affected, rows_expected = EXCLUDED.rows_expected,
                  rows_present = EXCLUDED.rows_present, seconds = EXCLUDED.seconds""",
        (run_id, step, affected, expected, present, round(seconds, 2)))


def _warn_if_no_services(conn, cfg: dict) -> None:
    n = conn.execute("SELECT count(*) FROM dw.dim_poi WHERE poi_type = ANY(%s)",
                     (cfg["nearest_poi_types"],)).fetchone()[0]
    if n == 0:
        tipos = [r[0] for r in conn.execute("SELECT DISTINCT poi_type FROM dw.dim_poi ORDER BY 1")]
        log.warning("Ningún POI es de los tipos %s: fact_event_nearest_poi queda vacía. "
                    "Tipos disponibles: %s (edita config/load.json)", cfg["nearest_poi_types"], tipos)


def run(conn, run_id: str) -> dict:
    """Carga staging → dw. Devuelve {"status": "success" | "failed", ...} para main.py."""
    conn.commit()  # cierra cualquier transacción abierta por un bloque anterior
    t0 = time.time()
    try:
        mode = _mode(conn, run_id)
        full = mode in ("full", "seed")
        cfg = load_config()
        params = {
            "run_id": run_id,
            "wm_from": None if full else _get_watermark(conn, "fact_readings"),
            "wm_to": conn.execute("SELECT max(loaded_at) FROM staging.stg_readings").fetchone()[0],
            "full_reload": full,
            "poi_types": cfg["nearest_poi_types"],
            "top_n": int(cfg["nearest_poi_top_n"]),
        }
        log.info("[run %s] Carga al dw (modo %s, lecturas desde %s)", run_id, mode, params["wm_from"] or "el principio")

        steps: dict[str, dict] = {}
        for fichero in FILES:
            for nombre, sentencia in split_steps((SQL_DIR / fichero).read_text(encoding="utf-8")):
                t1 = time.time()
                afectadas = conn.execute(render(sentencia, params, conn)).rowcount
                esperadas = presentes = None
                if nombre in CHECKS:
                    esperadas = conn.execute(render(CHECKS[nombre][0], params, conn)).fetchone()[0]
                    presentes = conn.execute(render(CHECKS[nombre][1], params, conn)).fetchone()[0]
                    if presentes != esperadas:
                        raise RuntimeError(
                            f"Recuentos incoherentes en {nombre}: staging={esperadas}, dw={presentes} "
                            f"(¿estación, evento o dimensión que no llega al dw?)")
                _save_step(conn, run_id, nombre, afectadas, esperadas, presentes, time.time() - t1)
                steps[nombre] = {"rows_affected": afectadas, "expected": esperadas, "present": presentes}
                log.info("[run %s]   %-28s %10s filas", run_id, nombre, f"{afectadas:,}")

        if params["wm_to"] is not None:
            _set_watermark(conn, "fact_readings", params["wm_to"], run_id)
        _warn_if_no_services(conn, cfg)
        conn.commit()
        seconds = round(time.time() - t0, 1)
        log.info("[run %s] Carga al dw terminada en %s s", run_id, seconds)
        return {"status": "success", "mode": mode, "seconds": seconds, "steps": steps}
    except Exception as exc:
        conn.rollback()  # dw queda como estaba: la carga es atómica
        log.exception("[run %s] La carga al dw ha fallado", run_id)
        return {"status": "failed", "error": str(exc)}
