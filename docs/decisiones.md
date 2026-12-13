# Registro de decisiones

Cada decisión del grupo: qué se eligió, qué alternativas había y por qué. Las primeras salen del documento
"Aruba · Fase 2 — Propuestas de decisión"; las demás, de lo que fuimos descubriendo al construir y probar el pipeline.

## Caso de uso y arquitectura

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 1 | 01/12/2026 | Caso de uso: línea 6.1 reformulada (incidentes y horas de afectación, cobertura de emergencias, tramos críticos, cascadas) | 6.1 tal cual, zonas de riesgo ambiental, impacto turístico | Todo lo que promete se puede medir con los datos; la 6.1 original prometía reorganizar recursos y tráfico sin datos de flotas ni de volumen de tráfico |
| 2 | 01/12/2026 | PostgreSQL 16 + PostGIS en Docker | MySQL, SQL Server, PostgreSQL instalado a mano | Zonas horarias con nombre, cálculo de distancias en SQL, JSONB para raw, upserts con `ON CONFLICT`, conector nativo en Power BI; Docker da a todos la misma base de datos |
| 3 | 01/12/2026 | Cinco capas en esquemas: `meta`, `raw`, `staging`, `quarantine`, `dw` | Una sola capa, ficheros sueltos | Cada bloque escribe en su capa (se puede trabajar en paralelo), trazabilidad y recuentos entre capas |
| 4 | 01/12/2026 | Carga completa + incremental con watermark, en batch (micro-batch justificable para el caso de uso) | Solo carga completa, streaming con Kafka | La API funciona por petición (pull) y el volumen es pequeño; Kafka queda como trabajo futuro |
| 5 | 01/12/2026 | Fuentes externas que complementan los datos: OSM y calendario de festivos (el censo queda como trabajo futuro) | Open-Meteo/ERA5 para verificar la meteorología | Los datos son sintéticos (lo confirmó el profesor): verificarlos contra datos reales no tiene sentido |

## Extracción

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 6 | 02/12/2026 | Ventanas de 30 días (lecturas) y 90 días (eventos) con `limit=10000` | Ventanas de 3 y 7 días con el límite de 1.000 de la Fase 1 | El tope de 1.000 era solo el `limit` por defecto; la API acepta hasta 10.000. La carga completa pasa de ~10.000 a ~1.000 peticiones. Comprobado con la API real: 4.172 lecturas por estación en una sola petición |
| 7 | 02/12/2026 | Si una respuesta llega al tope, la ventana se parte en dos y se repite | Confiar en que nunca se llega al tope | La API corta en silencio, sin avisar; así no se pierde nada |
| 8 | 02/12/2026 | Cada incremental vuelve a pedir los últimos 7 días de eventos | Pedir solo desde el watermark | Un evento activo puede cambiar su fin previsto; la respuesta idéntica no se guarda dos veces y la que cambia entra como versión nueva (historial SCD2) |
| 9 | 02/12/2026 | Cada ventana se guarda junto con su watermark en una sola transacción | Avanzar el watermark al final de la ejecución | Si la ejecución se corta, la siguiente sigue exactamente desde la última ventana guardada, sin huecos ni duplicados |
| 10 | 02/12/2026 | Una sola tabla `meta.pipeline_runs` (la de la extracción) con `run_id` de texto; `main.py` abre y cierra la ejecución | Que cada bloque cree su propia ejecución | Un único número de lote por ejecución para todos los bloques |
| 11 | 03/12/2026 | Carreteras: se aceptan 5.497 de las 5.507 que anuncia la API | Seguir reintentando hasta tener 5.507 | Tras 8 pasadas con distintos tamaños de página siempre salen 5.497, igual que en la Fase 1: el `total` de `/roads` no es alcanzable. Se registra como defecto conocido de la API |
| 12 | 03/12/2026 | Antes de extraer se comprueba `/health` (10 s); si no responde, no se extrae nada y la ejecución acaba en `failed` | Dejar que cada endpoint agote sus reintentos | Sin VPN, la primera prueba tardó 34 minutos en fallar; ahora falla en segundos sin mover ningún watermark |
| 13 | 04/12/2026 | En modo incremental, el inventario solo se descarga si la última copia tiene más de una semana (`refresh_hours` = 168) | Descargarlo en cada ejecución; refrescarlo cada 24 h | Las carreteras tardan unos 25 minutos por el fallo de paginación y el inventario casi no cambia; el incremental pasa de ~25 minutos a ~1 minuto. `--mode full` o `-e` lo fuerzan |
| 22 | 13/12/2026 | Una descarga del inventario cuenta como refresco aunque no traiga cambios: la fecha se toma de las ejecuciones en las que el endpoint terminó bien, no solo de las filas de raw | Mirar solo la fecha de la última fila de raw | Si el inventario no cambia, las respuestas son idénticas y no se guardan otra vez, así que raw se quedaba con la fecha de la primera descarga y las carreteras se volvían a bajar en cada ejecución. Un test reproduce el caso |

## Transformación

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 14 | 04/12/2026 | Los datos se tratan como reales: cada anomalía es una regla de calidad con su acción (cuarentena, marcar, corregir, derivar o documentar), recogida en `docs/trazabilidad.md` | Limpiar a mano o descartar registros sin dejar rastro | Lo pide el enunciado (Tarea 3) y lo indicó el profesor; nada se pierde sin constancia |
| 15 | 05/12/2026 | Los timestamps están en hora de Aruba (UTC−4, sin horario de verano): se guardan `ts_utc` y `ts_local` | Hora del servidor en otra zona, zona con horario de verano | El pico medio de UV cae a las 12 h en los 84 meses con datos completos (2020-2026) y no se mueve en todo el año. El único mes distinto, 2019-12, tiene una sola hora de datos |
| 16 | 04/12/2026 | Día duplicado (31/10/2026): se queda la serie coherente con el día anterior y el siguiente; la otra va a cuarentena | Quedarse siempre con la primera o con la última | 3.456 lecturas a cuarentena (12 estaciones × 288), confianza entre 0,59 y 0,86 |
| 17 | 04/12/2026 | La presión que se desvía de las demás estaciones se marca, no va a cuarentena | Mandarla a cuarentena | Puede ser un fenómeno local real; el análisis decide si la usa (37.521 lecturas marcadas) |
| 18 | 04/12/2026 | La transformación tiene su propio watermark (`meta.stage_watermarks`) | Reprocesar todo raw en cada ejecución | El incremental solo transforma lo nuevo; `--mode full` reprocesa todo y es idempotente |

## Orquestación y calidad del código

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 19 | 04/12/2026 | El estado final de la ejecución es el peor de los bloques (success < partial < failed) | Usar solo el estado de la extracción | Si cualquier bloque falla, la ejecución lo refleja; cada bloque retoma desde su watermark al volver a ejecutar |
| 20 | 04/12/2026 | Las tablas se crean al arrancar (`main.py`, `python -m src.extract`, `python -m src.transform`) con DDL idempotente | Crear las tablas a mano con `--init-db` | Cualquiera puede lanzar cualquier parte sin pasos previos |
| 21 | 05/12/2026 | Tests automáticos en GitHub Actions, con un PostgreSQL + PostGIS temporal, en cada push a `main` y en cada pull request | Ejecutar los tests solo en local | Detecta roturas al integrar el trabajo de cada uno; prueba también los scripts SQL y los tests de integración. En su primera ejecución ya encontró un fallo en un test |

## Transformación: decisiones posteriores

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 23 | 08/12/2026 | El diagnóstico evalúa la humedad al revés que la temperatura (lo correcto es una correlación negativa con el UV) y solo usa los meses con datos en las 24 horas | Mismo criterio para las dos variables; usar todos los meses | Con el criterio anterior el desfase de la humedad no se detectaba, y 2019-12 (una sola hora de datos) daba un falso aviso de horario de verano |
| 24 | 13/12/2026 | Desfase AM/PM de temperatura y humedad: se documenta (R-READ-09) y no se corrige en esta entrega; los análisis horarios de esas dos variables usan agregados diarios | Corregirlo desplazando 12 h | El diagnóstico lo confirma (temperatura: correlación con el UV de −0,80 sin desplazar y +0,80 desplazada 12 h; humedad con el máximo a las 14 h). Corregirlo exige mover valores entre filas y esperar 12 h para las lecturas recientes; propuesto como trabajo futuro con columnas corregidas que conserven las originales |

## Fuentes externas y calidad

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 25 | 12/12/2026 | OpenStreetMap (Overpass) para servicios de emergencia, colegios y hoteles, y `python-holidays` para festivos y Carnaval | Banco Mundial, AHATA | OSM ya estaba identificada en la Fase 1 y se une por posición con eventos y POIs; las fuentes económicas son anuales o mensuales y de toda la isla |
| 26 | 12/12/2026 | La respuesta original se guarda en `raw.ext_downloads` y el resto del pipeline la usa a través de vistas de staging (`stg_ext_osm_pois`, `stg_ext_calendar`) | Tablas de staging propias | Una sola copia de cada descarga, con su licencia; las vistas siempre muestran la última |
| 27 | 12/12/2026 | OSM solo se vuelve a pedir si la copia tiene más de 7 días; se prueban tres servidores en tres vueltas y, si todos fallan, se mantiene la copia anterior y la ejecución queda en `partial` | Pedirlo en cada ejecución; parar el pipeline si falla | Overpass falla a menudo (502) y sus condiciones de uso piden no saturarlo; el resto del pipeline no debe depender de él |
| 28 | 12/12/2026 | Calidad: 38 controles en cada ejecución. Gravedad `error` deja la ejecución en `partial`; `warning` solo informa. Un control sin tabla o sin nada que contar se marca como omitido | Un único nivel de gravedad; dar por superado un recuento vacío | Distinguir problemas que invalidan la carga de los ya conocidos (los 3 cortes de carril sin carretera de la Fase 1) |
| 29 | 12/12/2026 | Un informe por ejecución en `reports/quality_<run_id>.md`, con la comparación con los 15 problemas de la Fase 1 y las métricas de cruce de las fuentes externas | Solo los resultados en la base de datos | Lo pide la Tarea 6 y se puede leer sin consultar la base de datos |

## Modelo y carga

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 30 | 10/12/2026 | Modelo en estrella con 4 hechos (`fact_readings`, `fact_events`, `fact_event_history`, `fact_event_nearest_poi`) y 9 dimensiones; fecha, hora y estación compartidas | Tablas planas, copo de nieve | Orientado a Power BI: dos procesos de negocio (meteorología y eventos) con dimensiones comunes |
| 31 | 10/12/2026 | Claves subrogadas en las dimensiones, conservando la clave de la API como `UNIQUE` | Usar directamente los UUID de la API | Carga idempotente con `ON CONFLICT` sobre la clave natural y claves pequeñas en los hechos |
| 32 | 10/12/2026 | `fact_readings` con clave natural (estación, instante) y particionada por año | Clave subrogada sin particiones | 8,8 millones de filas: índices más pequeños y sin una clave que no aporta |
| 33 | 10/12/2026 | Cada evento se une a su estación más cercana, que le asigna la zona y hace de puente con la meteorología | No relacionar eventos y lecturas | La API no tiene ninguna clave común entre eventos y estaciones |
| 34 | 10/12/2026 | Filas especiales en `dim_road`: 0 = el evento no es de carretera; −1 = carretera no inventariada | Dejar la clave nula | Ningún evento se pierde en las uniones de Power BI |
| 35 | 10/12/2026 | Toda la carga en una transacción; si los recuentos de staging y dw no cuadran, falla sin dejar nada a medias. Cada paso queda en `meta.dw_load_steps` | Cargar tabla a tabla sin comprobar | Garantiza la integridad y da al informe de calidad las cifras de cada paso |
| 36 | 10/12/2026 | Las lecturas tienen su propia marca de agua (`meta.dw_watermarks`); en `full` y `seed` se recarga todo | Recargar las 8,8 millones de lecturas en cada ejecución | La carga completa tarda unos 5 minutos; la incremental, segundos |
| 37 | 10/12/2026 | Servicios cercanos: los 3 POIs más cercanos de tipo hospital o refugio (`config/load.json`) | Calcular las distancias en Power BI | PostGIS lo calcula una vez en la carga; los tipos se cambian sin tocar el código |

## Pendientes

| Tema | Situación |
|---|---|
| Festivos en `dim_date` | El calendario ya está en `staging.stg_ext_calendar`; falta añadir la marca de festivo y Carnaval a la dimensión (trabajo futuro) |
| Servicios de OSM en el modelo | Comisarías y parques de bomberos están en `staging.stg_ext_osm_pois` y en el informe de calidad; los servicios cercanos de `dw` usan todavía solo hospitales y refugios de la API |
| Corrección AM/PM | Ver decisión 24 (trabajo futuro) |
| Cuarentena del día duplicado | R-READ-07 suma 20.736 lecturas frente a las 3.456 de la Fase 1: comprobar por fecha qué días son |
