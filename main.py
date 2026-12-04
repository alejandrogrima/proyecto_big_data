"""Punto de entrada del pipeline. Ejecuta todos los pasos en orden.

Uso:
    python main.py --mode full          # carga completa desde la API
    python main.py --mode incremental   # solo lo nuevo desde la última carga (watermark)
    python main.py --mode seed          # carga inicial desde los ficheros de la Fase 1, sin llamar a la API
"""
import argparse

from src.extract import run as extract
from src.external import run as external
from src.load import run as load
from src.quality import run as quality
from src.transform import run as transform
from src.utils.db import apply_ddl, get_conn
from src.utils.logger import get_logger
from src.utils.runs import end_run, start_run

log = get_logger("main")


def main(mode: str) -> None:
    with get_conn() as conn:
        apply_ddl(conn)                     # crea las tablas que falten
        run_id = start_run(conn, mode)      # número de lote de esta ejecución
        log.info("Inicio de la ejecución %s (modo %s)", run_id, mode)
        try:
            results = {
                "extract": extract.run(conn, run_id, mode),      # A: API → raw
                "external": external.run(conn, run_id),          # C: fuentes externas → raw
                "transform": transform.run(conn, run_id, mode),  # B: raw → staging (+ quarantine)
                "load": load.run(conn, run_id),                  # D: staging → dw
                "quality": quality.run(conn, run_id),            # C: controles + informe
            }
        except Exception as exc:
            conn.rollback()
            end_run(conn, run_id, status="failed", error=str(exc))
            log.exception("La ejecución %s ha fallado", run_id)
            raise
        # El estado de la ejecución es el peor de los bloques:
        # success: todo bien · partial: algo falló a medias · failed: un bloque no pudo hacer nada
        # (p. ej. la extracción sin VPN). Cada bloque tiene su watermark, así que basta con
        # volver a ejecutar: retoma donde se quedó.
        status = _worst_status(results)
        end_run(conn, run_id, status=status)
        log.info("Ejecución %s terminada: %s (%s)", run_id, status,
                 ", ".join(f"{b}={_status_of(r)}" for b, r in results.items() if r))


RANK = {"success": 0, "partial": 1, "failed": 2}


def _status_of(result) -> str:
    """Estado que devuelve un bloque. Los bloques que aún no devuelven nada cuentan como success."""
    status = (result or {}).get("status", "success")
    return status if status in RANK else "partial"


def _worst_status(results: dict) -> str:
    return max((_status_of(r) for r in results.values()), key=RANK.get)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline de carga · Isla de Aruba")
    parser.add_argument("--mode", choices=["full", "incremental", "seed"], default="incremental")
    main(parser.parse_args().mode)
