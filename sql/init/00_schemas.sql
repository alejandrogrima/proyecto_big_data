-- Se ejecuta automáticamente la PRIMERA vez que Docker crea la base de datos.
-- Crea la extensión espacial y las cinco capas del pipeline.
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS meta;        -- ejecuciones, watermarks, resultados de calidad
CREATE SCHEMA IF NOT EXISTS raw;         -- respuestas originales de la API y de las fuentes externas
CREATE SCHEMA IF NOT EXISTS staging;     -- datos limpios y tipados
CREATE SCHEMA IF NOT EXISTS quarantine;  -- registros rechazados + motivo
CREATE SCHEMA IF NOT EXISTS dw;          -- modelo en estrella para Power BI
