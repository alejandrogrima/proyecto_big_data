"""FUENTES EXTERNAS (responsable: C) — fuentes públicas → esquema raw.

Salida: raw.ext_* con los datos descargados + fuente, licencia, fecha de descarga y run_id.

Pendiente (ver apartado "Fuentes externas" del documento de decisiones):
  [ ] osm.py          hospitales, bomberos, policía, colegios y hoteles de Aruba (Overpass API, licencia ODbL)
  [ ] holidays_aw.py  festivos y Carnaval de Aruba (librería holidays, código 'AW')
  [ ] census.py       población por distrito (opcional)
  [ ] documentar licencia de cada fuente y % de registros que cruzan
"""
from src.utils.logger import get_logger

log = get_logger(__name__)


def run(conn, run_id: int) -> None:
    log.info("[run %s] Fuentes externas: pendiente de implementar", run_id)
