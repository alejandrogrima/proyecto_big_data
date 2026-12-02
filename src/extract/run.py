"""EXTRACCIÓN (responsable: A) — API del cliente → esquema raw.

Entrada:  la API (VPN conectada) o, en modo "seed", los ficheros de la Fase 1 (SEED_DIR).
Salida:   raw.* con la respuesta JSON original + endpoint, parámetros, fecha de extracción y run_id.

Pendiente (ver apartado "Extracción" del documento de decisiones):
  [ ] client.py     peticiones con timeout, reintentos con espera exponencial (429/5xx) y pausa de 0,1 s
  [ ] windows.py    ventanas semiabiertas [desde, hasta): 3 días lecturas, 7 días eventos; partir si llega a 1.000
  [ ] watermark.py  leer/actualizar meta.watermarks (sustituye a estado.json)
  [ ] recorridos    inventario completo + lecturas por estación + eventos (releyendo la última semana)
  [ ] modo seed     cargar raw desde los ficheros ya descargados en la Fase 1
  [ ] log           registros extraídos y errores por endpoint
Punto de partida: descarga_incremental.py de la Fase 1.
"""
from src.utils.logger import get_logger

log = get_logger(__name__)


def run(conn, run_id: int, mode: str) -> None:
    log.info("[run %s] Extracción (%s): pendiente de implementar", run_id, mode)
