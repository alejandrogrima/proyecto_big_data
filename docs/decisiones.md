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
| 5 | 01/12/2026 | Fuentes externas que complementan los datos: OSM, calendario de festivos, censo | Open-Meteo/ERA5 para verificar la meteorología | Los datos son sintéticos (lo confirmó el profesor): verificarlos contra datos reales no tiene sentido |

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

## Pendientes de decidir

| Tema | Opciones | Qué sabemos |
|---|---|---|
| Ciclo diario invertido de temperatura y humedad | Corregir desplazando 12 h, o dejarlo documentado | El diagnóstico confirma un error AM/PM: la temperatura tiene su máximo a las 2 h y, desplazada 12 h, su correlación con el UV pasa de −0,80 a +0,80. La humedad tiene el mismo desfase (máximo a las 14 h). Corregir obliga a esperar 12 h para las lecturas más recientes |
| Diagnóstico de la humedad | Invertir el criterio del diagnóstico | La humedad debe correlacionar negativamente con el UV, no positivamente como la temperatura |
| Meses incompletos en el diagnóstico de la hora | Ignorar los meses sin las 24 horas | Evita el falso aviso de horario de verano provocado por 2019-12 |
