"""TRANSFORMACIÓN Y LIMPIEZA (responsable: B) — raw → staging (+ quarantine).

Salida: staging.stg_* limpios y tipados, quarantine.* con los rechazados (registro original + rule_id + motivo + run_id).

Pendiente (ver apartado "Reglas de datos" del documento de decisiones):
  [ ] timezone.py    hora del servidor → ts_utc y ts_local (America/Aruba), regla fijada con el pico de UV
  [ ] readings.py    tipos, unidades, duplicados (station_id + timestamp), rangos, día duplicado, trampas meteo
  [ ] events.py      eventos activos, coordenadas (lon, lat) → geometría, nulos
  [ ] inventory.py   estaciones, carreteras (paginación duplicada) y POIs
  [ ] quarantine.py  función común para mandar registros a cuarentena con su regla
  [ ] docs/trazabilidad.md  problema de la Fase 1 → regla → función
"""
from src.utils.logger import get_logger

log = get_logger(__name__)


def run(conn, run_id: int) -> None:
    log.info("[run %s] Transformación: pendiente de implementar", run_id)
