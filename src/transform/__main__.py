"""CLI de la transformación.

    python -m src.transform --init-db                 # crea staging, quarantine y las tablas meta
    python -m src.transform                           # incremental (por defecto)
    python -m src.transform --mode full               # reprocesa todo raw (idempotente)
    python -m src.transform -e events                 # solo algunas entidades
    python -m src.transform --diagnose                # zona horaria y ciclo diario sobre staging
    python -m src.transform --export-traceability     # escribe docs/trazabilidad.md desde el código

Códigos de salida: 0 = éxito, 1 = parcial, 2 = fallo.
"""
import argparse
import os
import sys

from .catalog import traceability_markdown
from .config import ROOT, load_config
from .runner import ALL_ENTITIES, run_transform


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m src.transform",
                                description="Transformación raw -> staging (PostgreSQL)")
    p.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    p.add_argument("-e", "--entities", nargs="+", choices=ALL_ENTITIES)
    p.add_argument("--run-id")
    p.add_argument("--init-db", action="store_true")
    p.add_argument("--diagnose", action="store_true")
    p.add_argument("--export-traceability", action="store_true")
    p.add_argument("-c", "--config")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    if a.export_traceability:
        path = os.path.join(ROOT, "docs", "trazabilidad.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(traceability_markdown())
        print(f"Escrito {path}")
        return 0

    from src.extract.extractor import load_dotenv
    from src.extract.runlog import close_logging, new_run_id, setup_logging
    from src.extract.store import connect
    from .store import StagingStore

    load_dotenv()
    conn = connect()
    try:
        # Las tablas se crean siempre (el DDL es idempotente), igual que hace main.py:
        # así la transformación se puede lanzar sola aunque nunca se haya ejecutado main.py.
        StagingStore(conn).init_schema()
        if a.init_db:
            print("Esquemas staging y quarantine y tablas meta de transformación listos")
            return 0
        run_id = a.run_id or new_run_id()
        log = setup_logging("transform_" + run_id, os.path.join(ROOT, "logs"), a.verbose)
        try:
            summary = run_transform(conn, run_id, a.mode, a.entities, load_config(a.config), log=log,
                                    diagnose=a.diagnose)
        finally:
            close_logging(log)
        for ent, st in summary["entities"].items():
            print(f"{ent:10s} {st.status:8s} in={st.records_in} staged={st.staged} "
                  f"ya_estaban={st.skipped_existing} cuarentena={st.quarantined}")
        print(f"Transformación {summary['status']} en {summary['seconds']} s")
        return {"success": 0, "partial": 1}.get(summary["status"], 2)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
