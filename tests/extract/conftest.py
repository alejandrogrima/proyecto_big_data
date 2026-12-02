import copy
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.extract.extractor import load_config, run_extract
from src.extract.http_client import ApiClient
from tests.extract.fake_api import ORIGIN, start_server

UTC = timezone.utc


def dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def expected_readings(until):
    """Lecturas que debe haber en [ORIGIN, until) para una estación."""
    return int((dt(until) - ORIGIN) / timedelta(minutes=5))


@pytest.fixture
def api():
    srv, state, url = start_server()
    yield state, url
    srv.shutdown()


@pytest.fixture
def cfg(api):
    c = copy.deepcopy(load_config())
    c["api"]["default_base_url"] = api[1]
    c["api"]["pause_seconds"] = 0
    return c


@pytest.fixture
def runner(cfg, api, tmp_path, monkeypatch):
    monkeypatch.delenv("ARUBA_API_URL", raising=False)

    def _run(store, until, conn=None, **kw):
        log = logging.getLogger("test")
        client = ApiClient(cfg["api"]["default_base_url"], cfg["api"], log, sleep=lambda s: None)
        return run_extract(conn, cfg=cfg, client=client, store=store, until=until,
                           log_dir=str(tmp_path / "logs"), now=kw.pop("now", dt(until)), **kw)
    return _run


# ------------------------------------------------ integración con PostgreSQL
@pytest.fixture
def pg_conn():
    """Base de datos de pruebas vacía. Requiere TEST_DATABASE_URL (p. ej. la del docker compose)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL no definida: se omiten los tests de integración")
    psycopg = pytest.importorskip("psycopg")
    admin = psycopg.connect(url, autocommit=True)
    name = f"aruba_test_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE DATABASE {name}")
    conn = psycopg.connect(_with_db(url, name))
    try:
        yield conn
    finally:
        conn.close()
        admin.execute(f"DROP DATABASE {name}")
        admin.close()


def _with_db(url, name):
    if "://" in url:
        base, _, _ = url.rpartition("/")
        return f"{base}/{name}"
    parts = [kv for kv in url.split() if not kv.startswith("dbname=")]
    return " ".join(parts + [f"dbname={name}"])
