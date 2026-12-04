"""Constructores de datos de prueba (formato de la API de Aruba)."""
import logging
from datetime import datetime, timedelta, timezone

from src.transform.config import load_config
from src.transform.context import make_ctx
from src.transform.rules import Reject, run_rules

UTC = timezone.utc
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
LOG = logging.getLogger("test")


def uid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


ST1, ST2 = uid(1), uid(2)


def cfg():
    return load_config()


def ctx(**over):
    c = make_ctx(cfg(), "run-test", NOW)
    c.station_ids = {ST1, ST2}
    c.road_ids = {uid(900)}
    c.poi_types = {"hospital", "shelter"}
    c.road_types = {"primary", "residential"}
    for k, v in over.items():
        setattr(c, k, v)
    return c


def rejected(rules, raw, c=None):
    """rule_id con el que se rechaza el registro, o None si pasa."""
    try:
        run_rules(rules, raw, c or ctx())
    except Reject as r:
        return r.rule_id
    return None


def passes(rules, raw, c=None):
    return run_rules(rules, raw, c or ctx())


def raw_station(**kw):
    d = {"id": ST1, "name": "Alto Vista", "code": "WS-ALT-01", "latitude": 12.55, "longitude": -70.0,
         "elevation_m": 40.0, "district": "Noord", "is_active": True}
    return {**d, **kw}


def raw_poi(**kw):
    d = {"id": uid(500), "name": "Hospital", "type": "hospital", "latitude": 12.52, "longitude": -70.03,
         "address": "Calle 1", "capacity": None}
    return {**d, **kw}


def raw_road(**kw):
    d = {"id": uid(900), "name": "Ruta 1", "road_type": "primary", "start_lat": 12.50, "start_lon": -70.00,
         "end_lat": 12.51, "end_lon": -70.00, "lanes": 2, "speed_limit_kmh": 60, "length_m": 1112.0,
         "geometry": [[12.50, -70.00], [12.51, -70.00]]}
    return {**d, **kw}


def raw_reading(n, ts, station=ST1, **kw):
    d = {"id": uid(10000 + n), "station_id": station, "timestamp": ts, "temperature_c": 28.0,
         "humidity_pct": 70.0, "wind_speed_kmh": 24.0, "wind_direction_deg": 90.0, "pressure_hpa": 1014.0,
         "precipitation_mm": 0.0, "visibility_km": 12.0, "uv_index": 5.0}
    return {**d, **kw}


def raw_event(n=1, **kw):
    d = {"id": uid(20000 + n), "type": "accident", "severity": "medium", "title": "Choque",
         "description": "x", "latitude": 12.52, "longitude": -70.03, "radius_m": 200.0,
         "geometry": None, "road_id": uid(900), "started_at": "2026-11-01T10:00:00Z",
         "resolved_at": "2026-11-01T11:30:00Z", "kafka_published": True}
    return {**d, **kw}


def day(start="2026-11-01T00:00:00Z", n=12, station=ST1, base=0, **vals):
    """n lecturas cada 5 min a partir de `start`."""
    t0 = datetime.fromisoformat(start.replace("Z", "+00:00"))
    return [raw_reading(base + i, (t0 + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        station, **vals) for i in range(n)]
