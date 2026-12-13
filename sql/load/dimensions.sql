-- Carga de dimensiones staging -> dw (upsert por clave natural; idempotente).
-- Cada bloque "-- @step nombre" es una sentencia; :run_id lo sustituye src/load/run.py.

-- @step dim_zone
INSERT INTO dw.dim_zone (district)
SELECT DISTINCT COALESCE(district, 'Unknown') FROM staging.stg_stations
ON CONFLICT (district) DO NOTHING;

-- @step dim_station
INSERT INTO dw.dim_station (station_id, code, name, zone_key, latitude, longitude, elevation_m, is_active, geom, run_id)
SELECT s.station_id, s.code, s.name, z.zone_key, s.latitude, s.longitude, s.elevation_m, s.is_active,
       s.geom::geography, :run_id
FROM staging.stg_stations s
JOIN dw.dim_zone z ON z.district = COALESCE(s.district, 'Unknown')
ON CONFLICT (station_id) DO UPDATE
SET code = EXCLUDED.code, name = EXCLUDED.name, zone_key = EXCLUDED.zone_key,
    latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, elevation_m = EXCLUDED.elevation_m,
    is_active = EXCLUDED.is_active, geom = EXCLUDED.geom, run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.dim_station.code, dw.dim_station.name, dw.dim_station.zone_key, dw.dim_station.latitude,
       dw.dim_station.longitude, dw.dim_station.elevation_m, dw.dim_station.is_active)
      IS DISTINCT FROM
      (EXCLUDED.code, EXCLUDED.name, EXCLUDED.zone_key, EXCLUDED.latitude,
       EXCLUDED.longitude, EXCLUDED.elevation_m, EXCLUDED.is_active);

-- @step dim_road
INSERT INTO dw.dim_road (road_id, name, road_type, lanes, speed_limit_kmh, length_m,
                         is_speed_atypical, is_length_mismatch, geom, run_id)
SELECT r.road_id, r.name, r.road_type, r.lanes, r.speed_limit_kmh, r.length_m,
       r.is_speed_atypical, r.is_length_mismatch, r.geom::geography, :run_id
FROM staging.stg_roads r
ON CONFLICT (road_id) DO UPDATE
SET name = EXCLUDED.name, road_type = EXCLUDED.road_type, lanes = EXCLUDED.lanes,
    speed_limit_kmh = EXCLUDED.speed_limit_kmh, length_m = EXCLUDED.length_m,
    is_speed_atypical = EXCLUDED.is_speed_atypical, is_length_mismatch = EXCLUDED.is_length_mismatch,
    geom = EXCLUDED.geom, run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.dim_road.name, dw.dim_road.road_type, dw.dim_road.lanes, dw.dim_road.speed_limit_kmh,
       dw.dim_road.length_m, dw.dim_road.is_speed_atypical, dw.dim_road.is_length_mismatch)
      IS DISTINCT FROM
      (EXCLUDED.name, EXCLUDED.road_type, EXCLUDED.lanes, EXCLUDED.speed_limit_kmh,
       EXCLUDED.length_m, EXCLUDED.is_speed_atypical, EXCLUDED.is_length_mismatch);

-- @step dim_poi
INSERT INTO dw.dim_poi (poi_id, name, poi_type, poi_type_label, address, capacity, is_name_numeric,
                        latitude, longitude, geom, run_id)
SELECT p.poi_id, p.name, p.type, t.label, p.address, p.capacity, p.is_name_numeric,
       p.latitude, p.longitude, p.geom::geography, :run_id
FROM staging.stg_pois p
LEFT JOIN staging.stg_poi_types t ON t.value = p.type
ON CONFLICT (poi_id) DO UPDATE
SET name = EXCLUDED.name, poi_type = EXCLUDED.poi_type, poi_type_label = EXCLUDED.poi_type_label,
    address = EXCLUDED.address, capacity = EXCLUDED.capacity, is_name_numeric = EXCLUDED.is_name_numeric,
    latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude, geom = EXCLUDED.geom,
    run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.dim_poi.name, dw.dim_poi.poi_type, dw.dim_poi.poi_type_label, dw.dim_poi.address,
       dw.dim_poi.capacity, dw.dim_poi.is_name_numeric, dw.dim_poi.latitude, dw.dim_poi.longitude)
      IS DISTINCT FROM
      (EXCLUDED.name, EXCLUDED.poi_type, EXCLUDED.poi_type_label, EXCLUDED.address,
       EXCLUDED.capacity, EXCLUDED.is_name_numeric, EXCLUDED.latitude, EXCLUDED.longitude);

-- Tipos y severidades: las semillas de 03 cubren lo conocido; aquí entra lo que aparezca nuevo
-- (así ningún evento se pierde en el JOIN por un valor no previsto).
-- @step dim_event_type
INSERT INTO dw.dim_event_type (event_type, run_id)
SELECT DISTINCT type, :run_id FROM staging.stg_events
ON CONFLICT (event_type) DO NOTHING;

-- @step dim_severity
INSERT INTO dw.dim_severity (severity, severity_rank, run_id)
SELECT s.severity,
       CASE lower(s.severity) WHEN 'low' THEN 1 WHEN 'medium' THEN 2 WHEN 'high' THEN 3 WHEN 'critical' THEN 4 ELSE 0 END,
       :run_id
FROM (SELECT severity FROM staging.stg_events
      UNION SELECT severity FROM staging.stg_event_history WHERE severity IS NOT NULL) s
ON CONFLICT (severity) DO NOTHING;

-- @step dim_cascade
INSERT INTO dw.dim_cascade (first_event_start_utc, last_event_start_utc, n_events, rule, run_id)
SELECT min(started_at_utc), max(started_at_utc), count(*),
       'seconds <> 0 and gap < 2 h between consecutive events (Phase 1)', :run_id
FROM staging.v_event_cascades
GROUP BY cascade_id
HAVING count(*) >= 2
ON CONFLICT (first_event_start_utc) DO UPDATE
SET last_event_start_utc = EXCLUDED.last_event_start_utc, n_events = EXCLUDED.n_events,
    run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.dim_cascade.last_event_start_utc, dw.dim_cascade.n_events)
      IS DISTINCT FROM (EXCLUDED.last_event_start_utc, EXCLUDED.n_events);
