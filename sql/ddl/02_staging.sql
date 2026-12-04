-- Fase 2 · Tarea 3 (Persona B): capa staging, cuarentena y meta de la transformación.
-- Idempotente: se puede ejecutar varias veces (python -m src.transform --init-db).
-- Requiere que 01_meta_raw.sql (Persona A) se haya aplicado antes.
-- Convenciones del documento de propuestas: inglés, snake_case, *_utc (timestamptz) y
-- *_local (hora de Aruba, timestamp SIN zona), run_id y loaded_at en todas las tablas.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS quarantine;

-- ------------------------------------------------------------------ meta
CREATE TABLE IF NOT EXISTS meta.stage_watermarks (
    name             text PRIMARY KEY,               -- stations, pois, roads, poi_types, road_types, readings, events
    last_response_id bigint NOT NULL,                -- última respuesta de raw.api_responses ya transformada
    updated_at       timestamptz NOT NULL DEFAULT now(),
    run_id           text NOT NULL);

CREATE TABLE IF NOT EXISTS meta.transform_runs (
    run_id        text PRIMARY KEY,
    mode          text NOT NULL CHECK (mode IN ('full', 'incremental')),
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    status        text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'success', 'partial', 'failed')),
    args          jsonb,
    error_summary text);

CREATE TABLE IF NOT EXISTS meta.rule_catalog (       -- = tabla de trazabilidad (problema -> regla -> función -> test)
    rule_id    text PRIMARY KEY,
    entity     text NOT NULL,
    action     text NOT NULL CHECK (action IN ('QUARANTINE', 'FLAG', 'CORRECT', 'DERIVE', 'DOCUMENT')),
    title      text NOT NULL,
    problem    text NOT NULL,
    function   text NOT NULL,
    test       text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS meta.rule_results (       -- registros afectados por cada regla en cada ejecución
    run_id           text NOT NULL,
    rule_id          text NOT NULL,
    entity           text NOT NULL,
    records_affected bigint NOT NULL,
    PRIMARY KEY (run_id, rule_id));

CREATE TABLE IF NOT EXISTS meta.transform_entities ( -- cuadre de recuentos: records_in = staged + skipped_existing + quarantined
    run_id              text NOT NULL,
    entity              text NOT NULL,
    status              text NOT NULL,
    responses           integer NOT NULL DEFAULT 0,
    records_in          bigint NOT NULL DEFAULT 0,
    staged              bigint NOT NULL DEFAULT 0,
    skipped_existing    bigint NOT NULL DEFAULT 0,
    quarantined         bigint NOT NULL DEFAULT 0,
    moved_to_quarantine bigint NOT NULL DEFAULT 0,
    ignored_conflicts   bigint NOT NULL DEFAULT 0,
    error               text,
    PRIMARY KEY (run_id, entity));

CREATE TABLE IF NOT EXISTS meta.diagnostics (        -- zona horaria y ciclo diario (--diagnose)
    diagnostic_id bigserial PRIMARY KEY,
    run_id        text NOT NULL,
    name          text NOT NULL,
    result        jsonb NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now());

-- --------------------------------------------------------------- staging
CREATE TABLE IF NOT EXISTS staging.stg_poi_types (
    value text PRIMARY KEY, label text,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS staging.stg_road_types (
    value text PRIMARY KEY, label text,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS staging.stg_stations (
    station_id   uuid PRIMARY KEY,
    name         text NOT NULL,
    code         text NOT NULL,
    latitude     double precision NOT NULL,
    longitude    double precision NOT NULL,
    elevation_m  double precision,
    district     text,
    is_active    boolean NOT NULL,
    geom         geometry(Point, 4326) NOT NULL,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS staging.stg_pois (
    poi_id          uuid PRIMARY KEY,
    name            text NOT NULL,
    type            text NOT NULL,
    latitude        double precision NOT NULL,
    longitude       double precision NOT NULL,
    address         text,                                  -- '' -> NULL (R-POI-03)
    capacity        integer,
    geom            geometry(Point, 4326) NOT NULL,
    is_name_numeric boolean NOT NULL DEFAULT false,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS staging.stg_roads (
    road_id            uuid PRIMARY KEY,
    name               text,
    road_type          text NOT NULL,
    start_lat          double precision NOT NULL,
    start_lon          double precision NOT NULL,
    end_lat            double precision NOT NULL,
    end_lon            double precision NOT NULL,
    lanes              smallint NOT NULL,
    speed_limit_kmh    smallint NOT NULL,
    length_m           double precision NOT NULL,
    geom               geometry(LineString, 4326) NOT NULL,  -- [lon, lat] (R-ROAD-04)
    is_speed_atypical  boolean NOT NULL DEFAULT false,
    is_length_mismatch boolean NOT NULL DEFAULT false,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS staging.stg_readings (
    reading_id           uuid PRIMARY KEY,
    station_id           uuid NOT NULL,
    ts_utc               timestamptz NOT NULL,
    ts_local             timestamp NOT NULL,                  -- hora de Aruba, sin zona
    temperature_c        real,
    humidity_pct         real,
    wind_speed_kmh       real,
    wind_direction_deg   real,
    pressure_hpa         real,
    precipitation_mm     real,
    visibility_km        real,
    uv_index             real,
    dq_null_measurement  boolean NOT NULL DEFAULT false,      -- R-READ-06
    is_station_outlier   boolean NOT NULL DEFAULT false,      -- R-READ-08
    run_id text NOT NULL, source_response_id bigint NOT NULL, loaded_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_stg_readings_station_ts UNIQUE (station_id, ts_utc));
CREATE INDEX IF NOT EXISTS ix_stg_readings_ts ON staging.stg_readings (ts_utc);

CREATE TABLE IF NOT EXISTS staging.stg_events (
    event_id             uuid PRIMARY KEY,
    type                 text NOT NULL,
    severity             text NOT NULL,
    title                text,
    description          text,
    latitude             double precision NOT NULL,
    longitude            double precision NOT NULL,
    radius_m             real,
    geom                 geometry(Point, 4326) NOT NULL,
    path_geom            geometry(LineString, 4326),            -- solo eventos de carretera
    road_id              uuid,                                  -- sin FK: puede no estar en el listado (road_unresolved)
    started_at_utc       timestamptz NOT NULL,
    started_at_local     timestamp NOT NULL,
    resolved_at_utc      timestamptz,                           -- fin PREVISTO mientras is_active
    resolved_at_local    timestamp,
    is_active            boolean NOT NULL,
    duration_h           double precision,                      -- solo cuando está resuelto
    kafka_published      boolean,
    is_cascade_candidate boolean NOT NULL DEFAULT false,
    road_unresolved      boolean NOT NULL DEFAULT false,
    road_missing         boolean NOT NULL DEFAULT false,
    version_no           integer NOT NULL,
    observed_at          timestamptz NOT NULL,                  -- extracted_at de la versión vigente
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ix_stg_events_started ON staging.stg_events (started_at_utc);
CREATE INDEX IF NOT EXISTS ix_stg_events_road ON staging.stg_events (road_id);
CREATE INDEX IF NOT EXISTS ix_stg_events_active ON staging.stg_events (is_active) WHERE is_active;

CREATE TABLE IF NOT EXISTS staging.stg_event_history (       -- SCD2: una fila por versión
    history_id        bigserial PRIMARY KEY,
    event_id          uuid NOT NULL,
    version_no        integer NOT NULL,
    valid_from        timestamptz NOT NULL,                   -- cuándo se observó esta versión
    valid_to          timestamptz,
    is_current        boolean NOT NULL,
    resolved_at_utc   timestamptz,
    resolved_at_local timestamp,
    is_active         boolean NOT NULL,
    duration_h        double precision,
    severity          text,
    run_id text NOT NULL, source_response_id bigint, loaded_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ux_event_history_version UNIQUE (event_id, version_no));
CREATE UNIQUE INDEX IF NOT EXISTS ux_event_history_current ON staging.stg_event_history (event_id) WHERE is_current;

-- Índices espaciales (los usa la Persona C/D para distancias a servicios)
CREATE INDEX IF NOT EXISTS gx_stg_stations ON staging.stg_stations USING gist (geom);
CREATE INDEX IF NOT EXISTS gx_stg_pois ON staging.stg_pois USING gist (geom);
CREATE INDEX IF NOT EXISTS gx_stg_roads ON staging.stg_roads USING gist (geom);
CREATE INDEX IF NOT EXISTS gx_stg_events ON staging.stg_events USING gist (geom);

-- Cascadas: eventos con segundos != 0 encadenados con menos de 2 h entre sí (criterio de la Fase 1)
CREATE OR REPLACE VIEW staging.v_event_cascades AS
SELECT event_id, type, severity, started_at_utc,
       SUM(is_new) OVER (ORDER BY started_at_utc, event_id) AS cascade_id
  FROM (SELECT event_id, type, severity, started_at_utc,
               CASE WHEN LAG(started_at_utc) OVER (ORDER BY started_at_utc, event_id) IS NULL
                      OR started_at_utc - LAG(started_at_utc) OVER (ORDER BY started_at_utc, event_id) > interval '2 hours'
                    THEN 1 ELSE 0 END AS is_new
          FROM staging.stg_events WHERE is_cascade_candidate) e;

-- ------------------------------------------------------------ quarantine
-- Una tabla por entidad: registro ORIGINAL + rule_id + motivo + run_id. Nada se descarta en silencio.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['stations', 'pois', 'roads', 'readings', 'events'] LOOP
        EXECUTE format('CREATE TABLE IF NOT EXISTS quarantine.%I (
                quarantine_id      bigserial PRIMARY KEY,
                source_record_id   text NOT NULL,
                rule_id            text NOT NULL,
                reason             text NOT NULL,
                payload            jsonb NOT NULL,
                source_response_id bigint,
                run_id             text NOT NULL,
                quarantined_at     timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT %I UNIQUE (source_record_id, rule_id))', t, 'ux_q_' || t);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON quarantine.%I (rule_id)', 'ix_q_rule_' || t, t);
    END LOOP;
END $$;
