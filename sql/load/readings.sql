-- Hecho de lecturas (8,7 M de filas). Incremental: solo lo que staging cargó desde la última marca
-- (:wm_from, exclusiva) hasta :wm_to (inclusiva). En full/seed, :wm_from es NULL = todo.

-- @step fact_readings
INSERT INTO dw.fact_readings (
    station_key, reading_ts_utc, reading_id, reading_ts_local, date_key, time_key,
    temperature_c, humidity_pct, wind_speed_kmh, wind_direction_deg, pressure_hpa,
    precipitation_mm, visibility_km, uv_index, dq_null_measurement, is_station_outlier, run_id)
SELECT st.station_key, r.ts_utc, r.reading_id, r.ts_local,
       to_char(r.ts_local, 'YYYYMMDD')::int, extract(hour FROM r.ts_local)::smallint,
       r.temperature_c, r.humidity_pct, r.wind_speed_kmh, r.wind_direction_deg, r.pressure_hpa,
       r.precipitation_mm, r.visibility_km, r.uv_index, r.dq_null_measurement, r.is_station_outlier, :run_id
FROM staging.stg_readings r
JOIN dw.dim_station st ON st.station_id = r.station_id
WHERE r.loaded_at >  COALESCE(:wm_from, '-infinity'::timestamptz)
  AND r.loaded_at <= COALESCE(:wm_to,   '-infinity'::timestamptz)
ON CONFLICT (station_key, reading_ts_utc) DO UPDATE
SET reading_id = EXCLUDED.reading_id, temperature_c = EXCLUDED.temperature_c, humidity_pct = EXCLUDED.humidity_pct,
    wind_speed_kmh = EXCLUDED.wind_speed_kmh, wind_direction_deg = EXCLUDED.wind_direction_deg,
    pressure_hpa = EXCLUDED.pressure_hpa, precipitation_mm = EXCLUDED.precipitation_mm,
    visibility_km = EXCLUDED.visibility_km, uv_index = EXCLUDED.uv_index,
    dq_null_measurement = EXCLUDED.dq_null_measurement, is_station_outlier = EXCLUDED.is_station_outlier,
    run_id = EXCLUDED.run_id, loaded_at = now()
WHERE (dw.fact_readings.temperature_c, dw.fact_readings.humidity_pct, dw.fact_readings.wind_speed_kmh,
       dw.fact_readings.wind_direction_deg, dw.fact_readings.pressure_hpa, dw.fact_readings.precipitation_mm,
       dw.fact_readings.visibility_km, dw.fact_readings.uv_index,
       dw.fact_readings.dq_null_measurement, dw.fact_readings.is_station_outlier)
      IS DISTINCT FROM
      (EXCLUDED.temperature_c, EXCLUDED.humidity_pct, EXCLUDED.wind_speed_kmh,
       EXCLUDED.wind_direction_deg, EXCLUDED.pressure_hpa, EXCLUDED.precipitation_mm,
       EXCLUDED.visibility_km, EXCLUDED.uv_index,
       EXCLUDED.dq_null_measurement, EXCLUDED.is_station_outlier);
