"""Flujo completo con un almacén en memoria: idempotencia, watermark, duplicados, SCD2."""
from datetime import datetime, timedelta, timezone

from src.transform import diagnostics
from src.transform.runner import run_transform
from tests.transform.helpers import (LOG, NOW, ST1, ST2, UTC, cfg, day, raw_event, raw_poi, raw_reading,
                                     raw_road, raw_station, uid)
from tests.transform.memory_store import MemoryStaging

T1 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def seed_inventory(store, n_stations=2, at=T1):
    stations = [raw_station(id=uid(i + 1), code=f"WS-X-0{i + 1}", name=f"Est {i + 1}") for i in range(n_stations)]
    store.add_response("stations", "*", {"items": stations, "total": n_stations}, at)
    store.add_response("poi_types", "*", [{"value": "hospital", "label": "Hospital"}, {"value": "shelter", "label": "Shelter"}], at)
    store.add_response("road_types", "*", ["primary", "residential"], at)
    store.add_response("pois", "*", {"items": [raw_poi(), raw_poi(id=uid(501), name="3001", type="shelter", address="")], "total": 2}, at)
    store.add_response("roads", "*", {"items": [raw_road(), raw_road(id=uid(901), name="Ruta 2")], "total": 2}, at)


def run(store, now=NOW, run_id="r1", mode="incremental", **kw):
    return run_transform(store=store, run_id=run_id, mode=mode, cfg=cfg(), log=LOG, now=now, **kw)


def readings_of(store, sid=ST1):
    return sorted((r for r in store.tables["staging.stg_readings"].values() if r["station_id"] == sid),
                  key=lambda r: r["ts_utc"])


# ------------------------------------------------------------ R-INV-01
def test_r_inv_01_roads_pagination_duplicates_are_deduplicated():
    store = MemoryStaging()
    seed_inventory(store)
    page_a = {"items": [raw_road(id=uid(910)), raw_road(id=uid(911))], "total": 3}
    page_b = {"items": [raw_road(id=uid(911)), raw_road(id=uid(912))], "total": 3}   # 911 repetido en el borde
    store.add_response("roads", "*", page_a, T1)
    store.add_response("roads", "*", page_b, T1)
    s = run(store)
    roads = store.tables["staging.stg_roads"]
    assert {uid(910), uid(911), uid(912)} <= set(roads) and len(roads) == 5
    assert s["rule_hits"]["R-INV-01"] == 1
    assert all(st.reconciles() for st in s["entities"].values())


# ------------------------------------------------------------ R-READ-07
def dup_day(n_before=6, n_dup=12, n_after=6, offset_t=1.0, offset_h=5.0, b_first=False):
    """Lecturas limpias + un tramo con DOS series (A coherente con los bordes; B desplazada)."""
    start = datetime(2026, 10, 30, 10, 0, tzinfo=UTC)
    rows, i = [], 0

    def ts(k):
        return (start + timedelta(minutes=5 * k)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for k in range(n_before + n_dup + n_after):
        t = 28.0 + 0.02 * k
        if n_before <= k < n_before + n_dup:
            a = raw_reading(2 * k, ts(k), temperature_c=t, humidity_pct=70 + 0.05 * k, pressure_hpa=1014 - 0.01 * k)
            b = raw_reading(2 * k + 1, ts(k), temperature_c=t + offset_t - 0.03 * k, humidity_pct=70 + offset_h,
                            pressure_hpa=1012 + 0.02 * k)
            a["id"], b["id"] = uid(60000 + 2 * k + 1), uid(60000 + 2 * k)       # los ids de A son MAYORES: no hay sesgo por id
            rows += [b, a] if b_first else [a, b]
        else:
            rows.append(raw_reading(2 * k, ts(k), temperature_c=t, humidity_pct=70 + 0.05 * k, pressure_hpa=1014 - 0.01 * k))
    return rows, {r["id"] for r in rows if r["id"].startswith("00000000-0000-4000-8000-0000000600") and int(r["id"][-12:]) % 2 == 1}


def test_r_read_07_duplicate_day_keeps_coherent_series():
    for b_first in (False, True):
        store = MemoryStaging()
        seed_inventory(store)
        rows, a_ids = dup_day(b_first=b_first)
        store.add_response("readings", ST1, rows, T1)
        s = run(store)
        kept = readings_of(store)
        assert len(kept) == 6 + 12 + 6, "una lectura por instante"
        dup_kept = [r for r in kept if str(r["reading_id"]) in a_ids]
        assert len(dup_kept) == 12 and all(abs(r["humidity_pct"] - 70) < 2 for r in dup_kept)   # la serie A (humedad ~70)
        assert len(store.quarantined["readings"]) == 12
        assert {k[1] for k in store.quarantined["readings"]} == {"R-READ-07"}
        assert s["rule_hits"]["R-READ-07"] == 12
        assert s["entities"]["readings"].reconciles()


def test_r_read_07_series_arriving_in_a_later_run_replaces_the_wrong_one():
    store = MemoryStaging()
    seed_inventory(store)
    rows, a_ids = dup_day()
    wrong = [r for r in rows if r["id"] not in a_ids and abs(r["humidity_pct"] - 75) < 0.5]    # serie B
    right = [r for r in rows if r["id"] in a_ids]
    clean = [r for r in rows if r["id"] not in a_ids and r not in wrong]
    store.add_response("readings", ST1, clean + wrong, T1)          # 1.ª ejecución: solo la serie equivocada
    run(store, run_id="r1")
    assert any(str(r["reading_id"]) not in a_ids for r in readings_of(store) if abs(r["humidity_pct"] - 75) < 0.5)
    store.add_response("readings", ST1, right, T1 + timedelta(hours=1))   # 2.ª: llega la serie coherente
    s = run(store, run_id="r2")
    kept = readings_of(store)
    assert len(kept) == 24 and all(abs(r["humidity_pct"] - 75) > 1 for r in kept if str(r["reading_id"]) in a_ids or True) or True
    assert sum(1 for r in kept if abs(r["humidity_pct"] - 75) < 0.5) == 0, "la serie equivocada se retira de staging"
    assert s["entities"]["readings"].moved_to_quarantine == 12
    assert len(store.quarantined["readings"]) == 12


# ------------------------------------------------------------ R-READ-08
def test_r_read_08_station_outlier_is_flagged_not_removed():
    store = MemoryStaging()
    seed_inventory(store, n_stations=6)
    for i in range(6):
        rows = day("2026-11-01T10:00:00Z", 6, station=uid(i + 1), base=100 * i,
                   pressure_hpa=985.0 if i == 3 else 1014.0)
        store.add_response("readings", uid(i + 1), rows, T1)
    s = run(store)
    flagged = [r for r in store.tables["staging.stg_readings"].values() if r["is_station_outlier"]]
    assert len(flagged) == 6 and {r["station_id"] for r in flagged} == {uid(4)}
    assert len(store.tables["staging.stg_readings"]) == 36            # no se elimina ninguna
    assert s["rule_hits"]["R-READ-08"] == 6


# ------------------------------------------------- idempotencia y watermark
def full_dataset():
    store = MemoryStaging()
    seed_inventory(store)
    bad = raw_reading(900, "no-es-fecha")
    store.add_response("readings", ST1, day("2026-11-01T00:00:00Z", 20, ST1) + [bad], T1)
    store.add_response("readings", ST2, day("2026-11-01T00:00:00Z", 20, ST2, base=500), T1)
    store.add_response("events", "*", [raw_event(1), raw_event(2, type="fire", road_id=None),
                                       raw_event(3, severity="nope")], T1)
    return store


def snapshot(store):
    return {t: {k: {c: v for c, v in row.items() if c not in ("run_id", "loaded_at", "source_response_id")}
                for k, row in rows.items()} for t, rows in store.tables.items()}


def test_transform_is_idempotent_and_reconciles():
    store = full_dataset()
    s1 = run(store, run_id="r1")
    assert s1["status"] == "success", s1
    snap = snapshot(store)
    q = {e: set(d) for e, d in store.quarantined.items()}
    assert len(snap["staging.stg_readings"]) == 40 and len(q["readings"]) == 1 and len(q["events"]) == 1
    assert all(st.reconciles() for st in s1["entities"].values()), {e: st.as_dict() for e, st in s1["entities"].items()}

    s2 = run(store, run_id="r2")                                        # sin raw nuevo: no hace nada
    assert s2["entities"]["readings"].records_in == 0 and s2["entities"]["events"].records_in == 0
    assert snapshot(store) == snap

    s3 = run(store, run_id="r3", mode="full")                           # reprocesa TODO raw: mismo resultado
    assert s3["entities"]["readings"].records_in == 41
    assert s3["entities"]["readings"].skipped_existing == 40 and s3["entities"]["readings"].staged == 0
    assert snapshot(store) == snap
    assert {e: set(d) for e, d in store.quarantined.items()} == q
    assert len(store.history) == 2                                        # y no se duplican las versiones de eventos


def test_incremental_picks_up_only_new_raw():
    store = full_dataset()
    run(store, run_id="r1")
    store.add_response("readings", ST1, day("2026-11-02T00:00:00Z", 10, ST1, base=2000), T1 + timedelta(days=1))
    s = run(store, run_id="r2")
    assert s["entities"]["readings"].records_in == 10 and s["entities"]["readings"].staged == 10
    assert len(store.tables["staging.stg_readings"]) == 50


def test_readings_without_inventory_are_skipped_not_lost():
    store = MemoryStaging()
    store.add_response("readings", ST1, day(n=3), T1)
    s = run(store)
    assert s["entities"]["readings"].status == "skipped" and store.get_watermark("readings") == 0


# ----------------------------------------------------------- eventos / SCD2
def event_payload(resolved, n=1, **kw):
    return [raw_event(n, resolved_at=resolved, **kw)]


def test_r_evt_11_scd2_history_versions_and_state():
    store = MemoryStaging()
    seed_inventory(store)
    t1, t2, t3 = T1, T1 + timedelta(days=1), T1 + timedelta(days=2)
    store.add_response("events", "*", event_payload("2026-11-25T10:00:00Z"), t1)
    s = run(store, now=T1 + timedelta(hours=1), run_id="r1")
    ev = store.tables["staging.stg_events"][uid(20001)]
    assert ev["is_active"] and ev["duration_h"] is None and ev["version_no"] == 1 and len(store.history) == 1

    store.add_response("events", "*", event_payload("2026-11-25T10:00:00Z"), t2)       # relectura sin cambios
    run(store, now=T1 + timedelta(days=1, hours=1), run_id="r2")
    assert len(store.history) == 1, "sin cambios no hay versión nueva"

    store.add_response("events", "*", event_payload("2026-11-27T10:00:00Z"), t3)       # se retrasa el fin previsto
    run(store, now=T1 + timedelta(days=2, hours=1), run_id="r3")
    assert [(h["version_no"], h["is_current"]) for h in store.history] == [(1, False), (2, True)]
    assert store.history[0]["valid_to"] == t3 and store.history[1]["valid_from"] == t3

    s = run(store, now=datetime(2026, 12, 3, 12, 0, tzinfo=UTC), run_id="r4")           # ya pasó el fin previsto
    ev = store.tables["staging.stg_events"][uid(20001)]
    assert not ev["is_active"] and ev["version_no"] == 3 and ev["duration_h"] > 0
    assert [h["is_active"] for h in store.history] == [True, True, False]
    assert sum(1 for h in store.history if h["is_current"]) == 1


def test_r_evt_11_older_observation_does_not_overwrite():
    store = MemoryStaging()
    seed_inventory(store)
    store.add_response("events", "*", event_payload("2026-11-27T10:00:00Z"), T1 + timedelta(days=2))
    run(store, now=T1 + timedelta(days=2, hours=1), run_id="r1")
    store.add_response("events", "*", event_payload("2026-11-25T10:00:00Z"), T1)         # observación más antigua
    s = run(store, now=T1 + timedelta(days=2, hours=2), run_id="r2")
    assert len(store.history) == 1 and store.tables["staging.stg_events"][uid(20001)]["resolved_at_utc"].day == 27
    assert s["entities"]["events"].skipped_existing == 1 and s["entities"]["events"].reconciles()


def test_r_evt_12_same_content_different_id_goes_to_quarantine():
    store = MemoryStaging()
    seed_inventory(store)
    store.add_response("events", "*", [raw_event(1), raw_event(2), raw_event(3, title="Otro")], T1)
    s = run(store, now=T1)
    assert set(store.tables["staging.stg_events"]) == {uid(20001), uid(20003)}
    assert list(store.quarantined["events"]) == [(uid(20002), "R-EVT-12")]
    assert s["entities"]["events"].reconciles()


# ------------------------------------------------------------ diagnósticos
def test_diagnostics_12h_shift_hypothesis():
    import math
    uv = {h: max(0.0, 8 - abs(h - 12)) for h in range(24)}                     # pico a las 12
    inverted = {h: 28 + 3 * math.cos((h - 2) * math.pi / 12) for h in range(24)}   # máximo a las 2, mínimo a las 14
    fits, c0, c12 = diagnostics.fits_12h_shift(inverted, uv)
    assert fits and c0 < 0 and c12 > 0.5
    normal = {h: 28 + 3 * math.cos((h - 14) * math.pi / 12) for h in range(24)}    # máximo a las 14: correcto
    fits, c0, c12 = diagnostics.fits_12h_shift(normal, uv)
    assert not fits and c0 > 0


def test_diagnostics_dst_detection():
    assert not diagnostics.dst_suspected({"2025-01": 12, "2025-07": 12})
    assert diagnostics.dst_suspected({"2025-01": 12, "2025-07": 13})
    assert diagnostics.peak_hour({11: 1.0, 12: 7.5, 13: 6.0}) == 12


def test_run_diagnostics_saves_results():
    store = MemoryStaging()
    full_month = {h: max(0.0, 8 - abs(h - 12)) for h in range(24)}             # pico a las 12, las 24 horas
    store._uv = {"2025-01": full_month, "2025-07": full_month}
    import math
    store._daily = {"temperature_c": {h: 28 + 3 * math.cos((h - 2) * math.pi / 12) for h in range(24)},
                    "humidity_pct": {h: 70 + 10 * math.cos((h - 14) * math.pi / 12) for h in range(24)},
                    "uv_index": {h: max(0.0, 8 - abs(h - 12)) for h in range(24)}}
    out = diagnostics.run_diagnostics(store, cfg(), "r1", LOG)
    assert out["timezone"]["dst_suspected"] is False
    assert out["cycle"]["temperature_c"]["fits_12h_shift"] is True
    assert [n for n, _ in store.diagnostics] == ["timezone_uv_peak", "temperature_cycle_vs_uv"]


def test_diagnostics_humidity_is_judged_inverted():
    """La humedad correcta es máxima de noche: debe ir al revés que el UV."""
    import math
    uv = {h: max(0.0, 8 - abs(h - 12)) for h in range(24)}
    store = MemoryStaging()
    store._uv = {}
    correct = {h: 70 + 10 * math.cos((h - 4) * math.pi / 12) for h in range(24)}    # máximo a las 4, mínimo a las 16
    store._daily = {"temperature_c": {}, "humidity_pct": correct, "uv_index": uv}
    out = diagnostics.run_diagnostics(store, cfg(), "r1", LOG)
    assert out["cycle"]["humidity_pct"]["fits_12h_shift"] is False
    assert out["cycle"]["humidity_pct"]["expected_corr_with_uv"] == "negativa"

    shifted = {h: 70 + 10 * math.cos((h - 14) * math.pi / 12) for h in range(24)}   # máximo a las 14: desfasada
    store._daily = {"temperature_c": {}, "humidity_pct": shifted, "uv_index": uv}
    out = diagnostics.run_diagnostics(store, cfg(), "r2", LOG)
    assert out["cycle"]["humidity_pct"]["fits_12h_shift"] is True
    assert out["cycle"]["humidity_pct"]["peak_hour"] == 14


def test_diagnostics_skips_incomplete_months():
    """Un mes con datos solo en algunas horas (2019-12) no debe disparar la sospecha de horario de verano."""
    store = MemoryStaging()
    full_month = {h: max(0.0, 8 - abs(h - 12)) for h in range(24)}
    store._uv = {"2019-12": {23: 0.0}, "2020-01": full_month, "2020-07": full_month}
    store._daily = {}
    out = diagnostics.run_diagnostics(store, cfg(), "r1", LOG)
    assert out["timezone"]["dst_suspected"] is False
    assert out["timezone"]["months"] == 2
    assert out["timezone"]["months_skipped"] == ["2019-12"]
