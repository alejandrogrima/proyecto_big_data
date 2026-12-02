"""CALIDAD AUTOMATIZADA (responsable: C) — comprobaciones en cada carga + informe.

Salida: meta.quality_results y un informe en reports/ por ejecución.

Pendiente (ver Tarea 6 del enunciado):
  [ ] checks.py  completitud, unicidad de claves, rangos, integridad referencial,
                 coherencia de recuentos entre capas (raw = staging + quarantine + duplicados)
  [ ] report.py  registros extraídos, cargados y en cuarentena por motivo, comparados con la Fase 1
"""
from src.utils.logger import get_logger

log = get_logger(__name__)


def run(conn, run_id: int) -> None:
    log.info("[run %s] Calidad: pendiente de implementar", run_id)
