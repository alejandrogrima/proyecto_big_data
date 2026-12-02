"""Registro de ejecuciones en meta.pipeline_runs (el "número de lote" de cada carga)."""
import psycopg


def start_run(conn: psycopg.Connection, mode: str) -> int:
    """Crea una fila nueva en meta.pipeline_runs y devuelve su run_id."""
    row = conn.execute(
        "INSERT INTO meta.pipeline_runs (mode) VALUES (%s) RETURNING run_id", (mode,)
    ).fetchone()
    conn.commit()
    return row[0]


def end_run(conn: psycopg.Connection, run_id: int, status: str = "success",
            error: str | None = None) -> None:
    """Marca la ejecución como terminada (success o failed)."""
    conn.execute(
        """UPDATE meta.pipeline_runs
              SET finished_at = now(), status = %s, error_message = %s
            WHERE run_id = %s""",
        (status, error, run_id),
    )
    conn.commit()
