-- Fuentes externas. Idempotente. Se numera 05 para dejar 03 y 04 al modelo (D).
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE EXTENSION IF NOT EXISTS postgis;

-- Respuesta original de cada fuente externa. Una descarga idéntica no se repite: solo
-- se actualiza checked_at.
CREATE TABLE IF NOT EXISTS raw.ext_downloads (
    download_id    bigserial   PRIMARY KEY,
    source         text        NOT NULL CHECK (source IN ('osm', 'calendar')),
    url            text        NOT NULL,
    license        text        NOT NULL,
    request        text        NOT NULL,
    record_count   integer     NOT NULL,
    payload        jsonb       NOT NULL,
    payload_sha256 text        NOT NULL,
    downloaded_at  timestamptz NOT NULL DEFAULT now(),
    checked_at     timestamptz NOT NULL DEFAULT now(),
    run_id         text        NOT NULL,
    UNIQUE (source, payload_sha256));

-- Interfaz limpia para el resto del pipeline: siempre la última copia comprobada.
CREATE OR REPLACE VIEW staging.stg_ext_osm_pois AS
WITH last AS (SELECT * FROM raw.ext_downloads WHERE source = 'osm'
              ORDER BY checked_at DESC, download_id DESC LIMIT 1)
SELECT e ->> 'osm_id'                       AS osm_id,
       e ->> 'category'                     AS category,
       e ->> 'name'                         AS name,
       (e ->> 'latitude')::double precision  AS latitude,
       (e ->> 'longitude')::double precision AS longitude,
       ST_SetSRID(ST_MakePoint((e ->> 'longitude')::double precision,
                               (e ->> 'latitude')::double precision), 4326) AS geom,
       'osm'::text AS source, last.run_id, last.downloaded_at AS loaded_at
  FROM last, jsonb_array_elements(last.payload -> 'records') AS e;

-- Solo las fechas especiales: las que no aparecen aquí no son festivo ni Carnaval.
CREATE OR REPLACE VIEW staging.stg_ext_calendar AS
WITH last AS (SELECT * FROM raw.ext_downloads WHERE source = 'calendar'
              ORDER BY checked_at DESC, download_id DESC LIMIT 1)
SELECT (e ->> 'date')::date           AS calendar_date,
       e ->> 'name'                   AS holiday_name,
       (e ->> 'is_holiday')::boolean  AS is_holiday,
       (e ->> 'is_carnival')::boolean AS is_carnival,
       'python-holidays'::text AS source, last.run_id, last.downloaded_at AS loaded_at
  FROM last, jsonb_array_elements(last.payload -> 'records') AS e;
