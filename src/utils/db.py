"""Conexión a PostgreSQL y aplicación de los scripts DDL."""
from pathlib import Path

import psycopg

from src.utils.config import ROOT, settings
from src.utils.logger import get_logger

log = get_logger(__name__)
DDL_DIR = ROOT / "sql" / "ddl"


def get_conn() -> psycopg.Connection:
    """Abre una conexión a la base de datos con los datos del .env."""
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
    )


def apply_ddl(conn: psycopg.Connection, ddl_dir: Path = DDL_DIR) -> None:
    """Ejecuta todos los .sql de sql/ddl/ en orden alfabético (01_, 02_, ...).

    Los scripts deben ser idempotentes (CREATE ... IF NOT EXISTS), porque se
    ejecutan al arrancar cada ejecución del pipeline.
    """
    for path in sorted(ddl_dir.glob("*.sql")):
        log.info("Aplicando DDL %s", path.name)
        conn.execute(path.read_text(encoding="utf-8"))
    conn.commit()
