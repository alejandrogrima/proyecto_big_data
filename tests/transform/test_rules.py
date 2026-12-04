"""Un test (o más) por regla; el nombre empieza por test_<rule_id> (lo comprueba test_catalog)."""
from datetime import timedelta

from src.transform.rules import (EVENT_RULES, POI_RULES, READING_RULES, ROAD_RULES, STATION_RULES,
                                      to_lonlat)
from tests.transform.helpers import (NOW, ST1, UTC, ctx, passes, raw_event, raw_poi, raw_reading, raw_road,
                                     raw_station, rejected, uid)


# ------------------------------------------------------------- estaciones
def test_r_sta_01_required_fields():
    assert rejected(STATION_RULES, raw_station()) is None
    assert rejected(STATION_RULES, raw_station(id=None)) == "R-STA-01"
    assert rejected(STATION_RULES, raw_station(id="no-uuid")) == "R-STA-01"
    assert rejected(STATION_RULES, raw_station(code="")) == "R-STA-01"
    assert rejected(STATION_RULES, raw_station(is_active="quizá")) == "R-STA-01"
    assert rejected(STATION_RULES, raw_station(latitude=None)) == "R-STA-01"


def test_r_sta_02_coordinates_inside_aruba():
    assert rejected(STATION_RULES, raw_station(latitude=40.0, longitude=-3.7)) == "R-STA-02"
    row = passes(STATION_RULES, raw_station())
    assert row["geom"] == "SRID=4326;POINT(-70.0 12.55)"          # PostGIS: (lon lat)


# ------------------------------------------------------------------- POIs
def test_r_poi_01_required_fields():
    assert rejected(POI_RULES, raw_poi(name=None)) == "R-POI-01"
    assert rejected(POI_RULES, raw_poi(type="")) == "R-POI-01"
    assert rejected(POI_RULES, raw_poi(id="x")) == "R-POI-01"


def test_r_poi_02_coordinates_inside_aruba():
    assert rejected(POI_RULES, raw_poi(latitude=0.0, longitude=0.0)) == "R-POI-02"


def test_r_poi_03_empty_address_becomes_null():
    c = ctx()
    assert passes(POI_RULES, raw_poi(address=""), c)["address"] is None
    assert c.hits["R-POI-03"] == 1
    assert passes(POI_RULES, raw_poi(address="Calle 1"), ctx())["address"] == "Calle 1"


def test_r_poi_04_capacity_to_integer():
    assert passes(POI_RULES, raw_poi(capacity=300.0))["capacity"] == 300
    assert passes(POI_RULES, raw_poi(capacity=None))["capacity"] is None
    assert rejected(POI_RULES, raw_poi(capacity=-5)) == "R-POI-04"
    assert rejected(POI_RULES, raw_poi(capacity=10.5)) == "R-POI-04"
    assert rejected(POI_RULES, raw_poi(capacity="muchos")) == "R-POI-04"


def test_r_poi_05_type_exists():
    assert rejected(POI_RULES, raw_poi(type="platano")) == "R-POI-05"
    assert rejected(POI_RULES, raw_poi(type="platano"), ctx(poi_types=set())) is None   # sin catálogo no se valida


def test_r_poi_06_numeric_name_flag():
    c = ctx()
    assert passes(POI_RULES, raw_poi(name="3001"), c)["is_name_numeric"] is True
    assert c.hits["R-POI-06"] == 1
    assert passes(POI_RULES, raw_poi(name="Refugio 3"), ctx())["is_name_numeric"] is False


# ------------------------------------------------------------ carreteras
def test_r_road_01_required_fields():
    assert rejected(ROAD_RULES, raw_road()) is None
    assert rejected(ROAD_RULES, raw_road(road_type=None)) == "R-ROAD-01"
    assert rejected(ROAD_RULES, raw_road(lanes=1.5)) == "R-ROAD-01"
    assert rejected(ROAD_RULES, raw_road(length_m=None)) == "R-ROAD-01"


def test_r_road_02_physical_validity():
    assert rejected(ROAD_RULES, raw_road(lanes=0)) == "R-ROAD-02"
    assert rejected(ROAD_RULES, raw_road(speed_limit_kmh=0)) == "R-ROAD-02"
    assert rejected(ROAD_RULES, raw_road(start_lat=50.0)) == "R-ROAD-02"


def test_r_road_03_type_exists():
    assert rejected(ROAD_RULES, raw_road(road_type="autopista")) == "R-ROAD-03"


def test_r_road_04_geometry_lat_lon_to_lon_lat():
    row = passes(ROAD_RULES, raw_road())
    assert row["geom"] == "SRID=4326;LINESTRING(-70.0 12.5, -70.0 12.51)"       # (lon lat)
    assert rejected(ROAD_RULES, raw_road(geometry=[[1.0, 2.0], [3.0, 4.0]])) == "R-ROAD-04"
    assert "LINESTRING" in passes(ROAD_RULES, raw_road(geometry=None))["geom"]  # sin trazado: segmento inicio-fin
    pts, swapped = to_lonlat([(12.5, -70.0)], "lon_lat", ctx().cfg)             # orden declarado mal -> se detecta
    assert swapped and pts == [(-70.0, 12.5)]


def test_r_road_05_atypical_speed_flag():
    assert passes(ROAD_RULES, raw_road(road_type="residential", speed_limit_kmh=80), ctx(road_types=set()))["is_speed_atypical"]
    assert not passes(ROAD_RULES, raw_road())["is_speed_atypical"]
    assert passes(ROAD_RULES, raw_road(speed_limit_kmh=10))["is_speed_atypical"]


def test_r_road_06_length_mismatch_flag():
    assert not passes(ROAD_RULES, raw_road())["is_length_mismatch"]
    assert passes(ROAD_RULES, raw_road(length_m=5000.0))["is_length_mismatch"]


# --------------------------------------------------------------- lecturas
def test_r_read_01_required_fields():
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z")) is None
    assert rejected(READING_RULES, raw_reading(1, None)) == "R-READ-01"
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", station=None)) == "R-READ-01"
    r = raw_reading(1, "2026-11-01T10:00:00Z")
    r["id"] = None
    assert rejected(READING_RULES, r) == "R-READ-01"


def test_r_read_02_timestamp_parseable():
    assert rejected(READING_RULES, raw_reading(1, "ayer por la tarde")) == "R-READ-02"
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00.123456Z")) is None
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01 10:00:00")) is None


def test_r_read_03_timezone_aruba_label_utc():
    c = ctx()
    row = passes(READING_RULES, raw_reading(1, "2026-10-31T12:00:00Z"), c)
    assert row["ts_utc"].isoformat() == "2026-10-31T16:00:00+00:00"           # 12:00 en Aruba = 16:00 UTC
    assert row["ts_local"].isoformat() == "2026-10-31T12:00:00"                # hora local, sin zona
    assert row["ts_local"].tzinfo is None and row["ts_utc"].utcoffset() == timedelta(0)
    assert c.hits["R-READ-03"] == 1


def test_r_read_03_timezone_is_configurable():
    from zoneinfo import ZoneInfo
    c = ctx(src_tz=ZoneInfo("America/New_York"))          # servidor con horario de verano
    row = passes(READING_RULES, raw_reading(1, "2026-07-01T12:00:00Z"), c)
    assert row["ts_utc"].hour == 16 and row["ts_local"].hour == 12            # EDT = UTC-4 en julio
    row = passes(READING_RULES, raw_reading(1, "2026-12-01T12:00:00Z"), c)
    assert row["ts_utc"].hour == 17                                           # EST = UTC-5 en diciembre


def test_r_read_04_station_exists():
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", station=uid(77))) == "R-READ-04"


def test_r_read_05_physical_ranges():
    for var, bad in [("temperature_c", 80.0), ("humidity_pct", 130.0), ("pressure_hpa", 500.0),
                     ("uv_index", 40.0), ("wind_direction_deg", -5.0), ("precipitation_mm", -1.0)]:
        assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", **{var: bad})) == "R-READ-05", var
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", temperature_c="calor")) == "R-READ-05"
    assert rejected(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", temperature_c=float("nan"))) == "R-READ-05"


def test_r_read_06_null_measurement_flag():
    c = ctx()
    row = passes(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z", uv_index=None), c)
    assert row["dq_null_measurement"] is True and row["uv_index"] is None
    assert c.hits["R-READ-06"] == 1
    assert passes(READING_RULES, raw_reading(1, "2026-11-01T10:00:00Z"), ctx())["dq_null_measurement"] is False


# ---------------------------------------------------------------- eventos
def test_r_evt_01_required_fields():
    assert rejected(EVENT_RULES, raw_event()) is None
    assert rejected(EVENT_RULES, raw_event(id=None)) == "R-EVT-01"
    assert rejected(EVENT_RULES, raw_event(type=None)) == "R-EVT-01"
    assert rejected(EVENT_RULES, raw_event(started_at=None)) == "R-EVT-01"
    assert rejected(EVENT_RULES, raw_event(latitude=None)) == "R-EVT-01"
    assert rejected(EVENT_RULES, raw_event(road_id="no-uuid")) == "R-EVT-01"


def test_r_evt_02_timestamps_to_utc_and_local():
    row = passes(EVENT_RULES, raw_event(started_at="2026-11-01T10:00:00Z", resolved_at="2026-11-01T11:30:00Z"))
    assert row["started_at_utc"].hour == 14 and row["started_at_local"].hour == 10
    assert row["resolved_at_utc"].hour == 15
    assert rejected(EVENT_RULES, raw_event(started_at="mañana")) == "R-EVT-02"


def test_r_evt_03_domain():
    assert rejected(EVENT_RULES, raw_event(type="meteorito")) == "R-EVT-03"
    assert rejected(EVENT_RULES, raw_event(severity="apocalipsis")) == "R-EVT-03"


def test_r_evt_04_coordinates_inside_aruba():
    assert rejected(EVENT_RULES, raw_event(latitude=48.0, longitude=2.3)) == "R-EVT-04"


def test_r_evt_05_positive_duration():
    assert rejected(EVENT_RULES, raw_event(resolved_at="2026-11-01T09:00:00Z")) == "R-EVT-05"
    assert rejected(EVENT_RULES, raw_event(resolved_at="2026-11-01T10:00:00Z")) == "R-EVT-05"
    assert rejected(EVENT_RULES, raw_event(resolved_at=None)) is None


def test_r_evt_06_radius():
    assert rejected(EVENT_RULES, raw_event(radius_m=0)) == "R-EVT-06"
    assert rejected(EVENT_RULES, raw_event(radius_m="grande")) == "R-EVT-06"
    assert passes(EVENT_RULES, raw_event(radius_m=None))["radius_m"] is None


def test_r_evt_07_geometry_lon_lat():
    row = passes(EVENT_RULES, raw_event(geometry=[[-70.03, 12.52], [-70.02, 12.53]]))
    assert row["path_geom"] == "SRID=4326;LINESTRING(-70.03 12.52, -70.02 12.53)"
    assert passes(EVENT_RULES, raw_event(geometry=None))["path_geom"] is None
    assert passes(EVENT_RULES, raw_event(geometry=[[12.52, -70.03], [12.53, -70.02]]))["path_geom"].startswith("SRID=4326;LINESTRING(-70.03")  # orden mal declarado: se corrige
    assert rejected(EVENT_RULES, raw_event(geometry=[[1.0, 1.0], [2.0, 2.0]])) == "R-EVT-07"


def test_r_evt_08_road_reference_flags():
    row = passes(EVENT_RULES, raw_event(road_id=uid(901)))                       # no está en el listado
    assert row["road_unresolved"] and not row["road_missing"]
    row = passes(EVENT_RULES, raw_event(type="lane_closure", road_id=None))      # corte de carril sin carretera
    assert row["road_missing"] and not row["road_unresolved"]
    row = passes(EVENT_RULES, raw_event(type="fire", road_id=None))              # estructural: no aplica
    assert not row["road_missing"] and not row["road_unresolved"]


def test_r_evt_09_cascade_candidate():
    assert passes(EVENT_RULES, raw_event(started_at="2026-11-01T10:00:37Z"))["is_cascade_candidate"]
    assert not passes(EVENT_RULES, raw_event(started_at="2026-11-01T10:00:00Z"))["is_cascade_candidate"]


def test_r_evt_10_active_state_and_duration():
    c = ctx(observed_at=NOW)                                                      # se observa el 03/12/2026 12:00 UTC
    future = passes(EVENT_RULES, raw_event(resolved_at="2026-12-10T10:00:00Z"), c)
    assert future["is_active"] and future["duration_h"] is None                   # fin previsto: solo cuenta al resolverse
    past = passes(EVENT_RULES, raw_event(), c)
    assert not past["is_active"] and abs(past["duration_h"] - 1.5) < 1e-9
    open_ended = passes(EVENT_RULES, raw_event(resolved_at=None), c)
    assert open_ended["is_active"]
