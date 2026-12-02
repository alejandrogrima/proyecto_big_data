-- Tablas de control del pipeline.
-- Todos los ficheros de sql/ddl/ se ejecutan en orden alfabético al arrancar main.py,
-- así que deben poder ejecutarse varias veces sin error (CREATE ... IF NOT EXISTS).

CREATE SCHEMA IF NOT EXISTS meta;

-- Una fila por ejecución del pipeline (el "número de lote").
CREATE TABLE IF NOT EXISTS meta.pipeline_runs (
    run_id        BIGSERIAL PRIMARY KEY,
    mode          TEXT        NOT NULL CHECK (mode IN ('full', 'incremental', 'seed')),
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT        NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'success', 'failed')),
    error_message TEXT
);

-- Pendiente (A): meta.watermarks
-- Pendiente (C): meta.quality_results
