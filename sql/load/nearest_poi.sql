-- Servicios/refugios más cercanos a cada evento (PostGIS). Los tipos y el N se configuran en config/load.json.
-- En full/seed se recalcula todo (:full_reload = true); en incremental, solo los eventos que aún no tienen filas.

-- @step fact_event_nearest_poi_reset
DELETE FROM dw.fact_event_nearest_poi WHERE :full_reload;

-- @step fact_event_nearest_poi
INSERT INTO dw.fact_event_nearest_poi (event_key, poi_key, poi_rank, distance_m)
SELECT f.event_key, n.poi_key, n.rk, n.dist
FROM dw.fact_events f
CROSS JOIN LATERAL (
    SELECT q.poi_key, q.dist, row_number() OVER (ORDER BY q.dist)::smallint AS rk
    FROM (SELECT p.poi_key, ST_Distance(p.geom, f.geom) AS dist
            FROM dw.dim_poi p
           WHERE p.poi_type = ANY(:poi_types::text[])
           ORDER BY p.geom <-> f.geom
           LIMIT :top_n) q) n
WHERE NOT EXISTS (SELECT 1 FROM dw.fact_event_nearest_poi x WHERE x.event_key = f.event_key)
ON CONFLICT (event_key, poi_key) DO NOTHING;
