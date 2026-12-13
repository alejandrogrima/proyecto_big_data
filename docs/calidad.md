# Calidad: controles y resultados (sección 7 del documento técnico)

## Cómo funciona (`src/quality/`)

Es el último paso de cada ejecución. Cada control es una consulta SQL que devuelve cuántos registros incumplen
y de cuántos. El resultado se guarda en `meta.quality_results` y se genera `reports/quality_<run_id>.md`.

- Gravedad `error`: la ejecución queda como `partial`. Gravedad `warning`: solo se informa.
- Un control se marca `skipped` si falta su tabla (el modelo `dw`) o si no hay nada que contar.
- Los rangos y la caja de la isla se leen de `config/transform.json`: una sola definición.

| Dimensión | Qué se comprueba |
|---|---|
| Completitud | Tablas con datos, huecos de 5 minutos en las lecturas, medidas nulas, eventos sin carretera, fuentes externas |
| Unicidad | Claves de cada tabla, (estación, instante), una sola versión vigente por evento |
| Rangos | Variables meteorológicas, coordenadas, gravedad, fin posterior al inicio |
| Integridad referencial | Lectura→estación, evento→carretera, historial→evento, POI→tipo |
| Recuentos entre capas | `records_in = staged + skipped_existing + quarantined`; cada id de raw está en staging o cuarentena; `dw` frente a staging |

El informe incluye además registros extraídos, cargados y en cuarentena por motivo, la comparación con los
15 problemas de la Fase 1 y las métricas de las fuentes externas.

## Resultado de referencia

Carga `seed` con inventario y 72.096 eventos completos, y lecturas **solo desde el 01/09/2026** (246.780),
con datos hasta el 10/11/2026. Falta repetirlo con el histórico completo.

- 38 controles: 35 superados, 1 aviso y 2 omitidos (`dw` todavía no existe).
- Aviso: 3 eventos de carretera sin `road_id` (los mismos 3 de la Fase 1).
- Lecturas: 246.780 en raw = 243.324 en staging + 3.456 en cuarentena (R-READ-07, día duplicado).
- Eventos: 72.096 de 72.096 en staging, ninguno en cuarentena.

## Corrección a la Fase 1

La cifra de 244 eventos con `resolved_at` futuro usaba como referencia el 10/11/2026, aunque los datos del
notebook llegaban al 18/11/2026. Está inflada y no se debe comparar directamente.

## Limitaciones

- La comparación con la Fase 1 usa valores fijos tomados del notebook.
- Los controles sobre `dw` solo comparan recuentos de `fact_events` y `fact_readings`; hay que revisar los
  nombres cuando D publique el modelo.
