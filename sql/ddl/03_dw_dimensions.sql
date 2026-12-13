-- =====================================================================
-- Fase 2 · Tarea 5 (Persona D): esquema dw · DIMENSIONES del modelo en estrella
-- Idempotente (IF NOT EXISTS / ON CONFLICT): apply_ddl() lo ejecuta en cada arranque.
-- Requiere 01_meta_raw.sql (meta.pipeline_runs). Los hechos están en 04_dw_facts.sql.
--
-- Convenciones (las del equipo): inglés, snake_case, *_utc (timestamptz) y *_local (hora de Aruba,
-- sin zona), run_id y loaded_at en las tablas con datos. *_key = clave subrogada;
-- la clave natural de la API se conserva con UNIQUE (es lo que hace idempotente la carga).
-- =====================================================================
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS dw;

-- ------------------------------------------------------------------ meta de la carga al dw
CREATE TABLE IF NOT EXISTS meta.dw_watermarks (     -- hasta dónde se ha cargado cada hecho grande
    name           text PRIMARY KEY,                 -- 'fact_readings'
    last_loaded_at timestamptz NOT NULL,             -- máximo staging.loaded_at ya procesado
    run_id         text NOT NULL,
    updated_at     timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS meta.dw_load_steps (     -- qué hizo cada paso en cada ejecución (para el informe de calidad)
    run_id         text NOT NULL REFERENCES meta.pipeline_runs (run_id) ON DELETE CASCADE,
    step           text NOT NULL,
    rows_affected  bigint NOT NULL,                  -- filas insertadas o modificadas por el paso
    rows_expected  bigint,                           -- filas de staging que debían llegar (solo hechos)
    rows_present   bigint,                           -- de esas, cuántas están en dw tras la carga
    seconds        numeric(10, 2) NOT NULL,
    PRIMARY KEY (run_id, step));

-- ------------------------------------------------------------------ dimensiones estáticas
CREATE TABLE IF NOT EXISTS dw.dim_date (             -- fecha LOCAL de Aruba
    date_key    integer  PRIMARY KEY,                -- AAAAMMDD
    full_date   date     NOT NULL UNIQUE,
    year        smallint NOT NULL,
    quarter     smallint NOT NULL,
    month       smallint NOT NULL,
    month_name  text     NOT NULL,
    day         smallint NOT NULL,
    iso_dow     smallint NOT NULL,                   -- 1 = lunes ... 7 = domingo
    day_name    text     NOT NULL,
    is_weekend  boolean  NOT NULL);

CREATE TABLE IF NOT EXISTS dw.dim_time (             -- hora local del día
    time_key         smallint PRIMARY KEY CHECK (time_key BETWEEN 0 AND 23),
    part_of_day      text     NOT NULL,              -- night / morning / afternoon / evening
    is_working_hours boolean  NOT NULL);

-- ------------------------------------------------------------------ dimensiones con origen en staging
CREATE TABLE IF NOT EXISTS dw.dim_zone (             -- zona de análisis = distrito de la estación más cercana
    zone_key  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    district  text NOT NULL UNIQUE);

CREATE TABLE IF NOT EXISTS dw.dim_station (
    station_key  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id   uuid NOT NULL UNIQUE,
    code         text NOT NULL,
    name         text NOT NULL,
    zone_key     integer NOT NULL REFERENCES dw.dim_zone,
    latitude     double precision NOT NULL,
    longitude    double precision NOT NULL,
    elevation_m  double precision,
    is_active    boolean NOT NULL,
    geom         geography(Point, 4326) NOT NULL,
    run_id       text REFERENCES meta.pipeline_runs,
    loaded_at    timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS gx_dim_station ON dw.dim_station USING gist (geom);

CREATE TABLE IF NOT EXISTS dw.dim_event_type (
    event_type_key  integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type      text NOT NULL UNIQUE,
    primary_service text,                            -- HIPÓTESIS (ambulancia, bomberos, tráfico...): validar con el cliente
    run_id          text REFERENCES meta.pipeline_runs,
    loaded_at       timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS dw.dim_severity (
    severity_key   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    severity       text NOT NULL UNIQUE,
    severity_rank  smallint NOT NULL CHECK (severity_rank >= 0),   -- 1 = low ... 4 = critical; 0 = desconocida (para ordenar en Power BI)
    run_id         text REFERENCES meta.pipeline_runs,
    loaded_at      timestamptz NOT NULL DEFAULT now());

CREATE TABLE IF NOT EXISTS dw.dim_road (
    road_key           integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    road_id            uuid UNIQUE,                  -- NULL solo en las dos filas especiales
    name               text,
    road_type          text NOT NULL DEFAULT 'n/a',
    lanes              smallint,
    speed_limit_kmh    smallint,
    length_m           double precision,
    is_speed_atypical  boolean NOT NULL DEFAULT false,
    is_length_mismatch boolean NOT NULL DEFAULT false,
    geom               geography(LineString, 4326),
    run_id             text REFERENCES meta.pipeline_runs,
    loaded_at          timestamptz NOT NULL DEFAULT now());
-- 0 = el evento no es de carretera (nulo estructural) · -1 = road_id que no está en el inventario
INSERT INTO dw.dim_road (road_key, name) OVERRIDING SYSTEM VALUE
VALUES (0, 'Not applicable'), (-1, 'Not in road inventory')
ON CONFLICT (road_key) DO NOTHING;
CREATE INDEX IF NOT EXISTS gx_dim_road ON dw.dim_road USING gist (geom);

CREATE TABLE IF NOT EXISTS dw.dim_poi (
    poi_key          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    poi_id           uuid NOT NULL UNIQUE,
    name             text NOT NULL,
    poi_type         text NOT NULL,
    poi_type_label   text,
    address          text,
    capacity         integer,
    is_name_numeric  boolean NOT NULL DEFAULT false,
    latitude         double precision NOT NULL,
    longitude        double precision NOT NULL,
    geom             geography(Point, 4326) NOT NULL,
    run_id           text REFERENCES meta.pipeline_runs,
    loaded_at        timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS gx_dim_poi ON dw.dim_poi USING gist (geom);
CREATE INDEX IF NOT EXISTS ix_dim_poi_type ON dw.dim_poi (poi_type);

-- Cascada = eventos con segundos <> 0 encadenados con menos de 2 h (criterio de la Fase 1,
-- que calcula la vista staging.v_event_cascades). Clave natural: inicio del primer evento
-- (el cascade_id de la vista cambia si llegan eventos antiguos; este inicio no).
CREATE TABLE IF NOT EXISTS dw.dim_cascade (
    cascade_key            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_event_start_utc  timestamptz NOT NULL UNIQUE,
    last_event_start_utc   timestamptz NOT NULL,
    n_events               smallint NOT NULL CHECK (n_events >= 2),
    rule                   text NOT NULL,
    run_id                 text REFERENCES meta.pipeline_runs,
    loaded_at              timestamptz NOT NULL DEFAULT now());

-- ------------------------------------------------------------------ semillas (idempotentes)
INSERT INTO dw.dim_date
SELECT to_char(d, 'YYYYMMDD')::int, d::date,
       extract(year FROM d), extract(quarter FROM d), extract(month FROM d),
       (ARRAY['January','February','March','April','May','June','July','August','September','October','November','December'])[extract(month FROM d)],
       extract(day FROM d), extract(isodow FROM d),
       (ARRAY['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'])[extract(isodow FROM d)],
       extract(isodow FROM d) >= 6
FROM generate_series('2019-01-01'::date, '2031-12-31'::date, interval '1 day') AS d
ON CONFLICT (date_key) DO NOTHING;

INSERT INTO dw.dim_time
SELECT h,
       CASE WHEN h < 6 THEN 'night' WHEN h < 12 THEN 'morning' WHEN h < 20 THEN 'afternoon' ELSE 'evening' END,
       h BETWEEN 7 AND 17
FROM generate_series(0, 23) AS h
ON CONFLICT (time_key) DO NOTHING;

INSERT INTO dw.dim_severity (severity, severity_rank)
VALUES ('low', 1), ('medium', 2), ('high', 3), ('critical', 4)
ON CONFLICT (severity) DO NOTHING;

INSERT INTO dw.dim_event_type (event_type, primary_service) VALUES
    ('accident', 'traffic + ambulance'), ('construction', 'traffic'), ('fire', 'fire brigade'),
    ('flood', 'civil protection'), ('hazmat_spill', 'fire brigade'), ('lane_closure', 'traffic'),
    ('medical_emergency', 'ambulance'), ('power_outage', 'infrastructure'),
    ('public_event', 'traffic + security'), ('storm', 'civil protection')
ON CONFLICT (event_type) DO NOTHING;
