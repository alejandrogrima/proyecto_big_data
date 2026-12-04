"""Reglas de limpieza registro a registro (Tarea 3 · Persona B).

Convención: cada regla es una función `regla(raw, row, ctx)`.
  - `raw` es el registro tal cual vino de la API (no se modifica);
  - `row` es el registro de staging que se va construyendo;
  - si el registro incumple la regla de forma que no se puede arreglar, lanza
    `Reject(rule_id, motivo)` y el llamador lo manda a quarantine con ese motivo;
  - si la regla corrige o marca, lo hace sobre `row` y llama a `ctx.hit(rule_id)`.

Cada función lleva @rule: de ahí salen la tabla de trazabilidad y meta.rule_catalog.
"""
import math
import re
import uuid

from .catalog import CORRECT, DERIVE, FLAG, QUARANTINE, rule
from .timeutils import parse_wall_clock, to_utc_and_local


class Reject(Exception):
    def __init__(self, rule_id, reason):
        super().__init__(f"{rule_id}: {reason}")
        self.rule_id = rule_id
        self.reason = reason


# ------------------------------------------------------------------ utilidades
def to_uuid(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


def to_float(value):
    """float finito o None (los bool, '' y NaN no cuentan como número)."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def to_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    if value in (0, 1):
        return bool(value)
    return None


def text(value):
    """Texto sin espacios sobrantes; '' -> None."""
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def in_bbox(lat, lon, cfg):
    b = cfg["bbox"]
    return b["lat"][0] <= lat <= b["lat"][1] and b["lon"][0] <= lon <= b["lon"][1]


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371000 * math.asin(math.sqrt(a))


def parse_points(geometry):
    """Lista de pares [a, b] o GeoJSON {'coordinates': [...]} -> lista de (a, b) float; None si no hay."""
    if isinstance(geometry, dict):
        geometry = geometry.get("coordinates")
    if not isinstance(geometry, (list, tuple)) or not geometry:
        return None
    pts = []
    for p in geometry:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            raise ValueError("punto de geometría mal formado")
        a, b = to_float(p[0]), to_float(p[1])
        if a is None or b is None:
            raise ValueError("coordenada no numérica en la geometría")
        pts.append((a, b))
    return pts


def to_lonlat(points, order, cfg):
    """Normaliza a (lon, lat) comprobando que cae en la isla.

    `order` es el orden declarado por el endpoint ('lat_lon' en roads, 'lon_lat' en events).
    Si el orden declarado no encaja pero el contrario sí, se usa el contrario (swapped=True).
    Devuelve (puntos_lonlat, swapped). Lanza ValueError si no encaja de ninguna forma.
    """
    def as_lonlat(pts, o):
        return [(a, b) if o == "lon_lat" else (b, a) for a, b in pts]

    for o, swapped in ((order, False), ("lat_lon" if order == "lon_lat" else "lon_lat", True)):
        cand = as_lonlat(points, o)
        if all(in_bbox(lat, lon, cfg) for lon, lat in cand):
            return cand, swapped
    raise ValueError("la geometría cae fuera de Aruba en cualquier orden de coordenadas")


def to_ewkt(points_lonlat):
    """Puntos (lon, lat) -> EWKT con SRID 4326 (PostGIS lo acepta tal cual al hacer COPY)."""
    if len(points_lonlat) == 1:
        lon, lat = points_lonlat[0]
        return f"SRID=4326;POINT({lon} {lat})"
    return "SRID=4326;LINESTRING(" + ", ".join(f"{lon} {lat}" for lon, lat in points_lonlat) + ")"


def point_ewkt(lon, lat):
    return f"SRID=4326;POINT({lon} {lat})"


# =============================================================== ESTACIONES
@rule("R-STA-01", "stations", QUARANTINE, "Campos obligatorios de estaciones",
      "Nulos / tipos incorrectos en el inventario (Fase 1, Completitud; doc. F2: Nulos)")
def station_required_fields(raw, row, ctx):
    sid = to_uuid(raw.get("id"))
    if sid is None:
        raise Reject("R-STA-01", "id ausente o no es un UUID")
    name, code = text(raw.get("name")), text(raw.get("code"))
    if name is None or code is None:
        raise Reject("R-STA-01", "name o code vacío")
    active = to_bool(raw.get("is_active"))
    if active is None:
        raise Reject("R-STA-01", f"is_active no es booleano: {raw.get('is_active')!r}")
    lat, lon = to_float(raw.get("latitude")), to_float(raw.get("longitude"))
    if lat is None or lon is None:
        raise Reject("R-STA-01", "latitude/longitude ausentes o no numéricas")
    elev = to_float(raw.get("elevation_m"))
    if raw.get("elevation_m") not in (None, "") and elev is None:
        raise Reject("R-STA-01", f"elevation_m no es numérico: {raw.get('elevation_m')!r}")
    row.update(station_id=sid, name=name, code=code, latitude=lat, longitude=lon,
               elevation_m=elev, district=text(raw.get("district")), is_active=active)


@rule("R-STA-02", "stations", QUARANTINE, "Estación dentro de Aruba",
      "Coordenadas fuera de la isla (Fase 1, Validez)")
def station_coordinates(raw, row, ctx):
    if not in_bbox(row["latitude"], row["longitude"], ctx.cfg):
        raise Reject("R-STA-02", f"coordenadas fuera de Aruba ({row['latitude']}, {row['longitude']})")
    row["geom"] = point_ewkt(row["longitude"], row["latitude"])


STATION_RULES = (station_required_fields, station_coordinates)


# ==================================================================== POIs
@rule("R-POI-01", "pois", QUARANTINE, "Campos obligatorios de POIs",
      "Nulos / tipos incorrectos en el inventario (Fase 1, Completitud)")
def poi_required_fields(raw, row, ctx):
    pid = to_uuid(raw.get("id"))
    if pid is None:
        raise Reject("R-POI-01", "id ausente o no es un UUID")
    name, ptype = text(raw.get("name")), text(raw.get("type"))
    if name is None or ptype is None:
        raise Reject("R-POI-01", "name o type vacío")
    lat, lon = to_float(raw.get("latitude")), to_float(raw.get("longitude"))
    if lat is None or lon is None:
        raise Reject("R-POI-01", "latitude/longitude ausentes o no numéricas")
    row.update(poi_id=pid, name=name, type=ptype, latitude=lat, longitude=lon)


@rule("R-POI-02", "pois", QUARANTINE, "POI dentro de Aruba",
      "Coordenadas fuera de la isla (Fase 1, Validez)")
def poi_coordinates(raw, row, ctx):
    if not in_bbox(row["latitude"], row["longitude"], ctx.cfg):
        raise Reject("R-POI-02", f"coordenadas fuera de Aruba ({row['latitude']}, {row['longitude']})")
    row["geom"] = point_ewkt(row["longitude"], row["latitude"])


@rule("R-POI-03", "pois", CORRECT, "Dirección vacía -> NULL",
      "address vacío en el 72 % de los POIs: cadena vacía en vez de nulo (Fase 1, Completitud)")
def poi_empty_address(raw, row, ctx):
    addr = text(raw.get("address"))
    if raw.get("address") is not None and addr is None:
        ctx.hit("R-POI-03")
    row["address"] = addr


@rule("R-POI-04", "pois", CORRECT, "Aforo a entero (o cuarentena si es inválido)",
      "capacity es 'object' con 99,5 % de nulos; solo 3 refugios lo informan (Fase 1, Completitud)")
def poi_capacity(raw, row, ctx):
    v = raw.get("capacity")
    cap = to_float(v)
    if v not in (None, "") and cap is None:
        raise Reject("R-POI-04", f"capacity no es numérico: {v!r}")
    if cap is not None:
        if cap < 0 or cap != int(cap):
            raise Reject("R-POI-04", f"capacity debe ser un entero >= 0 (llegó {v!r})")
        if not isinstance(v, int):
            ctx.hit("R-POI-04")    # llegó como float/texto y se convierte a entero
        cap = int(cap)
    row["capacity"] = cap


@rule("R-POI-05", "pois", QUARANTINE, "Tipo de POI existe en el catálogo",
      "Integridad referencial pois.type -> poi_types.value (Fase 1, relaciones)")
def poi_type_exists(raw, row, ctx):
    if ctx.poi_types and row["type"] not in ctx.poi_types:
        raise Reject("R-POI-05", f"type '{row['type']}' no está en poi_types")


@rule("R-POI-06", "pois", FLAG, "POI con nombre numérico",
      "7 refugios con un número como nombre (3001...) (Fase 1, Validez)")
def poi_numeric_name(raw, row, ctx):
    row["is_name_numeric"] = bool(re.fullmatch(r"\d+", row["name"]))
    if row["is_name_numeric"]:
        ctx.hit("R-POI-06")


POI_RULES = (poi_required_fields, poi_coordinates, poi_empty_address, poi_capacity,
             poi_type_exists, poi_numeric_name)


# ================================================================= CARRETERAS
@rule("R-ROAD-01", "roads", QUARANTINE, "Campos obligatorios de carreteras",
      "Nulos / tipos incorrectos en el inventario (Fase 1, Completitud)")
def road_required_fields(raw, row, ctx):
    rid = to_uuid(raw.get("id"))
    if rid is None:
        raise Reject("R-ROAD-01", "id ausente o no es un UUID")
    rtype = text(raw.get("road_type"))
    if rtype is None:
        raise Reject("R-ROAD-01", "road_type vacío")
    nums = {k: to_float(raw.get(k)) for k in
            ("start_lat", "start_lon", "end_lat", "end_lon", "length_m")}
    bad = [k for k, v in nums.items() if v is None]
    if bad:
        raise Reject("R-ROAD-01", f"campos numéricos ausentes o no numéricos: {', '.join(bad)}")
    lanes, speed = to_float(raw.get("lanes")), to_float(raw.get("speed_limit_kmh"))
    if lanes is None or speed is None or lanes != int(lanes) or speed != int(speed):
        raise Reject("R-ROAD-01", "lanes y speed_limit_kmh deben ser enteros")
    row.update(road_id=rid, name=text(raw.get("name")), road_type=rtype, lanes=int(lanes),
               speed_limit_kmh=int(speed), **nums)


@rule("R-ROAD-02", "roads", QUARANTINE, "Valores físicamente posibles en carreteras",
      "Coordenadas fuera de la isla, carriles/velocidad/longitud <= 0 (Fase 1, Validez)")
def road_validity(raw, row, ctx):
    for k in ("start", "end"):
        if not in_bbox(row[f"{k}_lat"], row[f"{k}_lon"], ctx.cfg):
            raise Reject("R-ROAD-02", f"{k} fuera de Aruba ({row[k + '_lat']}, {row[k + '_lon']})")
    if row["lanes"] < 1 or row["speed_limit_kmh"] <= 0 or row["length_m"] <= 0:
        raise Reject("R-ROAD-02", "lanes < 1, speed_limit_kmh <= 0 o length_m <= 0")


@rule("R-ROAD-03", "roads", QUARANTINE, "Tipo de vía existe en el catálogo",
      "Integridad referencial roads.road_type -> road_types.value (Fase 1, relaciones)")
def road_type_exists(raw, row, ctx):
    if ctx.road_types and row["road_type"] not in ctx.road_types:
        raise Reject("R-ROAD-03", f"road_type '{row['road_type']}' no está en road_types")


@rule("R-ROAD-04", "roads", CORRECT, "Geometría [lat,lon] -> LineString [lon,lat] SRID 4326",
      "roads usa [lat, lon] y events [lon, lat] (Fase 1, Consistencia; doc. F2: orden de coordenadas)")
def road_geometry(raw, row, ctx):
    try:
        pts = parse_points(raw.get("geometry"))
    except ValueError as exc:
        raise Reject("R-ROAD-04", str(exc))
    if pts is None or len(pts) < 2:        # sin trazado: se usa el segmento inicio-fin
        lonlat = [(row["start_lon"], row["start_lat"]), (row["end_lon"], row["end_lat"])]
        ctx.hit("R-ROAD-04")
    else:
        try:
            lonlat, swapped = to_lonlat(pts, "lat_lon", ctx.cfg)
        except ValueError as exc:
            raise Reject("R-ROAD-04", str(exc))
        ctx.hit("R-ROAD-04")               # se reordena siempre (lat,lon) -> (lon,lat)
    row["geom"] = to_ewkt(lonlat)
    row["_lonlat"] = lonlat


@rule("R-ROAD-05", "roads", FLAG, "Límite de velocidad atípico",
      "Residenciales a > 50 km/h o vías a < 20 km/h: 17 tramos (Fase 1, Validez)")
def road_speed_flag(raw, row, ctx):
    c = ctx.cfg["roads"]["atypical_speed"]
    row["is_speed_atypical"] = ((row["road_type"] == "residential" and row["speed_limit_kmh"] > c["residential_max_kmh"])
                                or row["speed_limit_kmh"] < c["min_any_kmh"])
    if row["is_speed_atypical"]:
        ctx.hit("R-ROAD-05")


@rule("R-ROAD-06", "roads", FLAG, "length_m no coincide con la geometría",
      "6 tramos con diferencia > 2 % entre length_m y la longitud calculada (Fase 1, Consistencia)")
def road_length_flag(raw, row, ctx):
    pts = row.pop("_lonlat")
    calc = sum(haversine_m(a[1], a[0], b[1], b[0]) for a, b in zip(pts, pts[1:]))
    row["is_length_mismatch"] = calc > 0 and abs(row["length_m"] / calc - 1) > ctx.cfg["roads"]["length_tolerance"]
    if row["is_length_mismatch"]:
        ctx.hit("R-ROAD-06")


ROAD_RULES = (road_required_fields, road_validity, road_type_exists, road_geometry,
              road_speed_flag, road_length_flag)


# ================================================================== LECTURAS
READING_VARS = ("temperature_c", "humidity_pct", "wind_speed_kmh", "wind_direction_deg",
                "pressure_hpa", "precipitation_mm", "visibility_km", "uv_index")


@rule("R-READ-01", "readings", QUARANTINE, "Campos obligatorios de lecturas",
      "Nulos / ids mal formados en id, station_id, timestamp (doc. F2: Nulos)")
def reading_required_fields(raw, row, ctx):
    rid, sid = to_uuid(raw.get("id")), to_uuid(raw.get("station_id"))
    if rid is None:
        raise Reject("R-READ-01", "id ausente o no es un UUID")
    if sid is None:
        raise Reject("R-READ-01", "station_id ausente o no es un UUID")
    if not raw.get("timestamp"):
        raise Reject("R-READ-01", "timestamp ausente")
    row["reading_id"], row["station_id"] = rid, sid


@rule("R-READ-02", "readings", QUARANTINE, "Timestamp interpretable",
      "Precisión de fechas mixta (minuto o segundo) y formatos (Fase 1, Consistencia)")
def reading_parse_timestamp(raw, row, ctx):
    try:
        row["_wall"] = parse_wall_clock(raw["timestamp"])
    except (ValueError, TypeError) as exc:
        raise Reject("R-READ-02", f"timestamp no es una fecha ISO-8601: {raw.get('timestamp')!r} ({exc})")


@rule("R-READ-03", "readings", CORRECT, "Zona horaria: hora de Aruba etiquetada como UTC",
      "Timestamps marcados UTC con comportamiento de hora local, 100 % de las fechas (Fase 1, Consistencia; doc. F2: hora del servidor)")
def reading_normalize_timezone(raw, row, ctx):
    row["ts_utc"], row["ts_local"] = to_utc_and_local(row.pop("_wall"), ctx.src_tz, ctx.local_tz)
    ctx.hit("R-READ-03")


@rule("R-READ-04", "readings", QUARANTINE, "La estación existe (integridad referencial)",
      "readings.station_id -> stations.id (Fase 1: 100 % hoy; control por si cambia)")
def reading_station_exists(raw, row, ctx):
    if row["station_id"] not in ctx.station_ids:
        raise Reject("R-READ-04", f"station_id {row['station_id']} no existe en stg_stations")


@rule("R-READ-05", "readings", QUARANTINE, "Rangos físicos de las variables",
      "Valores fuera de rango físico: 0 en la Fase 1, el control tiene que existir (Fase 1, Validez)")
def reading_ranges(raw, row, ctx):
    for var, (lo, hi) in ctx.cfg["readings"]["ranges"].items():
        v = raw.get(var)
        if v is None or v == "":
            row[var] = None
            continue
        x = to_float(v)
        if x is None:
            raise Reject("R-READ-05", f"{var} no es numérico: {v!r}")
        if not lo <= x <= hi:
            raise Reject("R-READ-05", f"{var}={x} fuera del rango físico [{lo}, {hi}]")
        row[var] = x


@rule("R-READ-06", "readings", FLAG, "Medida ausente en una lectura",
      "Nulos en variables meteorológicas: 0 en la Fase 1 (doc. F2: estrategia por columna = dejar nulo y marcar)")
def reading_null_flag(raw, row, ctx):
    row["dq_null_measurement"] = any(row[v] is None for v in READING_VARS)
    if row["dq_null_measurement"]:
        ctx.hit("R-READ-06")


READING_RULES = (reading_required_fields, reading_parse_timestamp, reading_normalize_timezone,
                 reading_station_exists, reading_ranges, reading_null_flag)


# =================================================================== EVENTOS
@rule("R-EVT-01", "events", QUARANTINE, "Campos obligatorios de eventos",
      "Nulos / ids mal formados en id, type, severity, started_at, coordenadas (doc. F2: Nulos)")
def event_required_fields(raw, row, ctx):
    eid = to_uuid(raw.get("id"))
    if eid is None:
        raise Reject("R-EVT-01", "id ausente o no es un UUID")
    etype, sev = text(raw.get("type")), text(raw.get("severity"))
    if etype is None or sev is None:
        raise Reject("R-EVT-01", "type o severity vacío")
    if not raw.get("started_at"):
        raise Reject("R-EVT-01", "started_at ausente")
    lat, lon = to_float(raw.get("latitude")), to_float(raw.get("longitude"))
    if lat is None or lon is None:
        raise Reject("R-EVT-01", "latitude/longitude ausentes o no numéricas")
    road = raw.get("road_id")
    road_id = None
    if road not in (None, ""):
        road_id = to_uuid(road)
        if road_id is None:
            raise Reject("R-EVT-01", f"road_id no es un UUID: {road!r}")
    kafka = raw.get("kafka_published")
    row.update(event_id=eid, type=etype, severity=sev, title=text(raw.get("title")),
               description=text(raw.get("description")), latitude=lat, longitude=lon,
               road_id=road_id, kafka_published=None if kafka is None else to_bool(kafka))


@rule("R-EVT-02", "events", CORRECT, "Timestamps de eventos: hora de Aruba etiquetada como UTC",
      "Timestamps marcados UTC con comportamiento de hora local (obras de 7 a 17 h) (Fase 1, Consistencia)")
def event_timestamps(raw, row, ctx):
    try:
        start = parse_wall_clock(raw["started_at"])
        end = parse_wall_clock(raw["resolved_at"]) if raw.get("resolved_at") else None
    except (ValueError, TypeError) as exc:
        raise Reject("R-EVT-02", f"started_at/resolved_at no son fechas ISO-8601 ({exc})")
    row["started_at_utc"], row["started_at_local"] = to_utc_and_local(start, ctx.src_tz, ctx.local_tz)
    if end is None:
        row["resolved_at_utc"] = row["resolved_at_local"] = None
    else:
        row["resolved_at_utc"], row["resolved_at_local"] = to_utc_and_local(end, ctx.src_tz, ctx.local_tz)
    row["_start_second"] = start.second
    ctx.hit("R-EVT-02")


@rule("R-EVT-03", "events", QUARANTINE, "Tipo y gravedad dentro del dominio conocido",
      "10 tipos y 4 gravedades en la Fase 1; un valor nuevo se revisa a mano en cuarentena")
def event_domain(raw, row, ctx):
    e = ctx.cfg["events"]
    if row["type"] not in e["types"]:
        raise Reject("R-EVT-03", f"type '{row['type']}' fuera del dominio {e['types']}")
    if row["severity"] not in e["severities"]:
        raise Reject("R-EVT-03", f"severity '{row['severity']}' fuera del dominio {e['severities']}")


@rule("R-EVT-04", "events", QUARANTINE, "Evento dentro de Aruba",
      "Coordenadas fuera de la isla: 0 en la Fase 1 (Fase 1, Validez; doc. F2: validar límites de Aruba)")
def event_coordinates(raw, row, ctx):
    if not in_bbox(row["latitude"], row["longitude"], ctx.cfg):
        raise Reject("R-EVT-04", f"coordenadas fuera de Aruba ({row['latitude']}, {row['longitude']})")
    row["geom"] = point_ewkt(row["longitude"], row["latitude"])


@rule("R-EVT-05", "events", QUARANTINE, "Duración positiva",
      "Eventos con duración <= 0: 0 en la Fase 1 (Fase 1, Validez)")
def event_duration(raw, row, ctx):
    end = row["resolved_at_utc"]
    if end is not None and end <= row["started_at_utc"]:
        raise Reject("R-EVT-05", f"resolved_at ({end.isoformat()}) no es posterior a started_at ({row['started_at_utc'].isoformat()})")


@rule("R-EVT-06", "events", QUARANTINE, "Radio de afectación positivo",
      "radius_m entre 50 y 900 m en la Fase 1; un radio <= 0 no tiene sentido")
def event_radius(raw, row, ctx):
    v = raw.get("radius_m")
    r = to_float(v)
    if v not in (None, "") and (r is None or r <= 0):
        raise Reject("R-EVT-06", f"radius_m debe ser un número > 0 (llegó {v!r})")
    row["radius_m"] = r


@rule("R-EVT-07", "events", CORRECT, "Geometría a LineString [lon,lat] SRID 4326",
      "Orden de coordenadas distinto entre roads [lat,lon] y events [lon,lat] (Fase 1, Consistencia; doc. F2)")
def event_geometry(raw, row, ctx):
    try:
        pts = parse_points(raw.get("geometry"))
    except ValueError as exc:
        raise Reject("R-EVT-07", str(exc))
    if pts is None:
        row["path_geom"] = None
        return
    try:
        lonlat, swapped = to_lonlat(pts, "lon_lat", ctx.cfg)
    except ValueError as exc:
        raise Reject("R-EVT-07", str(exc))
    row["path_geom"] = to_ewkt(lonlat)
    ctx.hit("R-EVT-07")


@rule("R-EVT-08", "events", FLAG, "Referencia a carretera sin resolver / ausente",
      "56 eventos con road_id de 10 carreteras que no salen en el listado y 3 cortes de carril sin road_id (Fase 1, Completitud)")
def event_road_flags(raw, row, ctx):
    rid = row["road_id"]
    row["road_unresolved"] = bool(rid is not None and ctx.road_ids and rid not in ctx.road_ids)
    row["road_missing"] = rid is None and row["type"] in ctx.cfg["events"]["road_event_types"]
    if row["road_unresolved"] or row["road_missing"]:
        ctx.hit("R-EVT-08")


@rule("R-EVT-09", "events", FLAG, "Candidato a cascada de incidentes",
      "283 eventos con segundos != 0 que forman 64 cascadas (Fase 1, Consistencia / 2.8)")
def event_cascade_flag(raw, row, ctx):
    row["is_cascade_candidate"] = row.pop("_start_second") != 0
    if row["is_cascade_candidate"]:
        ctx.hit("R-EVT-09")


@rule("R-EVT-10", "events", DERIVE, "Estado activo y duración solo si está resuelto",
      "resolved_at futuro = fin previsto del evento activo (Fase 1, Actualidad; doc. F2: eventos activos)")
def event_state(raw, row, ctx):
    obs = ctx.observed_at or ctx.now
    row["observed_at"] = obs
    end = row["resolved_at_utc"]
    row["is_active"] = end is None or end > obs
    row["duration_h"] = None if row["is_active"] else (end - row["started_at_utc"]).total_seconds() / 3600
    if row["is_active"]:
        ctx.hit("R-EVT-10")


EVENT_RULES = (event_required_fields, event_timestamps, event_domain, event_coordinates,
               event_duration, event_radius, event_geometry, event_road_flags,
               event_cascade_flag, event_state)


# ============================================================ cómo se aplican
def run_rules(rules, raw, ctx):
    """Aplica las reglas en orden y devuelve el registro de staging (o lanza Reject)."""
    row = {}
    for fn in rules:
        fn(raw, row, ctx)
    return row


def stage_event_row(row, ctx, source_response_id):
    """Añade las columnas de control y deja solo las columnas de stg_events."""
    row.update(version_no=None, run_id=ctx.run_id, source_response_id=source_response_id)
    return row


# columnas de cada tabla de staging (el orden es el de COPY)
READING_COLS = ("reading_id", "station_id", "ts_utc", "ts_local") + READING_VARS + (
    "dq_null_measurement", "run_id", "source_response_id")
STATION_COLS = ("station_id", "name", "code", "latitude", "longitude", "elevation_m", "district",
                "is_active", "geom", "run_id", "source_response_id")
POI_COLS = ("poi_id", "name", "type", "latitude", "longitude", "address", "capacity", "geom",
            "is_name_numeric", "run_id", "source_response_id")
ROAD_COLS = ("road_id", "name", "road_type", "start_lat", "start_lon", "end_lat", "end_lon", "lanes",
             "speed_limit_kmh", "length_m", "geom", "is_speed_atypical", "is_length_mismatch",
             "run_id", "source_response_id")
EVENT_COLS = ("event_id", "type", "severity", "title", "description", "latitude", "longitude",
              "radius_m", "geom", "path_geom", "road_id", "started_at_utc", "started_at_local",
              "resolved_at_utc", "resolved_at_local", "is_active", "duration_h", "kafka_published",
              "is_cascade_candidate", "road_unresolved", "road_missing", "version_no", "observed_at",
              "run_id", "source_response_id")
