-- =====================================================================
-- Aruba · Fase 2 · Esquemas meta y raw (bloque de extracción, Persona A)
-- Idempotente: se puede ejecutar tantas veces como se quiera.
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS meta;
CREATE SCHEMA IF NOT EXISTS raw;

-- ---------------------------------------------------------------------
-- meta.pipeline_runs: una fila por ejecución del pipeline (log de la Tarea 2)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta.pipeline_runs (
    run_id          text PRIMARY KEY,
    mode            text        NOT NULL CHECK (mode IN ('full', 'incremental', 'seed')),
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    status          text        NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'success', 'partial', 'failed')),
    args            jsonb       NOT NULL DEFAULT '{}'::jsonb,
    requests        integer     NOT NULL DEFAULT 0,
    http_retries    integer     NOT NULL DEFAULT 0,
    records         bigint      NOT NULL DEFAULT 0,
    errors          integer     NOT NULL DEFAULT 0,
    error_summary   text
);

-- ---------------------------------------------------------------------
-- meta.run_endpoints: registros extraídos y errores por endpoint y ejecución
-- entity = '*' para endpoints sin partición; station_id para las lecturas
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta.run_endpoints (
    run_id            text        NOT NULL REFERENCES meta.pipeline_runs (run_id) ON DELETE CASCADE,
    endpoint          text        NOT NULL,
    entity            text        NOT NULL DEFAULT '*',
    status            text        NOT NULL,
    requests          integer     NOT NULL DEFAULT 0,
    records           bigint      NOT NULL DEFAULT 0,
    responses_new     integer     NOT NULL DEFAULT 0,  -- filas nuevas en raw (las idénticas no se repiten)
    windows_ok        integer     NOT NULL DEFAULT 0,
    windows_split     integer     NOT NULL DEFAULT 0,
    windows_saturated integer     NOT NULL DEFAULT 0,
    unique_ids        integer,                          -- inventario: ids únicos obtenidos
    expected_total    integer,                          -- inventario: 'total' que anuncia la API
    watermark_before  timestamptz,
    watermark_after   timestamptz,
    errors            jsonb       NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (run_id, endpoint, entity)
);

-- ---------------------------------------------------------------------
-- meta.run_errors: detalle de cada error (una fila por petición fallida)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta.run_errors (
    error_id     bigserial   PRIMARY KEY,
    run_id       text        NOT NULL REFERENCES meta.pipeline_runs (run_id) ON DELETE CASCADE,
    endpoint     text        NOT NULL,
    entity       text        NOT NULL DEFAULT '*',
    window_from  timestamptz,
    window_to    timestamptz,
    http_status  integer,
    attempts     integer,
    message      text        NOT NULL,
    occurred_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- meta.watermarks: hasta dónde se ha cargado cada serie (sustituye a estado.json)
-- last_loaded_to es EXCLUSIVO: lo siguiente a pedir empieza exactamente ahí.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta.watermarks (
    endpoint        text        NOT NULL,
    entity          text        NOT NULL DEFAULT '*',
    last_loaded_to  timestamptz NOT NULL,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    run_id          text        NOT NULL,
    PRIMARY KEY (endpoint, entity)
);

-- ---------------------------------------------------------------------
-- raw.api_responses: la respuesta JSON tal cual, una fila por petición
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.api_responses (
    response_id     bigserial   PRIMARY KEY,
    run_id          text        NOT NULL REFERENCES meta.pipeline_runs (run_id),
    source          text        NOT NULL DEFAULT 'api' CHECK (source IN ('api', 'seed')),
    endpoint        text        NOT NULL,          -- stations, pois, roads, readings, events, event_detail...
    entity          text        NOT NULL DEFAULT '*',
    request_url     text        NOT NULL,
    request_params  jsonb       NOT NULL DEFAULT '{}'::jsonb,
    window_from     timestamptz,                   -- inicio de la ventana (incluido)
    window_to       timestamptz,                   -- fin de la ventana (EXCLUIDO)
    page            integer,                       -- inventario: nº de página dentro de la pasada
    page_size       integer,                       -- inventario: limit usado en esa pasada
    http_status     integer     NOT NULL,
    attempts        integer     NOT NULL DEFAULT 1,
    elapsed_ms      integer,
    extracted_at    timestamptz NOT NULL,
    record_count    integer     NOT NULL,
    saturated       boolean     NOT NULL DEFAULT false,  -- llegó al tope incluso con la ventana mínima
    payload         jsonb       NOT NULL,
    payload_sha256  text        NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (window_to IS NULL OR window_from < window_to)
);

-- Idempotencia: la misma respuesta para la misma petición no se guarda dos veces.
-- Si el contenido cambia (p. ej. un evento activo cambia su fin previsto), sí entra
-- una fila nueva: es una nueva versión que staging convierte en historial SCD2.
CREATE UNIQUE INDEX IF NOT EXISTS ux_api_responses_dedupe
    ON raw.api_responses (endpoint, entity, COALESCE(window_from, '-infinity'),
                          COALESCE(window_to, 'infinity'), COALESCE(page_size, 0),
                          COALESCE(page, 0), payload_sha256);

CREATE INDEX IF NOT EXISTS ix_api_responses_run      ON raw.api_responses (run_id);
CREATE INDEX IF NOT EXISTS ix_api_responses_endpoint ON raw.api_responses (endpoint, entity, window_from);
