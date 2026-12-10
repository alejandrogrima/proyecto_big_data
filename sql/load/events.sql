-- Hechos de eventos: estado actual + historial de versiones (SCD2 construido por staging).

-- @step fact_events
WITH casc AS (               -- evento -> su cascada y su posición dentro de ella
    SELECT v.event_id, d.cascade_key,
           row_number() OVER (PARTITION BY v.cascade_id ORDER BY v.started_at_utc, v.event_id)::smallint AS pos
    FROM staging.v_event_cascades v
    JOIN (SELECT cascade_id, min(started_at_utc) AS first_start
            FROM staging.v_event_cascades GROUP BY cascade_id HAVING count(*) >= 2) f USING (cascade_id)
    JOIN dw.dim_cascade d ON d.first_event_start_utc = f.first_start
)
INSERT INTO dw.fact_events (
    event_id, event_type_key, severity_key, road_key, zone_key, nearest_station_key, cascade_key, cascade_position,
    date_key, time_key, started_at_utc, started_at_local, resolved_at_utc, resolved_at_local, is_active, duration_h,
    latitude, longitude, radius_m, geom, path_geom, title, description, road_id, kafka_published,
    is_cascade_candidate, road_unresolved, road_missing, version_no, observed_at, run_id)
SELECT e.event_id, t.event_type_key, sv.severity_key,
       CASE WHEN e.road_id IS NULL THEN 0 ELSE COALESCE(r.road_key, -1) END,
       st.zone_key, st.station_key, c.cascade_key, c.pos,
       to_char(e.started_at_local, 'YYYYMMDD')::int, extract(hour FROM e.started_at_local)::smallint,
       e.started_at_utc, e.started_at_local, e.resolved_at_utc, e.resolved_at_local, e.is_active, e.duration_h,
       e.latitude, e.longitude, e.radius_m, e.geom::geography, e.path_geom::geography,
       e.title, e.description, e.road_id, e.kafka_published,
       e.is_cascade_candidate, e.road_unresolved, e.road_missing, e.version_no, e.observed_at, :run_id
FROM staging.stg_events e
JOIN dw.dim_event_type t  ON t.event_type = e.type
JOIN dw.dim_severity   sv ON sv.severity  = e.severity
LEFT JOIN dw.dim_road  r  ON r.road_id    = e.road_id
LEFT JOIN casc         c  ON c.event_id   = e.event_id
CROSS JOIN LATERAL (       -- estación más cercana: da la zona y el contexto meteorológico
    SELECT s.station_key, s.zone_key FROM dw.dim_station s
    ORDER BY s.geom <-> e.geom::geography LIMIT 1) st
ON CONFLICT (event_id) DO UPDATE
SET event_type_key = EXCLUDED.event_type_key, severity_key = EXCLUDED.severity_key, road_key = EXCLUDED.road_key,
    cascade_key = EXCLUDED.cascade_key, cascade_position = EXCLUDED.cascade_position,
    resolved_at_utc = EXCLUDED.resolved_at_utc, resolved_at_local = EXCLUDED.resolved_at_local,
    is_active = EXCLUDED.is_active, duration_h = EXCLUDED.duration_h,
    is_cascade_candidate = EXCLUDED.is_cascade_candidate, road_unresolved = EXCLUDED.road_unresolved,
    road_missing = EXCLUDED.road_missing, version_no = EXCLUDED.version_no, observed_at = EXCLUDED.observed_at,
    run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.fact_events.severity_key, dw.fact_events.road_key, dw.fact_events.cascade_key, dw.fact_events.cascade_position,
       dw.fact_events.resolved_at_utc, dw.fact_events.is_active, dw.fact_events.duration_h,
       dw.fact_events.is_cascade_candidate, dw.fact_events.road_unresolved, dw.fact_events.road_missing,
       dw.fact_events.version_no)
      IS DISTINCT FROM
      (EXCLUDED.severity_key, EXCLUDED.road_key, EXCLUDED.cascade_key, EXCLUDED.cascade_position,
       EXCLUDED.resolved_at_utc, EXCLUDED.is_active, EXCLUDED.duration_h,
       EXCLUDED.is_cascade_candidate, EXCLUDED.road_unresolved, EXCLUDED.road_missing,
       EXCLUDED.version_no);

-- Primero se actualizan las versiones que ya existían (la vigente pasa a cerrada)...
-- @step fact_event_history_update
UPDATE dw.fact_event_history h
SET valid_to = s.valid_to, is_current = s.is_current, resolved_at_utc = s.resolved_at_utc,
    resolved_at_local = s.resolved_at_local, is_active = s.is_active, duration_h = s.duration_h,
    run_id = :run_id, loaded_at = now()
FROM staging.stg_event_history s
JOIN dw.fact_events e ON e.event_id = s.event_id
WHERE h.event_key = e.event_key AND h.version_no = s.version_no
  AND (h.valid_to, h.is_current, h.resolved_at_utc, h.is_active)
      IS DISTINCT FROM (s.valid_to, s.is_current, s.resolved_at_utc, s.is_active);

-- ...y después entran las versiones nuevas (así nunca hay dos vigentes a la vez).
-- @step fact_event_history_insert
INSERT INTO dw.fact_event_history (
    event_key, version_no, valid_from, valid_to, is_current, resolved_at_utc, resolved_at_local,
    is_active, duration_h, severity_key, run_id)
SELECT e.event_key, s.version_no, s.valid_from, s.valid_to, s.is_current, s.resolved_at_utc, s.resolved_at_local,
       s.is_active, s.duration_h, sv.severity_key, :run_id
FROM staging.stg_event_history s
JOIN dw.fact_events e ON e.event_id = s.event_id
LEFT JOIN dw.dim_severity sv ON sv.severity = s.severity
ON CONFLICT (event_key, version_no) DO NOTHING;
