"""Cifras del informe: volúmenes, cuarentena, comparación con la Fase 1 y cruces externos."""

QUARANTINE_ENTITIES = ("stations", "pois", "roads", "readings", "events")
STAGING_TABLES = ("stg_stations", "stg_pois", "stg_roads", "stg_readings", "stg_events", "stg_event_history")


def _pct(condition, table):
    return f"SELECT round(100.0 * count(*) FILTER (WHERE {condition}) / NULLIF(count(*), 0), 1) FROM {table}"


# (problema, valor en la Fase 1, tratamiento en el pipeline, consulta del valor actual, unidad)
BASELINE = [
    ("Lecturas con misma estación y hora", "6.912 filas", "Una serie a cuarentena (R-READ-07)",
     """SELECT COALESCE(sum(n - 1), 0) FROM (SELECT count(*) AS n FROM staging.stg_readings
          GROUP BY station_id, ts_utc) t""", "duplicados en staging"),
    ("Paginación de /roads repite y omite", "278 de 5.507", "Varias pasadas y dedupe por id",
     "SELECT count(*) FROM staging.stg_roads", "tramos únicos en staging"),
    ("Zona horaria: 'Z' pero hora local", "100 % de fechas", "ts_utc = hora local + 4 h",
     _pct("(started_at_utc AT TIME ZONE 'America/Aruba') IS DISTINCT FROM started_at_local", "staging.stg_events"),
     "% de eventos incoherentes"),
    ("Ciclo diario de temperatura invertido", "máximo a las 2 h", "Documentado, sin corregir (pendiente)",
     """SELECT extract(hour FROM ts_local)::int FROM staging.stg_readings
         GROUP BY 1 ORDER BY avg(temperature_c) DESC LIMIT 1""", "h: hora del máximo"),
    ("Coordenadas [lat,lon] frente a [lon,lat]", "30.383 eventos", "Geometrías PostGIS [lon,lat]",
     "SELECT count(*) FROM staging.stg_events WHERE path_geom IS NOT NULL", "eventos con trazado"),
    ("Extremos meteorológicos en una sola estación", "casi todos < 1005 hPa", "Marcados, no borrados",
     "SELECT count(*) FROM staging.stg_readings WHERE is_station_outlier", "lecturas marcadas"),
    ("Eventos sin relación con la meteorología", "correlación ≈ 0", "Limitación documentada", None, ""),
    ("pois.address vacío", "72 %", "Cadena vacía a nulo (R-POI-03)",
     _pct("address IS NULL", "staging.stg_pois"), "% de POIs sin dirección"),
    ("pois.capacity nulo", "99,5 %", "Se deja nulo", _pct("capacity IS NULL", "staging.stg_pois"), "% nulo"),
    ("Cortes de carril sin road_id", "3 eventos", "Marcados road_missing",
     "SELECT count(*) FROM staging.stg_events WHERE road_missing AND type = 'lane_closure'", "eventos marcados"),
    ("POIs con nombre numérico", "7 refugios", "Marcados is_name_numeric",
     "SELECT count(*) FROM staging.stg_pois WHERE is_name_numeric", "POIs marcados"),
    ("Límites de velocidad atípicos", "17 tramos", "Marcados is_speed_atypical",
     "SELECT count(*) FROM staging.stg_roads WHERE is_speed_atypical", "tramos marcados"),
    ("resolved_at futuro en eventos activos", "244 eventos (*)", "is_active e historial SCD2",
     "SELECT count(*) FROM staging.stg_events WHERE is_active", "eventos activos"),
    ("Exports /export/* con autenticación", "4 endpoints", "No se usan (sin credenciales)", None, ""),
    ("Tope silencioso de 1.000 registros", "todas las series", "limit=10000 y partición de ventanas",
     "SELECT count(*) FROM raw.api_responses WHERE saturated", "respuestas saturadas"),
]

POI_MATCH = """
    SELECT p.type, count(*),
           count(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM staging.stg_ext_osm_pois o
                WHERE o.category = p.type AND ST_DWithin(o.geom::geography, p.geom::geography, %(dist)s)))
      FROM staging.stg_pois p
     WHERE p.type IN (SELECT DISTINCT category FROM staging.stg_ext_osm_pois)
     GROUP BY p.type ORDER BY p.type"""

EMERGENCY_DISTANCE = """
    SELECT s.category,
           round(percentile_cont(0.5) WITHIN GROUP (ORDER BY n.m)::numeric) AS median_m,
           round(percentile_cont(0.9) WITHIN GROUP (ORDER BY n.m)::numeric) AS p90_m,
           count(n.m) AS events
      FROM (VALUES ('hospital'), ('police'), ('fire_station')) s(category)
     CROSS JOIN staging.stg_events e
     CROSS JOIN LATERAL (SELECT min(ST_Distance(o.geom::geography, e.geom::geography)) AS m
                           FROM staging.stg_ext_osm_pois o WHERE o.category = s.category) n
     GROUP BY s.category ORDER BY s.category"""

CALENDAR_MATCH = """
    SELECT count(*),
           count(*) FILTER (WHERE e.started_at_local::date BETWEEN r.first AND r.last),
           count(*) FILTER (WHERE c.is_holiday), count(*) FILTER (WHERE c.is_carnival)
      FROM staging.stg_events e
     CROSS JOIN (SELECT date_trunc('year', min(calendar_date))::date AS first,
                        (date_trunc('year', max(calendar_date)) + interval '1 year - 1 day')::date AS last
                   FROM staging.stg_ext_calendar) r
      LEFT JOIN staging.stg_ext_calendar c ON c.calendar_date = e.started_at_local::date"""


def collect(store, run_id, poi_distance_m) -> dict:
    p = {"run_id": run_id}
    quarantine = " UNION ALL ".join(
        f"SELECT '{e}', rule_id, count(*), count(*) FILTER (WHERE run_id = %(run_id)s) "
        f"FROM quarantine.{e} GROUP BY rule_id" for e in QUARANTINE_ENTITIES)
    return {
        "run_id": run_id,
        "extracted": store.all("""SELECT endpoint, sum(records)::bigint FROM meta.run_endpoints
                                   WHERE run_id = %(run_id)s GROUP BY endpoint ORDER BY endpoint""", p),
        "transformed": store.all("""SELECT entity, records_in, staged, skipped_existing, quarantined
                                      FROM meta.transform_entities WHERE run_id = %(run_id)s ORDER BY entity""", p),
        "staging": [(t, store.one(f"SELECT count(*) FROM staging.{t}")[0]) for t in STAGING_TABLES],
        "quarantine": store.all(f"SELECT * FROM ({quarantine}) q ORDER BY 1, 2", p),
        "baseline": [(problem, before, treatment, store.one(sql)[0] if sql else None, unit)
                     for problem, before, treatment, sql, unit in BASELINE],
        "sources": store.all("""SELECT DISTINCT ON (source) source, record_count, license, downloaded_at::date
                                  FROM raw.ext_downloads ORDER BY source, checked_at DESC"""),
        "poi_distance_m": poi_distance_m,
        "poi_match": store.all(POI_MATCH, {"dist": poi_distance_m}),
        "emergency": store.all(EMERGENCY_DISTANCE),
        "calendar": store.one(CALENDAR_MATCH),
    }
