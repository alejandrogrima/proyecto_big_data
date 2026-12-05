"""Tests de integración contra PostgreSQL (se omiten si no hay TEST_DATABASE_URL).

    TEST_DATABASE_URL=postgresql://aruba:<pass>@localhost:5432/postgres pytest tests/extract
"""
import csv
import json
import logging
import os
from datetime import timedelta

from src.extract.audit import audit
from src.extract.extractor import load_config
from src.extract.seed import run_seed
from src.extract.store import PostgresStore
from tests.extract.conftest import dt, expected_readings
from tests.extract.fake_api import STATIONS, readings

LOG = logging.getLogger("test")


def test_full_then_incremental_in_postgres(pg_conn, runner):
    store = PostgresStore(pg_conn)
    store.init_schema()
    store.init_schema()                                   # DDL idempotente
    s1 = runner(store, "2020-02-15T00:00:00Z", conn=pg_conn)
    assert s1["status"] == "success"
    s2 = runner(store, "2020-02-20T00:00:00Z", conn=pg_conn)
    assert s2["status"] == "success"

    n = store.query("""SELECT entity, sum(record_count) FROM raw.api_responses
                        WHERE endpoint = 'readings' GROUP BY 1 ORDER BY 1""")
    assert [(e, int(c)) for e, c in n] == [(s, expected_readings("2020-02-20T00:00:00Z")) for s in STATIONS]
    # ni un id de lectura repetido en raw
    dup = store.query("""SELECT count(*) - count(DISTINCT rec ->> 'id') FROM raw.api_responses r,
                         jsonb_array_elements(r.payload) rec WHERE endpoint = 'readings'""")[0][0]
    assert dup == 0
    wm = store.get_watermark("readings", STATIONS[0])
    assert wm == dt("2020-02-20T00:00:00Z")
    runs = store.query("SELECT status, requests > 0, records > 0 FROM meta.pipeline_runs ORDER BY started_at")
    assert [r[0] for r in runs] == ["success", "success"]
    per_ep = store.query("SELECT DISTINCT endpoint FROM meta.run_endpoints ORDER BY 1")
    assert {"events", "readings", "roads", "stations"} <= {r[0] for r in per_ep}
    assert audit(store, load_config(), LOG)


def test_seed_from_phase1_files_then_incremental(pg_conn, runner, tmp_path):
    store = PostgresStore(pg_conn)
    store.init_schema()
    seed_until = dt("2020-02-01T00:00:00Z")
    folder = tmp_path / "datos_aruba"
    folder.mkdir()
    (folder / "stations.json").write_text(json.dumps([{"id": s, "code": s.upper()} for s in STATIONS]))
    rows = [r for s in STATIONS for r in readings(s, dt("2019-12-31T00:00:00Z"),
                                                  seed_until - timedelta(seconds=1))]
    rows += rows[:5]                                       # filas repetidas, como en la Fase 1
    with open(folder / "readings.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (folder / "events.json").write_text(json.dumps([
        {"id": "ev0", "type": "accident", "started_at": "2020-01-01T00:00:00Z", "resolved_at": "2020-01-01T02:00:00Z"}]))

    run_id = "seed_test"
    store.start_run(run_id, "seed", {})
    stats = run_seed(store, run_id, str(folder), load_config(), LOG)
    assert stats.status == "success"
    assert store.get_watermark("readings", STATIONS[0]) == dt("2020-01-31T23:55:01Z")
    rec = store.query("""SELECT rec FROM raw.api_responses r, jsonb_array_elements(r.payload) rec
                          WHERE endpoint = 'readings' LIMIT 1""")[0][0]
    rec = rec if isinstance(rec, dict) else json.loads(rec)  # psycopg ya devuelve jsonb como dict
    assert rec["temperature_c"] == 28.0                    # numérico, como en la API

    s = runner(store, "2020-02-10T00:00:00Z", conn=pg_conn, endpoints=["readings"])
    assert s["status"] == "success"
    total = store.query("""SELECT entity, sum(record_count) FROM raw.api_responses
                            WHERE endpoint = 'readings' GROUP BY 1 ORDER BY 1""")
    assert [(e, int(c)) for e, c in total] == [(x, expected_readings("2020-02-10T00:00:00Z")) for x in STATIONS]
    assert audit(store, load_config(), LOG)
