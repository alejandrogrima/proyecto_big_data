"""TRANSFORMACIÓN Y LIMPIEZA (responsable: B) — punto de entrada para main.py.

raw → staging (+ quarantine), con watermark propio en meta.stage_watermarks, el detalle
de cada ejecución en meta.transform_runs / meta.transform_entities y los registros
afectados por regla en meta.rule_results. Ver docs/transformacion.md y docs/trazabilidad.md.

Para usar la transformación por separado: python -m src.transform
"""
import os

from src.utils.logger import get_logger

from src.extract.runlog import close_logging, setup_logging

from .config import ROOT
from .runner import run_transform

log = get_logger(__name__)

# Modo de main.py -> modo de la transformación.
# seed e incremental: se transforma lo nuevo de raw desde el watermark de staging
# (tras un seed, eso es todo el histórico). full: se reprocesa todo raw (idempotente).
MODES = {"seed": "incremental", "incremental": "incremental", "full": "full"}


def run(conn, run_id: str, mode: str = "incremental") -> dict:
    """Transforma lo nuevo de raw y devuelve el resumen (status: success, partial o failed)."""
    run_log = setup_logging("transform_" + run_id, os.path.join(ROOT, "logs"))
    try:
        summary = run_transform(conn, run_id=run_id, mode=MODES[mode], log=run_log)
    finally:
        close_logging(run_log)
    log.info("[run %s] Transformación %s en %s s", run_id, summary["status"], summary.get("seconds"))
    return summary
