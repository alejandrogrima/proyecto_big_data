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
            summary = extract.run(conn, run_id, mode)   # A: API → raw
            external.run(conn, run_id)                  # C: fuentes externas → raw
            transform.run(conn, run_id)                 # B: raw → staging (+ quarantine)
            load.run(conn, run_id)                      # D: staging → dw
            quality.run(conn, run_id)                   # C: controles + informe
        except Exception as exc:
            conn.rollback()
            end_run(conn, run_id, status="failed", error=str(exc))
            log.exception("La ejecución %s ha fallado", run_id)
            raise
        # success: todo bien · partial: algún endpoint falló · failed: no se extrajo nada
        # (p. ej. sin VPN). En los dos últimos casos, la próxima incremental retoma
        # desde el watermark, así que basta con volver a ejecutar.
        status = summary["status"] if summary["status"] in ("success", "partial", "failed") else "partial"
        end_run(conn, run_id, status=status)
        log.info("Ejecución %s terminada: %s", run_id, status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pipeline de carga · Isla de Aruba")
    parser.add_argument("--mode", choices=["full", "incremental", "seed"], default="incremental")
    main(parser.parse_args().mode)
