"""Controles automáticos. Cada control es una consulta que devuelve (incumplimientos, total).

severity 'error': la ejecución queda como 'partial'. 'warning': solo se informa.
Si falta una tabla que el control necesita (p. ej. dw, todavía sin construir), se marca 'skipped'.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Check:
    check_id: str
    dimension: str
    layer: str
    description: str
    sql: str
    severity: str = "error"
    requires: tuple = ()


@dataclass(frozen=True)
class Result:
    check: Check
    status: str                 # passed | failed | skipped
    violations: int = None
    total: int = None


def _count(table, condition):
    return f"SELECT count(*) FILTER (WHERE {condition}), count(*) FROM {table}"


def _not_empty(table):
    return f"SELECT (count(*) = 0)::int, count(*) FROM (SELECT 1 FROM {table} LIMIT 1) t"


def _ids_accounted(endpoints, table, key, entity):
    """Todo id que llegó a raw en esta ejecución está en staging o en cuarentena."""
    return f"""
        WITH ids AS (
            SELECT DISTINCT e ->> 'id' AS id
              FROM raw.api_responses r
             CROSS JOIN LATERAL jsonb_array_elements(
                   CASE jsonb_typeof(r.payload) WHEN 'array' THEN r.payload ELSE jsonb_build_array(r.payload) END) e
             WHERE r.endpoint IN ({endpoints}) AND r.run_id = %(run_id)s)
        SELECT count(*) FILTER (WHERE s.id IS NULL AND q.source_record_id IS NULL), count(*)
          FROM ids
          LEFT JOIN (SELECT {key}::text AS id FROM {table}) s ON s.id = ids.id
          LEFT JOIN (SELECT DISTINCT source_record_id FROM quarantine.{entity}) q ON q.source_record_id = ids.id"""


def build_checks(cfg) -> list:
    """cfg es config/transform.json: los rangos y la caja de la isla se definen una sola vez."""
    (south, north), (west, east) = cfg["bbox"]["lat"], cfg["bbox"]["lon"]
    outside = (f"latitude NOT BETWEEN {float(south)} AND {float(north)} "
               f"OR longitude NOT BETWEEN {float(west)} AND {float(east)}")
    severities = ", ".join(f"'{s}'" for s in cfg["events"]["severities"] if re.fullmatch(r"[a-z]+", s))
    checks = []

    # Completitud
    for name in ("stations", "pois", "roads", "readings", "events"):
        checks.append(Check(f"COM-{name}", "completitud", "staging", f"stg_{name} tiene datos",
                            _not_empty(f"staging.stg_{name}")))
    checks += [
        Check("COM-readings-gaps", "completitud", "staging",
              "Instantes de 5 minutos sin lectura entre la primera y la última de cada estación",
              """SELECT COALESCE(sum(expected - n), 0)::bigint, COALESCE(sum(expected), 0)::bigint FROM (
                   SELECT count(*) AS n,
                          (extract(epoch FROM max(ts_utc) - min(ts_utc)) / 300)::bigint + 1 AS expected
                     FROM staging.stg_readings GROUP BY station_id) t""", "warning"),
        Check("COM-readings-null", "completitud", "staging", "Lecturas con alguna medida nula",
              _count("staging.stg_readings", "dq_null_measurement"), "warning"),
        Check("COM-events-road", "completitud", "staging", "Eventos de carretera sin road_id",
              _count("staging.stg_events", "road_missing"), "warning"),
    ]

    # Unicidad de claves
    for cid, table, key in (("stations", "staging.stg_stations", "station_id"),
                            ("pois", "staging.stg_pois", "poi_id"),
                            ("roads", "staging.stg_roads", "road_id"),
                            ("events", "staging.stg_events", "event_id"),
                            ("readings", "staging.stg_readings", "station_id, ts_utc")):
        checks.append(Check(f"UNI-{cid}", "unicidad", "staging", f"Clave única ({key})",
                            f"""SELECT COALESCE(sum(n - 1), 0)::bigint, COALESCE(sum(n), 0)::bigint
                                  FROM (SELECT count(*) AS n FROM {table} GROUP BY {key}) t"""))
    checks.append(Check("UNI-history", "unicidad", "staging", "Una sola versión vigente por evento",
                        """SELECT count(*) FILTER (WHERE n <> 1), count(*) FROM (
                             SELECT count(*) FILTER (WHERE is_current) AS n
                               FROM staging.stg_event_history GROUP BY event_id) t"""))

    # Rangos y validez
    for column, (low, high) in cfg["readings"]["ranges"].items():
        if not re.fullmatch(r"[a-z_]+", column):
            raise ValueError(f"Columna no válida en la configuración: {column}")
        checks.append(Check(f"RAN-{column}", "rangos", "staging", f"{column} entre {low} y {high}",
                            _count("staging.stg_readings", f"{column} < {float(low)} OR {column} > {float(high)}")))
    for name in ("stations", "pois", "events"):
        checks.append(Check(f"RAN-coords-{name}", "rangos", "staging", f"Coordenadas de {name} dentro de la isla",
                            _count(f"staging.stg_{name}", outside)))
    checks += [
        Check("RAN-severity", "rangos", "staging", "Gravedad dentro del dominio",
              _count("staging.stg_events", f"severity NOT IN ({severities})")),
        Check("RAN-duration", "rangos", "staging", "Fin posterior al inicio",
              _count("staging.stg_events", "resolved_at_utc <= started_at_utc")),
    ]

    # Integridad referencial
    def orphans(child, fk, parent, pk, extra="true"):
        return f"""SELECT count(*) FILTER (WHERE p.{pk} IS NULL), count(*)
                     FROM {child} c LEFT JOIN {parent} p ON p.{pk} = c.{fk} WHERE c.{fk} IS NOT NULL AND {extra}"""

    checks += [
        Check("REF-readings-station", "integridad", "staging", "Cada lectura apunta a una estación",
              orphans("staging.stg_readings", "station_id", "staging.stg_stations", "station_id")),
        Check("REF-events-road", "integridad", "staging", "road_id existe (salvo los ya marcados road_unresolved)",
              orphans("staging.stg_events", "road_id", "staging.stg_roads", "road_id", "NOT c.road_unresolved")),
        Check("REF-history-event", "integridad", "staging", "Cada versión pertenece a un evento",
              orphans("staging.stg_event_history", "event_id", "staging.stg_events", "event_id")),
        Check("REF-pois-type", "integridad", "staging", "Cada POI tiene un tipo del catálogo",
              orphans("staging.stg_pois", "type", "staging.stg_poi_types", "value")),
    ]

    # Coherencia de recuentos entre capas
    checks += [
        Check("CNT-transform", "recuentos", "meta", "records_in = staged + skipped_existing + quarantined",
              """SELECT count(*) FILTER (WHERE records_in <> staged + skipped_existing + quarantined
                                            OR ignored_conflicts > 0 OR status = 'failed'), count(*)
                   FROM meta.transform_entities WHERE run_id = %(run_id)s"""),
        Check("CNT-events", "recuentos", "raw->staging", "Eventos de raw presentes en staging o cuarentena",
              _ids_accounted("'events', 'event_detail'", "staging.stg_events", "event_id", "events")),
        Check("CNT-readings", "recuentos", "raw->staging", "Lecturas de raw presentes en staging o cuarentena",
              _ids_accounted("'readings'", "staging.stg_readings", "reading_id", "readings")),
    ]
    for name in ("events", "readings"):
        checks.append(Check(f"CNT-dw-{name}", "recuentos", "staging->dw", f"dw.fact_{name} = stg_{name}",
                            f"""SELECT abs((SELECT count(*) FROM staging.stg_{name})
                                          - (SELECT count(*) FROM dw.fact_{name})),
                                       (SELECT count(*) FROM staging.stg_{name})""",
                            requires=(f"dw.fact_{name}",)))

    # Fuentes externas
    for name, view in (("osm", "staging.stg_ext_osm_pois"), ("calendar", "staging.stg_ext_calendar")):
        checks.append(Check(f"EXT-{name}", "completitud", "externas", f"La fuente {name} tiene datos",
                            _not_empty(view)))
    return checks


def run_checks(store, checks, run_id) -> list:
    results = []
    for check in checks:
        if not all(store.table_exists(t) for t in check.requires):
            results.append(Result(check, "skipped"))
            continue
        violations, total = store.one(check.sql, {"run_id": run_id})
        # Un control de recuentos sin nada que contar no demuestra nada: no se da por superado.
        if check.dimension == "recuentos" and total == 0:
            results.append(Result(check, "skipped", violations, total))
            continue
        results.append(Result(check, "passed" if violations == 0 else "failed", violations, total))
    return results


def overall_status(results) -> str:
    bad = any(r.status == "failed" and r.check.severity == "error" for r in results)
    return "partial" if bad else "success"
