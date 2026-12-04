# Extracción (Tarea 2 · Persona A)

Base para la sección 3 del documento técnico: *Extracción: estrategia, ventanas temporales, carga incremental y gestión de errores*.

La extracción lleva la API al esquema `raw` de PostgreSQL. Cada respuesta se guarda tal cual en JSONB, una fila por petición. Cada ejecución deja su rastro en `meta`, y un watermark por serie permite traer solo lo nuevo.

## Cómo se ejecuta

```bash
cp .env.example .env                                  # y rellenarlo
pip install -r requirements.txt
python -m src.extract --init-db                  # crea los esquemas meta y raw
python -m src.extract --seed datos_aruba         # 1ª vez: raw desde los ficheros de la Fase 1
python -m src.extract                            # incremental (lo normal, con la VPN)
python -m src.extract --mode full                # carga completa desde la API
python -m src.extract --audit                    # huecos y solapes en raw
```

Desde el orquestador: `from src.extract import run_extract; run_extract(conn, mode="incremental")`. Devuelve un resumen con el `run_id`, el estado, las peticiones y los registros por endpoint.

Otras opciones:
- `-e readings events`: elegir endpoints.
- `--since` / `--until`: recarga puntual, por ejemplo el 31/10/2026.
- `--dry-run`: planifica las ventanas sin llamar a la API.
- `--reset-watermark events` o `readings:<station_id>`: borra un watermark.

Códigos de salida: 0 éxito, 1 parcial, 2 fallo.

## Cobertura de endpoints

| Endpoint | Tipo | Estrategia | Entidad del watermark |
| --- | --- | --- | --- |
| `/stations`, `/pois`, `/roads` | Inventario paginado (`limit` máx. 20 / 50 / 20) | Completa en modo `full`; en incremental, solo si la última copia tiene más de una semana (`refresh_hours` = 168 h) | — |
| `/pois/types`, `/roads/types` | Catálogos | Completa en modo `full`; en incremental, solo si la última copia tiene más de una semana (`refresh_hours` = 168 h) | — |
| `/stations/{id}/readings` (no documentado) | Time-gated | Incremental por ventanas | Una por estación |
| `/events` (no documentado) | Time-gated | Incremental + relectura de 7 días | `*` |
| `/events/{id}` (no documentado) | Detalle | Solo para eventos activos, en cada ejecución | — |
| `/export/*` | Requiere `X-Session-Token` (401) | No se usa (Fase 1, problema 14) | — |

**Inventario en las cargas incrementales.** Las carreteras necesitan varias pasadas para esquivar el fallo de paginación (en la primera prueba real, más de 25 minutos). Como el inventario casi no cambia, el modo incremental no lo vuelve a descargar si la última copia tiene menos de una semana (168 h): las lecturas usan las estaciones de esa copia. Se fuerza con `--mode full` o con `-e stations pois roads`.

## Ventanas temporales sin huecos ni solapes

- **Ventanas semiabiertas `[inicio, fin)`**, contiguas: cada una empieza exactamente donde acaba la anterior (`src/extract/windows.py`).
- **`to` inclusivo en la API.** Comprobado el 01/12/2026: un día devuelve 289 lecturas, no 288. Por eso se envía `to = fin − 1 s`, y un registro con timestamp igual al fin solo cae en la ventana siguiente. El test `test_no_record_is_fetched_twice_within_a_run` comprueba que ningún id llega dos veces.
- **Fin de la extracción = ahora − 10 min, redondeado a 5 min.** No se piden datos que la API todavía está escribiendo.
- **Seguro contra el tope.** La API ordena de más reciente a más antiguo, así que si una respuesta se trunca, faltan los registros más antiguos de la ventana. Por eso, si una respuesta trae tantos registros como el `limit`, la ventana se parte en dos y se repite, hasta un mínimo de 60 min. Si aun así sigue en el tope, se marca `saturated = true` y lo señala la auditoría.
- **Comprobación.** `--audit` recorre `raw.api_responses` y avisa de huecos entre `history_start` y el watermark, y de solapes dentro de una misma ejecución.

### Corrección a la Fase 1: el tope no es 1.000

La Fase 1 concluyó que la API corta en silencio a 1.000 registros. Al probarla el 01/12/2026 vimos que **1.000 es el `limit` por defecto**: lecturas y eventos aceptan `limit` hasta 10.000 (por encima responden 422) y también `offset`. Por eso la configuración por defecto (`config/extract.json`) es esta:

| Serie | Fase 1 / propuesta inicial | Fase 2 | Registros por ventana | Peticiones del histórico |
| --- | --- | --- | --- | --- |
| Lecturas | 3 días, sin `limit` (tope 1.000) | 30 días, `limit=10000` | 8.640 | ~10.000 → ~1.000 |
| Eventos | 7 días | 90 días, `limit=10000` | ~2.600 | ~360 → ~30 |

Así la carga completa pasa de unas 10.000 peticiones a unas 1.000 y somos más respetuosos con la API. Para volver a la propuesta inicial basta con poner `limit: 1000`, `window_days: 3` (lecturas) y `7` (eventos): el seguro contra el tope funciona igual (lo prueba `test_silent_cap_splits_windows_and_loses_nothing`).

## Carga incremental (watermark)

- **`meta.watermarks (endpoint, entity, last_loaded_to)`**, que sustituye a `estado.json`. `last_loaded_to` es el fin exclusivo de la última ventana guardada.
- **Checkpoint por ventana.** La fila de raw y el avance del watermark se escriben en la misma transacción: o entran las dos o ninguna. El watermark solo avanza si esa ventana se cargó bien. Si una ejecución se corta, la siguiente sigue justo desde ahí, sin huecos ni repeticiones.
- **El watermark nunca retrocede** (`GREATEST`), ni en la relectura de eventos ni en recargas con `--since`.
- **Relectura de eventos.** En cada ejecución incremental se vuelve a pedir desde `watermark − 7 días`, porque un evento activo puede cambiar su `resolved_at` previsto (Fase 1, problema 13). No es un solape de ventanas sino una actualización: si el contenido no ha cambiado, la petición devuelve lo mismo y staging deduplica por id.
- **Detalle de eventos activos.** Para los eventos de la relectura con `resolved_at` nulo o en el futuro se pide `/events/{id}` (máx. 500 por ejecución). Cada ejecución deja así una versión de cada evento activo, que es lo que staging necesita para el historial SCD2 del ciclo de vida.
- **Modo full.** Empieza en `history_start` (2019-12-31; la Fase 1 encontró la primera lectura el 31/12/2019 a las 23:00 UTC) aunque haya watermark.

## Capa raw: respuesta original y metadatos

`raw.api_responses` guarda una fila por petición, con:
- `payload` (JSONB, la respuesta tal cual) y `payload_sha256`;
- `endpoint`, `entity`, `request_url`, `request_params`;
- `window_from` / `window_to` (fin excluido) o `page` / `page_size`;
- `http_status`, `attempts`, `elapsed_ms`, `extracted_at`, `record_count`, `saturated`;
- `source` (`api` | `seed`), `run_id` y `loaded_at`.

**Idempotencia.** Un índice único sobre (endpoint, entity, ventana o página, sha256) hace que la misma respuesta a la misma petición no se guarde dos veces (`ON CONFLICT DO NOTHING`). Si el contenido cambia, entra como fila nueva: es una nueva versión.

## Gestión de errores y ritmo

| Situación | Tratamiento |
| --- | --- |
| 429, 500, 502, 503, 504, timeout, error de conexión | Hasta 5 reintentos con esperas de 1, 2, 4, 8 y 16 s; se respeta `Retry-After` si viene |
| Otro 4xx (401, 404, 422) | Error definitivo, sin reintentos |
| Ventana fallida tras los reintentos | Esa serie se detiene; su watermark se queda en el último tramo bueno y las demás series siguen. La ejecución queda como `partial` |
| Sin conexión con la API (VPN caída, servidor apagado) | Antes de extraer se hace una petición a `/health` con 10 s de espera. Si no hay respuesta, no se intenta ningún endpoint, ningún watermark cambia y la ejecución queda como `failed` con el aviso "¿está conectada la VPN?". Sin esta comprobación, cada endpoint agotaba sus reintentos y una ejecución sin VPN tardó 34 minutos en la primera prueba |
| Paginación de `/roads` que repite y omite (problema 2) | Si una pasada no llega a `total` ids únicos, se repite con otros `limit` (20, 19, 17, 13, 11, 7, 5, 3). Si aun así faltan, se registra como error |
| Ritmo | Pausa de 0,1 s antes de cada petición; timeout de 60 s |

## Log de cada ejecución

- `meta.pipeline_runs`: run_id, modo, inicio, fin, estado, peticiones, reintentos, registros, errores.
- `meta.run_endpoints`: por endpoint y entidad, peticiones, registros, filas nuevas en raw, ventanas correctas, partidas y saturadas, ids únicos frente a `total`, watermark antes y después, y errores.
- `meta.run_errors`: una fila por petición fallida, con ventana, estado HTTP, intentos y mensaje.
- `logs/extract_<run_id>.log`: la traza legible.

## Modo `--seed` (carga inicial del equipo)

Llena raw con `datos_aruba/` de la Fase 1, sin llamar a la API:
- **Inventario:** una fila por fichero, con la forma de una página de la API.
- **Lecturas:** `readings.csv` se carga con `COPY` y se agrupa en SQL en ventanas de 30 días por estación, alineadas con las de la extracción. Se quitan las filas repetidas por id que dejó la Fase 1, y los valores numéricos se guardan como números, igual que los da la API.
- **Eventos:** `events.json` agrupado en ventanas de 90 días.
- **Watermarks:** se fijan en el último registro + 1 s.

Todo queda con `source = 'seed'`. Después basta con una ejecución incremental con la VPN para ponerse al día.

## Pruebas

`pytest tests/extract` lanza 14 tests unitarios (sin base de datos, contra una API falsa con los mismos defectos que la real) y 2 de integración contra PostgreSQL, que se activan con `TEST_DATABASE_URL`. Cubren:
- ventanas sin huecos ni solapes;
- `to` inclusivo;
- esperas de 1, 2, 4, 8 y 16 s y fallo inmediato ante un 401;
- partición por tope sin pérdidas;
- paginación de carreteras corregida;
- incremental idempotente y reanudación tras un fallo;
- detalle de eventos activos;
- seed más incremental;
- auditoría.

## Pendiente de acordar con el resto

- **B (staging):** leer `raw.api_responses` por `run_id` o por `response_id > último procesado`. En eventos, la versión vigente de un id es la de mayor `extracted_at`, y `event_detail` aporta versiones intermedias.
- **Coordinador:** en `main.py`, llamar a `run_extract(conn, mode)` y pasar su `run_id` al resto de bloques. Los DDL de `sql/ddl/01_meta_raw.sql` deben ejecutarse antes.
- **Grupo:** aprobar el cambio de ventanas (30 y 90 días con `limit=10000`) frente a la propuesta inicial (3 y 7 días).
