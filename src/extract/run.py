"""EXTRACCIÓN (responsable: A) — punto de entrada para main.py.

API del cliente (o los ficheros de la Fase 1 en modo seed) → raw.api_responses,
con watermark en meta.watermarks y detalle por endpoint en meta.run_endpoints.

main.py ya ha creado la fila de la ejecución en meta.pipeline_runs: aquí solo se
extrae y, al final, se apuntan en esa fila las peticiones, reintentos y registros.
Para usar la extracción por separado: python -m src.extract (ver docs/extraccion.md).
"""
import os

from src.utils.config import settings
from src.utils.logger import get_logger

from .extractor import ROOT, load_config, run_extract
from .runlog import close_logging, setup_logging
from .seed import run_seed
from .store import PostgresStore

log = get_logger(__name__)


def _run_seed(conn, run_id: int | str) -> dict:
    """Llena raw con los ficheros ya descargados en la Fase 1 (SEED_DIR del .env)."""
    store = PostgresStore(conn)
    run_log = setup_logging(run_id, os.path.join(ROOT, "logs"))
    try:
        stats = run_seed(store, run_id, str(settings.seed_dir), load_config(), run_log)
        for (endpoint, entity), st in stats.items.items():
            store.save_run_endpoint(run_id, endpoint, entity, st)
    finally:
        close_logging(run_log)
    return {"status": stats.status, "requests": 0, "retries": 0,
            "records": stats.records, "errors": stats.errors}


def run(conn, run_id: str, mode: str) -> dict:
    """Extrae según el modo ('seed', 'full' o 'incremental') y devuelve el resumen."""
    if mode == "seed":
        summary = _run_seed(conn, run_id)
    else:
        summary = run_extract(conn, mode, run_id=run_id, manage_run=False)

    conn.execute(
        """UPDATE meta.pipeline_runs
              SET requests = %s, http_retries = %s, records = %s, errors = %s
            WHERE run_id = %s""",
        (summary["requests"], summary["retries"], summary["records"], summary["errors"], run_id),
    )
    conn.commit()
    log.info("[run %s] Extracción %s: %s registros, %s errores", run_id, summary["status"],
             summary["records"], summary["errors"])
    return summary
