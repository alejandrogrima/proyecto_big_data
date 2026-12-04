# Tabla de trazabilidad (generada)

Generada con `python -m src.transform --export-traceability`: sale del decorador `@rule` del código, así que no puede desfasarse. Problema → regla → función → test.

| Regla | Entidad | Acción | Problema (Fase 1 / decisión) | Función | Tests |
|---|---|---|---|---|---|
| R-INV-01 | inventory | CORRECT | Paginación de /roads repite y omite tramos: 278 de 5.507 (5 %) con limit=20 (Fase 1, Duplicados) | `transform.inventory.dedupe_by_id` | `test_r_inv_01*` |
| R-STA-01 | stations | QUARANTINE | Nulos / tipos incorrectos en el inventario (Fase 1, Completitud; doc. F2: Nulos) | `transform.rules.station_required_fields` | `test_r_sta_01*` |
| R-STA-02 | stations | QUARANTINE | Coordenadas fuera de la isla (Fase 1, Validez) | `transform.rules.station_coordinates` | `test_r_sta_02*` |
| R-POI-01 | pois | QUARANTINE | Nulos / tipos incorrectos en el inventario (Fase 1, Completitud) | `transform.rules.poi_required_fields` | `test_r_poi_01*` |
| R-POI-02 | pois | QUARANTINE | Coordenadas fuera de la isla (Fase 1, Validez) | `transform.rules.poi_coordinates` | `test_r_poi_02*` |
| R-POI-03 | pois | CORRECT | address vacío en el 72 % de los POIs: cadena vacía en vez de nulo (Fase 1, Completitud) | `transform.rules.poi_empty_address` | `test_r_poi_03*` |
| R-POI-04 | pois | CORRECT | capacity es 'object' con 99,5 % de nulos; solo 3 refugios lo informan (Fase 1, Completitud) | `transform.rules.poi_capacity` | `test_r_poi_04*` |
| R-POI-05 | pois | QUARANTINE | Integridad referencial pois.type -> poi_types.value (Fase 1, relaciones) | `transform.rules.poi_type_exists` | `test_r_poi_05*` |
| R-POI-06 | pois | FLAG | 7 refugios con un número como nombre (3001...) (Fase 1, Validez) | `transform.rules.poi_numeric_name` | `test_r_poi_06*` |
| R-ROAD-01 | roads | QUARANTINE | Nulos / tipos incorrectos en el inventario (Fase 1, Completitud) | `transform.rules.road_required_fields` | `test_r_road_01*` |
| R-ROAD-02 | roads | QUARANTINE | Coordenadas fuera de la isla, carriles/velocidad/longitud <= 0 (Fase 1, Validez) | `transform.rules.road_validity` | `test_r_road_02*` |
| R-ROAD-03 | roads | QUARANTINE | Integridad referencial roads.road_type -> road_types.value (Fase 1, relaciones) | `transform.rules.road_type_exists` | `test_r_road_03*` |
| R-ROAD-04 | roads | CORRECT | roads usa [lat, lon] y events [lon, lat] (Fase 1, Consistencia; doc. F2: orden de coordenadas) | `transform.rules.road_geometry` | `test_r_road_04*` |
| R-ROAD-05 | roads | FLAG | Residenciales a > 50 km/h o vías a < 20 km/h: 17 tramos (Fase 1, Validez) | `transform.rules.road_speed_flag` | `test_r_road_05*` |
| R-ROAD-06 | roads | FLAG | 6 tramos con diferencia > 2 % entre length_m y la longitud calculada (Fase 1, Consistencia) | `transform.rules.road_length_flag` | `test_r_road_06*` |
| R-READ-01 | readings | QUARANTINE | Nulos / ids mal formados en id, station_id, timestamp (doc. F2: Nulos) | `transform.rules.reading_required_fields` | `test_r_read_01*` |
| R-READ-02 | readings | QUARANTINE | Precisión de fechas mixta (minuto o segundo) y formatos (Fase 1, Consistencia) | `transform.rules.reading_parse_timestamp` | `test_r_read_02*` |
| R-READ-03 | readings | CORRECT | Timestamps marcados UTC con comportamiento de hora local, 100 % de las fechas (Fase 1, Consistencia; doc. F2: hora del servidor) | `transform.rules.reading_normalize_timezone` | `test_r_read_03*` |
| R-READ-04 | readings | QUARANTINE | readings.station_id -> stations.id (Fase 1: 100 % hoy; control por si cambia) | `transform.rules.reading_station_exists` | `test_r_read_04*` |
| R-READ-05 | readings | QUARANTINE | Valores fuera de rango físico: 0 en la Fase 1, el control tiene que existir (Fase 1, Validez) | `transform.rules.reading_ranges` | `test_r_read_05*` |
| R-READ-06 | readings | FLAG | Nulos en variables meteorológicas: 0 en la Fase 1 (doc. F2: estrategia por columna = dejar nulo y marcar) | `transform.rules.reading_null_flag` | `test_r_read_06*` |
| R-READ-07 | readings | QUARANTINE | 6.912 filas repetidas el 30-31/10/2026 con valores distintos (Fase 1, Duplicados; doc. F2: serie coherente con el día anterior y el siguiente) | `transform.readings.resolve_station_duplicates` | `test_r_read_07*` |
| R-READ-08 | readings | FLAG | Extremos de presión en una sola estación (985 hPa en Arikok frente a 1.014 en las vecinas) (Fase 1, Consistencia; doc. F2: caídas en una sola estación) | `transform.readings.flag_station_outliers` | `test_r_read_08*` |
| R-READ-09 | readings | DOCUMENT | Temperatura máxima a las 2:00 y mínima a las 14:00, correlación temperatura-UV = -0,68 (Fase 1, Consistencia; doc. F2: error AM/PM) | src/transform/diagnostics.py::best_shift (diagnóstico; el dato NO se modifica) | — |
| R-EVT-01 | events | QUARANTINE | Nulos / ids mal formados en id, type, severity, started_at, coordenadas (doc. F2: Nulos) | `transform.rules.event_required_fields` | `test_r_evt_01*` |
| R-EVT-02 | events | CORRECT | Timestamps marcados UTC con comportamiento de hora local (obras de 7 a 17 h) (Fase 1, Consistencia) | `transform.rules.event_timestamps` | `test_r_evt_02*` |
| R-EVT-03 | events | QUARANTINE | 10 tipos y 4 gravedades en la Fase 1; un valor nuevo se revisa a mano en cuarentena | `transform.rules.event_domain` | `test_r_evt_03*` |
| R-EVT-04 | events | QUARANTINE | Coordenadas fuera de la isla: 0 en la Fase 1 (Fase 1, Validez; doc. F2: validar límites de Aruba) | `transform.rules.event_coordinates` | `test_r_evt_04*` |
| R-EVT-05 | events | QUARANTINE | Eventos con duración <= 0: 0 en la Fase 1 (Fase 1, Validez) | `transform.rules.event_duration` | `test_r_evt_05*` |
| R-EVT-06 | events | QUARANTINE | radius_m entre 50 y 900 m en la Fase 1; un radio <= 0 no tiene sentido | `transform.rules.event_radius` | `test_r_evt_06*` |
| R-EVT-07 | events | CORRECT | Orden de coordenadas distinto entre roads [lat,lon] y events [lon,lat] (Fase 1, Consistencia; doc. F2) | `transform.rules.event_geometry` | `test_r_evt_07*` |
| R-EVT-08 | events | FLAG | 56 eventos con road_id de 10 carreteras que no salen en el listado y 3 cortes de carril sin road_id (Fase 1, Completitud) | `transform.rules.event_road_flags` | `test_r_evt_08*` |
| R-EVT-09 | events | FLAG | 283 eventos con segundos != 0 que forman 64 cascadas (Fase 1, Consistencia / 2.8) | `transform.rules.event_cascade_flag` | `test_r_evt_09*` |
| R-EVT-10 | events | DERIVE | resolved_at futuro = fin previsto del evento activo (Fase 1, Actualidad; doc. F2: eventos activos) | `transform.rules.event_state` | `test_r_evt_10*` |
| R-EVT-11 | events | DERIVE | Un evento activo cambia su fin previsto y la API no guarda el historial (Fase 1, 2.4.2 y Actualidad; doc. F2: fact_event_history) | `transform.lifecycle.record_versions` | `test_r_evt_11*` |
| R-EVT-12 | events | QUARANTINE | El 31/10/2026 hay 67 eventos, más del doble de lo normal (Fase 1, 2.7 y Duplicados) | `transform.events.drop_content_duplicates` | `test_r_evt_12*` |
| R-EVT-13 | events | DOCUMENT | radius_m no coincide con el área que indica la descripción del evento (Fase 1, sección 4 y pregunta abierta al cliente) | config/transform.json (se conserva radius_m tal cual; pendiente del cliente) | — |
