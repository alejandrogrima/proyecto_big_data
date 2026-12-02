# Tabla de trazabilidad (responsable: B)

Relaciona cada problema de calidad detectado en la Fase 1 con la regla que lo trata y el código que la aplica.

| ID | Problema (Fase 1) | Regla implementada | Módulo / función | Registros afectados |
|---|---|---|---|---|
| R01 | Timestamps en hora del servidor, no de Aruba | Convertir a `ts_utc` y `ts_local` (America/Aruba) | `src/transform/timezone.py` · | |
| R02 | Lecturas duplicadas | Eliminar por (station_id, timestamp) | `src/transform/readings.py` · | |
| R03 | | | | |
