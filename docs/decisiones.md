# Registro de decisiones

Cada decisión aprobada por el grupo: qué se eligió, qué alternativas había y por qué.
El detalle completo está en el documento "Aruba · Fase 2 — Propuestas de decisión".

| # | Fecha | Decisión | Alternativas descartadas | Motivo |
|---|---|---|---|---|
| 1 | | Caso de uso: 6.1 reformulada (incidentes, cobertura de emergencias, tramos críticos, cascadas) | 6.1 tal cual, zonas de riesgo ambiental, impacto turístico | Todo lo que promete se puede medir con los datos |
| 2 | | PostgreSQL 16 + PostGIS en Docker | MySQL, SQL Server, instalación local | Zonas horarias, cálculo espacial, JSONB, conector nativo en Power BI |
| 3 | | Cinco capas en esquemas: meta, raw, staging, quarantine, dw | Una sola capa, ficheros sueltos | Trazabilidad y recuentos entre capas |
| 4 | | Carga completa + incremental con watermark, batch | Solo completa, streaming con Kafka | La API funciona por petición y el volumen es pequeño |
| 5 | | Fuentes externas que complementan: OSM, calendario de festivos, censo | Open-Meteo para verificar | Los datos son sintéticos: verificar no tiene sentido |
