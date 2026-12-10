-- =====================================================================
-- Fase 2 · Tarea 5 (Persona D): esquema dw · TABLAS DE HECHOS
-- Idempotente. Requiere 03_dw_dimensions.sql.
--
-- Grano
--   fact_readings            una lectura de una estación en un instante (cada 5 min)   ~8,7 M filas
--   fact_events              un evento (estado actual)
--   fact_event_history       una versión de un evento (SCD2 que construye staging)
--   fact_event_nearest_poi   un evento x uno de sus N servicios/refugios más cercanos
-- =====================================================================

-- Índice que usa la carga incremental de lecturas (la tabla es de staging; se crea aquí porque solo lo usa dw)
CREATE INDEX IF NOT EXISTS ix_stg_readings_loaded_at ON staging.stg_readings (loaded_at);

-- ------------------------------------------------------------------ lecturas (particionada por año)
CREATE TABLE IF NOT EXISTS dw.fact_readings (
    station_key          integer     NOT NULL REFERENCES dw.dim_station,
    reading_ts_utc       timestamptz NOT NULL,
    reading_id           uuid        NOT NULL,
    reading_ts_local     timestamp   NOT NULL,
    date_key             integer     NOT NULL REFERENCES dw.dim_date,
    time_key             smallint    NOT NULL REFERENCES dw.dim_time,
    temperature_c        real,
    humidity_pct         real,
    wind_speed_kmh       real,
    wind_direction_deg   real,
    pressure_hpa         real,
    precipitation_mm     real,
    visibility_km        real,
    uv_index             real,
    dq_null_measurement  boolean     NOT NULL DEFAULT false,
    is_station_outlier   boolean     NOT NULL DEFAULT false,
    run_id               text        NOT NULL REFERENCES meta.pipeline_runs,
    loaded_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station_key, reading_ts_utc)         -- clave natural: hace la carga idempotente
) PARTITION BY RANGE (reading_ts_utc);

DO $$
DECLARE y int;
BEGIN
    FOR y IN 2019..2030 LOOP
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS dw.fact_readings_%s PARTITION OF dw.fact_readings FOR VALUES FROM (%L) TO (%L)',
            y, make_timestamptz(y, 1, 1, 0, 0, 0, 'UTC'), make_timestamptz(y + 1, 1, 1, 0, 0, 0, 'UTC'));
    END LOOP;
END $$;
CREATE INDEX IF NOT EXISTS ix_fact_readings_date ON dw.fact_readings (date_key);

-- ------------------------------------------------------------------ eventos (estado actual)
CREATE TABLE IF NOT EXISTS dw.fact_events (
    event_key            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id             uuid        NOT NULL UNIQUE,
    event_type_key       integer     NOT NULL REFERENCES dw.dim_event_type,
    severity_key         integer     NOT NULL REFERENCES dw.dim_severity,
    road_key             integer     NOT NULL DEFAULT 0 REFERENCES dw.dim_road,
    zone_key             integer     NOT NULL REFERENCES dw.dim_zone,
    nearest_station_key  integer     NOT NULL REFERENCES dw.dim_station,   -- une eventos y meteorología en Power BI
    cascade_key          integer     REFERENCES dw.dim_cascade,            -- NULL = no forma parte de una cascada
    cascade_position     smallint,
    date_key             integer     NOT NULL REFERENCES dw.dim_date,      -- fecha local de inicio
    time_key             smallint    NOT NULL REFERENCES dw.dim_time,      -- hora local de inicio
    started_at_utc       timestamptz NOT NULL,
    started_at_local     timestamp   NOT NULL,
    resolved_at_utc      timestamptz,                                       -- fin PREVISTO mientras is_active
    resolved_at_local    timestamp,
    is_active            boolean     NOT NULL,
    duration_h           double precision,                                  -- solo cuando está resuelto
    latitude             double precision NOT NULL CHECK (latitude  BETWEEN 12.0 AND 13.0),
    longitude            double precision NOT NULL CHECK (longitude BETWEEN -70.5 AND -69.5),
    radius_m             real,
    geom                 geography(Point, 4326) NOT NULL,
    path_geom            geography(LineString, 4326),
    title                text,
    description          text,
    road_id              uuid,                                              -- se conserva aunque la carretera no esté en el inventario
    kafka_published      boolean,
    is_cascade_candidate boolean     NOT NULL DEFAULT false,
    road_unresolved      boolean     NOT NULL DEFAULT false,
    road_missing         boolean     NOT NULL DEFAULT false,
    version_no           integer     NOT NULL,
    observed_at          timestamptz NOT NULL,
    run_id               text        NOT NULL REFERENCES meta.pipeline_runs,
    loaded_at            timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ix_fact_events_date    ON dw.fact_events (date_key);
CREATE INDEX IF NOT EXISTS ix_fact_events_type    ON dw.fact_events (event_type_key, severity_key);
CREATE INDEX IF NOT EXISTS ix_fact_events_road    ON dw.fact_events (road_key);
CREATE INDEX IF NOT EXISTS ix_fact_events_cascade ON dw.fact_events (cascade_key) WHERE cascade_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS gx_fact_events         ON dw.fact_events USING gist (geom);

-- ------------------------------------------------------------------ historial de eventos (una fila por versión)
CREATE TABLE IF NOT EXISTS dw.fact_event_history (
    history_key        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_key          bigint      NOT NULL REFERENCES dw.fact_events,
    version_no         integer     NOT NULL,
    valid_from         timestamptz NOT NULL,          -- cuándo se OBSERVÓ esta versión (la API no dice cuándo cambió)
    valid_to           timestamptz,
    is_current         boolean     NOT NULL,
    resolved_at_utc    timestamptz,
    resolved_at_local  timestamp,
    is_active          boolean     NOT NULL,
    duration_h         double precision,
    severity_key       integer     REFERENCES dw.dim_severity,
    run_id             text        NOT NULL REFERENCES meta.pipeline_runs,
    loaded_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_dw_event_history_version UNIQUE (event_key, version_no));
CREATE UNIQUE INDEX IF NOT EXISTS ux_dw_event_history_current ON dw.fact_event_history (event_key) WHERE is_current;

-- ------------------------------------------------------------------ servicios/refugios más cercanos a cada evento
CREATE TABLE IF NOT EXISTS dw.fact_event_nearest_poi (
    event_key    bigint   NOT NULL REFERENCES dw.fact_events,
    poi_key      integer  NOT NULL REFERENCES dw.dim_poi,
    poi_rank     smallint NOT NULL CHECK (poi_rank >= 1),
    distance_m   double precision NOT NULL CHECK (distance_m >= 0),
    PRIMARY KEY (event_key, poi_key));

-- ------------------------------------------------------------------ vista para Power BI
-- Agregado diario: el ciclo horario de temperatura está en duda (ver docs/transformacion.md §7), los diarios sí valen.
CREATE OR REPLACE VIEW dw.vw_readings_daily AS
SELECT date_key, station_key,
       count(*)                                                    AS n_readings,
       avg(temperature_c)                                          AS temperature_avg_c,
       max(temperature_c)                                          AS temperature_max_c,
       avg(humidity_pct)                                           AS humidity_avg_pct,
       max(wind_speed_kmh)                                         AS wind_speed_max_kmh,
       min(pressure_hpa) FILTER (WHERE NOT is_station_outlier)     AS pressure_min_hpa,
       sum(precipitation_mm)                                       AS precipitation_total_mm,
       count(*) FILTER (WHERE is_station_outlier)                  AS n_station_outliers
FROM dw.fact_readings
GROUP BY date_key, station_key;
