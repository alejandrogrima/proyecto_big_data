"""Tests unitarios de la extracción (sin base de datos: MemoryStore + API falsa)."""
import logging
from datetime import timedelta

import pytest

from src.extract.audit import audit
from src.extract.extractor import load_config
from src.extract.http_client import ApiClient, ApiError
from src.extract.windows import Window, build_windows, find_gaps_and_overlaps
from tests.extract.conftest import dt, expected_readings
from tests.extract.fake_api import N_ROADS, STATIONS, events
from tests.extract.memory_store import MemoryStore

LOG = logging.getLogger("test")


# ------------------------------------------------------------------ ventanas
def test_windows_cover_period_without_gaps_or_overlaps():
    ws = build_windows(dt("2020-01-01T00:00:00Z"), dt("2020-03-05T07:00:00Z"), timedelta(days=30))
    assert ws[0].start == dt("2020-01-01T00:00:00Z") and ws[-1].end == dt("2020-03-05T07:00:00Z")
    assert all(a.end == b.start for a, b in zip(ws, ws[1:]))
    assert find_gaps_and_overlaps(ws, ws[0].start, ws[-1].end) == ([], [])


def test_request_end_is_one_second_before_exclusive_end():
    w = Window(dt("2020-01-01T00:00:00Z"), dt("2020-01-02T00:00:00Z"))
    assert w.request_end == dt("2020-01-01T23:59:59Z")


def test_split_is_contiguous():
    a, b = Window(dt("2020-01-01T00:00:00Z"), dt("2020-01-01T00:00:07Z")).split()
    assert a.end == b.start and a.duration + b.duration == timedelta(seconds=7)


def test_gap_and_overlap_detection():
    ws = [Window(dt("2020-01-01T00:00:00Z"), dt("2020-01-02T00:00:00Z")),
          Window(dt("2020-01-03T00:00:00Z"), dt("2020-01-04T00:00:00Z")),
          Window(dt("2020-01-03T12:00:00Z"), dt("2020-01-05T00:00:00Z"))]
    gaps, overlaps = find_gaps_and_overlaps(ws)
    assert len(gaps) == 1 and len(overlaps) == 1


# ------------------------------------------------------------ cliente HTTP
def test_backoff_1_2_4_8_16_then_gives_up(cfg, api):
    state, url = api
    state.fail_every = 1  # todo 503
    sleeps = []
    c = ApiClient(url, dict(cfg["api"], pause_seconds=0), LOG, sleep=sleeps.append)
    with pytest.raises(ApiError) as e:
        c.get("/stations")
    assert sleeps == [1, 2, 4, 8, 16] and e.value.attempts == 6


def test_non_retryable_status_fails_fast(cfg, api):
    sleeps = []
    c = ApiClient(api[1], dict(cfg["api"], pause_seconds=0), LOG, sleep=sleeps.append)
    with pytest.raises(ApiError) as e:
        c.get("/export/stats")
    assert e.value.status == 401 and e.value.attempts == 1 and sleeps == []


def test_pause_between_requests(cfg, api):
    api[0].fail_every = 0
    sleeps = []
    c = ApiClient(api[1], cfg["api"] | {"pause_seconds": 0.1}, LOG, sleep=sleeps.append)
    c.get("/stations")
    c.get("/stations")
    assert sleeps == [0.1, 0.1]


# --------------------------------------------------------------- extremo a extremo
UNTIL_1 = "2020-03-15T00:00:00Z"
UNTIL_2 = "2020-03-20T00:00:00Z"


def test_full_load_is_complete_despite_api_defects(runner):
    store = MemoryStore()
    s = runner(store, UNTIL_1)
    assert s["status"] == "success" and s["retries"] > 0            # hubo 503 y se reintentó
    for sid in STATIONS:
        assert len(store.records("readings", sid)) == expected_readings(UNTIL_1)
    assert len(store.records("events")) == len(events(dt("2019-12-31T00:00:00Z"),
                                                       dt(UNTIL_1) - timedelta(seconds=1), None))
    roads = s["detail"]["roads|*"]
    assert roads["unique_ids"] == N_ROADS == roads["expected_total"]  # paginación corregida
    assert audit(store, load_config(), LOG)                          # sin huecos ni solapes


def test_no_record_is_fetched_twice_within_a_run(runner):
    store = MemoryStore()
    runner(store, UNTIL_1)
    total = sum(r["record_count"] for r in store.responses if r["endpoint"] == "readings")
    assert total == len(store.records("readings"))                  # extremos inclusivos bien tratados


def test_silent_cap_splits_windows_and_loses_nothing(runner, cfg):
    cfg["timeseries"]["readings"]["limit"] = 1000                    # como pensaba la Fase 1
    store = MemoryStore()
    s = runner(store, UNTIL_1, endpoints=["stations", "readings"])
    assert sum(v["windows_split"] for k, v in s["detail"].items() if k.startswith("readings")) > 0
    for sid in STATIONS:
        assert len(store.records("readings", sid)) == expected_readings(UNTIL_1)


def test_incremental_only_brings_new_data_and_is_idempotent(runner, cfg):
    store = MemoryStore()
    runner(store, UNTIL_1)
    s2 = runner(store, UNTIL_2, endpoints=["readings", "events"])
    r2 = sum(v["records"] for k, v in s2["detail"].items() if k.startswith("readings"))
    assert r2 == len(STATIONS) * int(timedelta(days=5) / timedelta(minutes=5))
    ev = s2["detail"]["events|*"]
    assert ev["watermark_before"] == UNTIL_1                         # relee 7 días antes del watermark
    n_readings = sum(r["endpoint"] == "readings" for r in store.responses)
    n_events = len(store.records("events"))
    s3 = runner(store, UNTIL_2, endpoints=["readings", "events"])
    assert all(v["status"] == "up_to_date" for k, v in s3["detail"].items() if k.startswith("readings"))
    assert sum(r["endpoint"] == "readings" for r in store.responses) == n_readings  # nada nuevo
    assert len(store.records("events")) == n_events                 # la relectura no duplica eventos
    for sid in STATIONS:
        assert len(store.records("readings", sid)) == expected_readings(UNTIL_2)


def test_failure_keeps_watermark_and_next_run_resumes(runner, api, cfg):
    state, _ = api
    cfg["timeseries"]["events"]["window_days"] = 20
    state.events_down_from = dt("2020-02-01T00:00:00Z")
    s1 = runner(store := MemoryStore(), UNTIL_1, endpoints=["events"])
    assert s1["status"] == "failed"
    assert s1["detail"]["events|*"]["watermark_after"] == "2020-02-09T00:00:00Z"
    assert store.errors                                              # error registrado en meta.run_errors
    state.events_down_from = None
    s2 = runner(store, UNTIL_1, endpoints=["events"])
    assert s2["status"] == "success"
    assert len(store.records("events")) == len(events(dt("2019-12-31T00:00:00Z"),
                                                       dt(UNTIL_1) - timedelta(seconds=1), None))


def test_active_events_get_their_detail(runner):
    store = MemoryStore()
    # 'ahora' 30 min antes del fin: los eventos de las últimas 2 h siguen activos
    s = runner(store, UNTIL_1, endpoints=["events"], now=dt(UNTIL_1) - timedelta(minutes=30))
    assert s["detail"]["event_detail|*"]["records"] >= 1
    assert any(r["endpoint"] == "event_detail" for r in store.responses)


def test_dry_run_does_not_call_the_series(runner, api):
    state, _ = api
    store = MemoryStore()
    runner(store, UNTIL_1, endpoints=["stations"])
    before = state.requests
    runner(store, UNTIL_1, endpoints=["readings", "events"], dry_run=True)
    assert state.requests == before
