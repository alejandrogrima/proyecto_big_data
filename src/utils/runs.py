"""Registro de ejecuciones en meta.pipeline_runs (el "número de lote" de cada carga).

La tabla la define sql/ddl/01_meta_raw.sql. El run_id es un texto con la fecha UTC y
un sufijo aleatorio (p. ej. 20261202T181500Z_a1b2c3): se lee y se ordena por fecha.
"""
import json
import uuid
from datetime import datetime, timezone

import psycopg


def new_run_id() -> str:
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{now}_{uuid.uuid4().hex[:6]}"


def start_run(conn: psycopg.Connection, mode: str, args: dict | None = None) -> str:
    """Crea la fila de la ejecución en meta.pipeline_runs y devuelve su run_id."""
    run_id = new_run_id()
    conn.execute(
        "INSERT INTO meta.pipeline_runs (run_id, mode, args) VALUES (%s, %s, %s::jsonb)",
        (run_id, mode, json.dumps(args or {})),
    )
    conn.commit()
    return run_id


def end_run(conn: psycopg.Connection, run_id: str, status: str = "success",
            error: str | None = None) -> None:
    """Marca la ejecución como terminada: success, partial o failed."""
    conn.execute(
        """UPDATE meta.pipeline_runs
              SET finished_at = now(), status = %s, error_summary = %s
            WHERE run_id = %s""",
        (status, error[:2000] if error else None, run_id),
    )
    conn.commit()
