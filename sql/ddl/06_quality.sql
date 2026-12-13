-- Calidad automatizada. Idempotente.
CREATE SCHEMA IF NOT EXISTS meta;

CREATE TABLE IF NOT EXISTS meta.quality_results (   -- una fila por control y ejecución
    run_id      text        NOT NULL,
    check_id    text        NOT NULL,
    dimension   text        NOT NULL,
    layer       text        NOT NULL,
    description text        NOT NULL,
    severity    text        NOT NULL CHECK (severity IN ('error', 'warning')),
    status      text        NOT NULL CHECK (status IN ('passed', 'failed', 'skipped')),
    violations  bigint,
    total       bigint,
    checked_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, check_id));
