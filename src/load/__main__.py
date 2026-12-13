"""Lanza solo la carga al dw (después de extract y transform):  python -m src.load --mode incremental"""
import argparse

from src.load.run import run
from src.utils.db import apply_ddl, get_conn
from src.utils.runs import end_run, start_run

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Carga staging → dw")
    parser.add_argument("--mode", choices=["full", "incremental", "seed"], default="incremental")
    mode = parser.parse_args().mode
    with get_conn() as conn:
        apply_ddl(conn)
        run_id = start_run(conn, mode)
        result = run(conn, run_id)
        end_run(conn, run_id, status=result["status"], error=result.get("error"))
        raise SystemExit(0 if result["status"] == "success" else 2)
