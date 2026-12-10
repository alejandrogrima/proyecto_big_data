# Modelo de datos: staging → dw (Tarea 5)

Responsable: Persona D. Entrada: `staging.*` (Persona B). Salida: esquema `dw` (modelo en estrella para Power BI). Código: `sql/ddl/03_dw_dimensions.sql`, `sql/ddl/04_dw_facts.sql`, `sql/load/*.sql`, `src/load/`.

## 1. Diagrama

```mermaid
erDiagram
    dim_date ||--o{ fact_events : date_key
    dim_time ||--o{ fact_events : time_key
    dim_event_type ||--o{ fact_events : event_type_key
    dim_severity ||--o{ fact_events : severity_key
    dim_road ||--o{ fact_events : road_key
    dim_zone ||--o{ fact_events : zone_key
    dim_station ||--o{ fact_events : nearest_station_key
    dim_cascade |o--o{ fact_events : cascade_key
    fact_events ||--o{ fact_event_history : event_key
    dim_severity |o--o{ fact_event_history : severity_key
    fact_events ||--o{ fact_event_nearest_poi : event_key
    dim_poi ||--o{ fact_event_nearest_poi : poi_key
    dim_station ||--o{ fact_readings : station_key
    dim_date ||--o{ fact_readings : date_key
    dim_time ||--o{ fact_readings : time_key
    dim_zone ||--o{ dim_station : zone_key
```

La estación más cercana (`nearest_station_key`) es el puente entre eventos y meteorología: no hay clave común en la API.

## 2. Tablas de hechos y grano

| Tabla | Grano (una fila por…) | Clave | Filas aprox. |
|---|---|---|---|
| `fact_readings` | lectura de una estación en un instante (5 min) | PK natural `(station_key, reading_ts_utc)`; particionada por año | 8,7 M |
| `fact_events` | evento (estado actual) | `event_key` (subrogada), `event_id` único | decenas de miles |
| `fact_event_history` | versión de un evento (SCD2) | `(event_key, version_no)`; una sola `is_current` por evento | ≥ eventos |
| `fact_event_nearest_poi` | evento × uno de sus N servicios/refugios más cercanos | `(event_key, poi_key)` | eventos × N |

## 3. Dimensiones

`dim_date` (fecha local), `dim_time` (hora local), `dim_zone` (distrito), `dim_station`, `dim_event_type`, `dim_severity`, `dim_road`, `dim_poi`, `dim_cascade`.

- `dim_road` tiene dos filas fijas: **0** = el evento no es de carretera, **−1** = el `road_id` no está en el inventario (se conserva en `fact_events.road_id`).
- `dim_event_type.primary_service` es una **hipótesis** de trabajo (a validar con el cliente).
- `dim_zone` = distrito de la estación más cercana al evento (los eventos no traen distrito).

## 4. Decisiones

| Decisión | Motivo |
|---|---|
| Claves subrogadas en dimensiones; clave natural `UNIQUE` | Idempotencia: `INSERT … ON CONFLICT` sobre la clave natural |
| `fact_readings` con PK natural y particiones anuales | 8,7 M de filas: índices pequeños, sin clave subrogada que no aporta |
| Hora UTC **y** local en los hechos; `date_key`/`time_key` sobre la hora **local** | Los análisis de negocio son en hora de Aruba; UTC queda para unir y comparar |
| Cascadas: `dim_cascade` con clave natural = inicio del primer evento | El `cascade_id` de la vista de staging cambia si llegan eventos antiguos |
| Historial de eventos: lo construye staging (SCD2); dw lo copia | Una única fuente de verdad. Limitación: `valid_from` es cuándo se **observó**, no cuándo cambió |
| Pocas restricciones `CHECK` sobre las medidas | Los rangos los valida staging (cuarentena); un CHECK más estricto haría fallar toda la carga |
| Carga incremental de lecturas con marca `staging.loaded_at` (`meta.dw_watermarks`) | Solo se mueve lo nuevo; en `full`/`seed` se recarga todo |

## 5. Carga

Una transacción por ejecución, en este orden: dimensiones → eventos e historial → lecturas → servicios cercanos → cuadre de recuentos. Si algún evento, versión o lectura de staging no llega al dw, la carga **falla** y no queda nada a medias. Cada paso se registra en `meta.dw_load_steps` (`rows_affected`, `rows_expected`, `rows_present`, `seconds`).

Idempotencia verificada con tests: dos cargas seguidas dejan los mismos recuentos; un evento que cambia añade una versión y cierra la anterior.

## 6. Para la Persona C (calidad)

Nombres estables: `dw.fact_readings`, `dw.fact_events`, `dw.fact_event_history`, `dw.fact_event_nearest_poi`, `dw.dim_*`, vista `dw.vw_readings_daily`. Los recuentos staging ↔ dw de cada ejecución están en `meta.dw_load_steps` (pasos `fact_readings`, `fact_events`, `fact_event_history_insert`).

## 7. Pendientes

- Diccionario columna a columna (se puede generar desde `information_schema` y completar a mano).
- `dim_date` sin festivos (necesita una fuente externa).
- Tipos de POI de `config/load.json` (`hospital`, `shelter`) a confirmar con `/pois/types`; si no hay parques de bomberos o policía, hay que traerlos de una fuente externa.
