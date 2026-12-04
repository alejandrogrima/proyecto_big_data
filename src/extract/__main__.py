"""CLI de la extracción.

    python -m src.extract --init-db                     # crea los esquemas meta y raw
    python -m src.extract --seed datos_aruba            # llena raw con los datos de la Fase 1
    python -m src.extract                               # incremental (por defecto)
    python -m src.extract --mode full                   # completa desde history_start
    python -m src.extract -e events --since 2026-10-30T00:00:00Z --until 2026-11-02T00:00:00Z
    python -m src.extract --dry-run                     # planifica sin llamar a la API
    python -m src.extract --audit                       # huecos y solapes en raw
    python -m src.extract --reset-watermark events

Códigos de salida: 0 = éxito, 1 = parcial (algún endpoint falló), 2 = fallo o auditoría con problemas.
"""
import argparse
import os
import sys

from .audit import audit
from .extractor import ALL_ENDPOINTS, ROOT, load_config, load_dotenv, run_extract
from .runlog import close_logging, new_run_id, setup_logging
from .seed import run_seed
from .store import PostgresStore, connect


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m src.extract",
                                description="Extracción API Aruba -> raw (PostgreSQL)")
    p.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    p.add_argument("-e", "--endpoints", nargs="+", choices=ALL_ENDPOINTS)
    p.add_argument("--since", help="Fuerza el inicio (ISO-8601) para una recarga puntual")
    p.add_argument("--until", help="Fuerza el fin (ISO-8601); por defecto, ahora - 10 min")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--seed", metavar="CARPETA", help="Llena raw con los ficheros de la Fase 1")
    p.add_argument("--init-db", action="store_true", help="Crea los esquemas meta y raw")
    p.add_argument("--audit", action="store_true")
    p.add_argument("--reset-watermark", nargs="+", metavar="ENDPOINT[:ENTIDAD]")
    p.add_argument("-c", "--config")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    load_dotenv()
    cfg = load_config(a.config)
    conn = connect()
    store = PostgresStore(conn)
    try:
        # Las tablas se crean siempre (el DDL es idempotente), igual que hace main.py.
        store.init_schema()
        if a.init_db:
            print("Esquemas meta y raw listos")
            return 0
        if a.reset_watermark:
            for item in a.reset_watermark:
                ep, _, ent = item.partition(":")
                store.reset_watermark(ep, ent or None)
                print(f"Watermark borrado: {item}")
            return 0
        if a.audit:
            log = setup_logging("audit_" + new_run_id(), os.path.join(ROOT, "logs"), a.verbose)
            try:
                return 0 if audit(store, cfg, log) else 2
            finally:
                close_logging(log)
        if a.seed:
            run_id = new_run_id()
            log = setup_logging(run_id, os.path.join(ROOT, "logs"), a.verbose)
            store.start_run(run_id, "seed", {"folder": a.seed})
            try:
                stats = run_seed(store, run_id, a.seed, cfg, log)
                for (ep, ent), st in stats.items.items():
                    store.save_run_endpoint(run_id, ep, ent, st)
                store.finish_run(run_id, stats.status, 0, 0, stats.records, stats.errors, None)
                log.info("Seed %s terminado: %d registros", run_id, stats.records)
                return 0
            except Exception as exc:
                conn.rollback()
                store.finish_run(run_id, "failed", 0, 0, 0, 1, str(exc)[:2000])
                log.error("Seed fallido: %s", exc)
                return 2
            finally:
                close_logging(log)

        summary = run_extract(conn, a.mode, a.endpoints, a.since, a.until, a.dry_run, cfg,
                              verbose=a.verbose)
        return {"success": 0, "partial": 1}.get(summary["status"], 2)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
