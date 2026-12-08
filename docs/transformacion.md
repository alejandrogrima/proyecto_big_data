# Transformación: raw → staging (Tarea 3)

Responsable: Persona B. Entrada: `raw.api_responses` (Persona A). Salida: `staging.*`, `quarantine.*` y `meta.*` de transformación, que consumen la Persona C (controles de calidad) y la Persona D (modelo en estrella).

## 1. Qué hace

Por cada respuesta JSON nueva de raw: aplica las reglas de limpieza, escribe lo válido en staging, manda lo rechazado a cuarentena con el motivo y avanza su propio watermark, todo en una transacción. Si se corta, la siguiente ejecución sigue desde la última respuesta guardada.

| Entidad | Origen en raw | Destino |
|---|---|---|
| Estaciones, POIs, carreteras | `stations`, `pois`, `roads` (páginas) | `stg_stations`, `stg_pois`, `stg_roads` (SCD tipo 1: la última versión gana) |
| Catálogos de tipos | `poi_types`, `road_types` | `stg_poi_types`, `stg_road_types` |
| Lecturas | `readings` (una ventana por estación) | `stg_readings` |
| Eventos | `events` y `event_detail` | `stg_events` (estado actual) + `stg_event_history` (SCD2) |
| Rechazados | cualquiera | `quarantine.{stations,pois,roads,readings,events}` |

Orden de ejecución: inventario → lecturas → eventos (las reglas de integridad referencial consultan el inventario).

## 2. Decisiones aplicadas (documento de propuestas del 1/12)

| Decisión | Cómo se implementa |
|---|---|
| **Hora**: interpretar el timestamp en la zona del servidor, convertir a UTC y guardar también la hora local | La «Z» de la API se ignora. La marca de reloj se interpreta en `time.source_timezone` (por defecto `America/Aruba`, UTC−4 sin horario de verano) y da `ts_utc` (timestamptz) y `ts_local` (timestamp sin zona). Igual en eventos (`started_at_*`, `resolved_at_*`). |
| Comprobación de la hora | `--diagnose`: pico medio de UV por mes (debe caer hacia las 12–13 h locales). Solo cuentan los meses con datos en las 24 horas; los incompletos (como 2019-12, con una sola hora) se descartan y quedan en `months_skipped`. Si cambia entre invierno y verano, el servidor tiene horario de verano: se pone la zona correcta en `source_timezone` y se reprocesa con `--mode full`. |
| **Día duplicado**: quedarse con la serie coherente con el día anterior y el siguiente | `series.py`: se separan las dos series con programación dinámica (cadenas lo más suaves posible) y gana la que mejor encaja con la última lectura limpia anterior y la primera posterior. La otra va a cuarentena (`R-READ-07`). Se registra la confianza; por debajo de 0,10 avisa en el log. |
| **Ciclo de temperatura invertido**: comprobar si es un desfase de 12 h | `--diagnose` calcula la correlación con el UV con y sin desfase de 12 h y la guarda en `meta.diagnostics`. La humedad se evalúa al revés: si es correcta, es máxima de noche y su correlación con el UV es negativa. Con los datos reales, temperatura y humedad están las dos desfasadas. **El dato no se corrige** (ver §6). |
| **Presión extrema en una estación** | Se compara con la mediana de todas las estaciones en el mismo instante; si se desvía más de 5 hPa se marca `is_station_outlier` (`R-READ-08`). Fuera de rango físico → cuarentena (`R-READ-05`). |
| **Eventos activos**: `resolved_at` es el fin previsto | `is_active = true` y `duration_h` nulo hasta que se resuelve. Cada cambio de `resolved_at` o de estado crea una versión en `stg_event_history`. |
| **Orden de coordenadas** | Todo se normaliza a geometría PostGIS SRID 4326 con orden (lon, lat); se valida que cae en la isla. |
| **Nulos**: estrategia por columna | Obligatorios nulos → cuarentena. Medida meteorológica nula → se deja nula y se marca (`dq_null_measurement`). Cadena vacía → NULL. Detalle en la tabla de trazabilidad. |
| Convenciones | Inglés, snake_case, `*_utc` / `*_local`, `run_id` y `loaded_at` en cada tabla, una tabla de cuarentena por entidad con el registro original, `rule_id`, motivo y `run_id`. |

## 3. Reglas y trazabilidad

37 reglas (`R-<ENTIDAD>-NN`), cada una con su acción: `QUARANTINE`, `FLAG`, `CORRECT`, `DERIVE` o `DOCUMENT`. La tabla problema de la Fase 1 → regla → función → test está en **`docs/trazabilidad.md`**, se genera desde el decorador `@rule` del código (`python -m src.transform --export-traceability`) y también vive en `meta.rule_catalog`. Dos tests la protegen: cada regla ejecutable tiene su test y el fichero no puede quedar desfasado.

Por ejecución, `meta.rule_results` dice cuántos registros afectó cada regla; es la base para comparar con la situación de la Fase 1 en el informe de la Persona C.

## 4. Cuarentena

Nada se borra en silencio. Cada fila de `quarantine.<entidad>` guarda el registro **original**, la regla, el motivo, la respuesta de raw de la que vino (`source_response_id`) y el `run_id`. Es única por `(source_record_id, rule_id)`, así que reprocesar no la duplica. Si un registro se corrige en la API, entra en staging en la siguiente carga y la fila de cuarentena queda como histórico.

## 5. Ciclo de vida de los eventos

- `stg_events`: estado actual, una fila por evento (`version_no`, `observed_at`, `is_active`, `duration_h`).
- `stg_event_history`: SCD2, una fila por versión (`valid_from`, `valid_to`, `is_current`). Versión nueva cuando cambia `resolved_at_utc` o `is_active`.
- Al final de cada ejecución, los eventos activos cuyo fin previsto ya pasó se cierran: nueva versión «activo → resuelto» con `valid_from` = momento en que el pipeline lo observa.
- Una observación más antigua que la versión vigente se ignora.
- Vista `staging.v_event_cascades`: agrupa los candidatos a cascada (segundos ≠ 0) con el criterio de la Fase 1 (hueco > 2 h = cascada nueva).

**Limitación:** la API no guarda historial de estados. `valid_from` es cuándo lo *vimos*, no cuándo cambió. Con la carga `--seed` cada evento empieza con una sola versión; el historial (y el KPI de fiabilidad del fin previsto) se llena a partir de la primera ejecución real.

## 6. Cómo ejecutar

Lo normal es no lanzarla a mano: `python main.py` la ejecuta después de la extracción (en modo `seed` e `incremental` transforma lo nuevo de raw; en `full`, reprocesa todo raw). Las tablas de `sql/ddl/02_staging.sql` se crean solas al arrancar `main.py`. Para lanzarla por separado:

```
python -m src.transform --init-db     # crea staging, quarantine y la meta de transformación sin pasar por main.py
python -m src.transform               # incremental
python -m src.transform --mode full   # reprocesa todo raw (idempotente)
python -m src.transform --diagnose    # zona horaria y ciclo diario
```
Desde el orquestador: `src/transform/run.py` llama a `run_transform(conn, run_id=run_id, mode=...)` y deja el log en `logs/`. Por separado, la salida es 0 éxito, 1 parcial, 2 fallo. Todo lo ajustable está en `config/transform.json`.

**Idempotencia:** upsert por clave natural en inventario y eventos; `ON CONFLICT DO NOTHING` en lecturas con `UNIQUE (station_id, ts_utc)`; cuarentena única por registro y regla; versiones de eventos solo si cambia algo. Un test ejecuta tres veces (incremental, incremental vacía, `full`) y comprueba que staging queda idéntico.

**Cuadre de recuentos** (para los controles de la Persona C), en `meta.transform_entities`: `records_in = staged + skipped_existing + quarantined`.

## 7. Limitaciones y pendientes

1. **Zona horaria sin confirmar con el cliente.** Se aplica la decisión del equipo (hora de Aruba etiquetada como UTC); es un parámetro, no está cableada.
2. **Ciclo de temperatura/humedad: no se corrige.** Un desfase de 12 h se corrige desplazando valores entre filas, y para las lecturas de las últimas 12 horas aún no existe la fila de la que copiar. Si el diagnóstico confirma el error AM/PM, se implementa como paso diferido (corregir con 12 h de retraso). Hasta entonces la serie queda documentada (`R-READ-09`) y los análisis horarios deben usar agregados diarios.
3. **Presión anómala: se marca, no se cuarentena.** El documento admite cuarentena si «se desvía mucho»; se deja solo la marca porque la Fase 1 pide tratarlas como anomalías locales. Cambiarlo es una decisión del equipo.
4. **Día duplicado:** el criterio de continuidad no se ha podido validar con los datos reales. El log avisa de los tramos con poca confianza; con muestras reales se puede afinar `features` y sus escalas en la configuración.
5. **Eventos duplicados el 31/10:** `R-EVT-12` solo actúa si las copias son idénticas en contenido y llegan en la misma respuesta. Si no lo son, el diagnóstico de la Fase 1 sobre ese día sigue abierto.
6. `radius_m` no coincide con el área de la descripción (`R-EVT-13`): se conserva tal cual, pendiente del cliente.
7. Las 10 carreteras que la paginación no devuelve son un problema de extracción (A); aquí solo se marcan los eventos que las referencian (`road_unresolved`).
8. Cada fila de `stg_events` lleva `is_active` calculado en la última observación; al cerrar se actualiza al final de cada ejecución, no en tiempo real.
