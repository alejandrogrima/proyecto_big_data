# Integración de fuentes externas (sección 5 del documento técnico)

## Qué se integra

| Fuente | Qué aporta | Acceso | Licencia | Clave de unión |
|---|---|---|---|---|
| OpenStreetMap | Hospitales, clínicas, policía, bomberos, colegios y hoteles | Overpass API, por la caja de la isla | ODbL 1.0 (atribución: © OpenStreetMap contributors) | Espacial (PostGIS) |
| Calendario de Aruba | Festivos oficiales y Carnaval | Librería `python-holidays` (`AW`) | MIT (la librería) | Fecha local |

OpenStreetMap es la fuente que ya se identificó en la Fase 1 (requisito de la Tarea 4). El calendario es un extra.
El censo por distrito queda como trabajo futuro (era opcional).

## Cómo funciona (`src/external/`)

- La respuesta original se guarda en `raw.ext_downloads` con fuente, URL, consulta, licencia, fecha y `run_id`.
  Una descarga idéntica no se repite.
- Interfaz para el resto del pipeline: vistas `staging.stg_ext_osm_pois` y `staging.stg_ext_calendar`.
- OSM solo se vuelve a pedir si la copia tiene más de 7 días.
- Overpass falla a menudo (error 502): se prueban tres servidores en tres vueltas. Si todos fallan, se mantiene
  la última copia y la ejecución queda como `partial`.
- Configuración en `config/external.json`.

## Granularidad

- **Geográfica:** elementos de OSM como punto (los edificios, por su centro). Las distancias son en línea recta
  sobre geografía (metros), no por carretera.
- **Temporal:** el calendario es diario; se une con la fecha local del evento (`started_at_local::date`).
  OSM no tiene histórico: es la situación en la fecha de descarga.

## Resultado del cruce (carga seed, datos hasta el 10/11/2026, descarga del 08/12/2026)

- OSM: 203 elementos (93 hoteles, 72 colegios, 21 clínicas, 11 policía, 3 hospitales, 3 bomberos).
- POIs de la API con un elemento OSM de la misma categoría a menos de 200 m: **186 de 186 (100 %)**.
- Calendario: 117 fechas especiales. Eventos dentro del periodo: 72.096 de 72.096 (100 %);
  2.180 en festivo (3,0 %) y 598 en Carnaval (0,8 %).
- Distancia al servicio más cercano (mediana): policía 1.903 m, bomberos 2.637 m, hospital 4.512 m.

**Lectura del 100 %:** la coincidencia total sugiere que el inventario de la API procede de OpenStreetMap
(es una inferencia, no está confirmado). Por tanto OSM valida el inventario y añade pocos elementos nuevos
(17 en estas categorías); no es una verificación independiente.

## Limitaciones

- Carnaval se define como domingo, lunes y martes antes del Miércoles de Ceniza; las fiestas reales duran más.
- OSM es colaborativo: puede tener omisiones o categorías mal puestas.

## Pendiente de acordar con D

`dim_date` debe tomar `is_holiday` e `is_carnival` de `staging.stg_ext_calendar` (`LEFT JOIN`; sin fila = falso),
y las distancias a emergencias pueden calcularse contra `staging.stg_ext_osm_pois`.
