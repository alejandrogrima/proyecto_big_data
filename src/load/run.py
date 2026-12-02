"""MODELO Y CARGA (responsable: D) — staging → dw (modelo en estrella).

Salida: dw.dim_* y dw.fact_* listos para Power BI.

Pendiente (ver apartado "Modelo de datos" del documento de decisiones):
  [ ] sql/ddl/03_dimensions.sql y 04_facts.sql  (claves subrogadas, FK, CHECK, miembro desconocido -1)
  [ ] dimensions.py  dim_date (con festivos), dim_time, dim_station, dim_road, dim_zone, dim_event_type...
  [ ] facts.py       fact_events, fact_readings (y fact_road_month, opcional)
  [ ] scd2.py        fact_event_history: una versión por cada cambio de resolved_at o de estado
  [ ] carga idempotente con INSERT ... ON CONFLICT (dos ejecuciones seguidas = mismo resultado)
  [ ] distancias al servicio de emergencia más cercano con PostGIS
"""
from src.utils.logger import get_logger

log = get_logger(__name__)


def run(conn, run_id: int) -> None:
    log.info("[run %s] Carga al modelo: pendiente de implementar", run_id)
