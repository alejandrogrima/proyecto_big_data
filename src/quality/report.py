"""Informe de calidad de una ejecución, en Markdown."""
from pathlib import Path


def _fmt(value):
    if value is None:
        return "—"
    return f"{value:,}".replace(",", ".") if isinstance(value, int) else str(value)


def _table(header, rows):
    if not rows:
        return ["_Sin datos en esta ejecución._", ""]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_fmt(v) for v in row) + " |" for row in rows]
    return lines + [""]


def _percent(part, total):
    return f"{100 * part / total:.1f} %" if total else "—"


def render(results, m, status) -> str:
    count = {s: sum(r.status == s for r in results) for s in ("passed", "failed", "skipped")}
    out = [f"# Informe de calidad · ejecución {m['run_id']}", "",
           f"Resultado de los controles: **{status}** · {count['passed']} superados, "
           f"{count['failed']} no superados, {count['skipped']} omitidos.", "",
           "## 1. Registros extraídos en esta ejecución", ""]
    out += _table(["Endpoint", "Registros"], m["extracted"])
    out += ["## 2. Transformación en esta ejecución", ""]
    out += _table(["Entidad", "Entran", "A staging", "Ya estaban", "A cuarentena"], m["transformed"])
    out += ["## 3. Total cargado en staging", ""]
    out += _table(["Tabla", "Filas"], m["staging"])
    out += ["Las tablas de `dw` se comprueban en los controles `CNT-dw-*` (omitidos mientras no existan).", ""]
    out += ["## 4. Cuarentena por motivo", ""]
    out += _table(["Entidad", "Regla", "Total", "De esta ejecución"], m["quarantine"])
    out += ["## 5. Controles", ""]
    out += _table(["Control", "Dimensión", "Capa", "Qué comprueba", "Gravedad", "Estado", "Incumplen", "De"],
                  [(r.check.check_id, r.check.dimension, r.check.layer, r.check.description,
                    r.check.severity, r.status, r.violations, r.total) for r in results])
    out += ["## 6. Comparación con la Fase 1", ""]
    out += _table(["Problema", "Fase 1", "Tratamiento", "Ahora", "Medida"], m["baseline"])
    out += ["(*) La cifra de la Fase 1 usa como referencia el 10/11/2026 aunque los datos llegaban al "
            "18/11/2026: está inflada y no es directamente comparable.", "",
            "## 7. Fuentes externas", ""]
    out += _table(["Fuente", "Registros", "Licencia", "Descargada"], m["sources"])
    out += [f"### POIs de la API que cruzan con OSM (misma categoría a menos de {m['poi_distance_m']} m)", ""]
    rows = [(t, n, hit, _percent(hit, n)) for t, n, hit in m["poi_match"]]
    total, hits = sum(r[1] for r in rows), sum(r[2] for r in rows)
    if rows:
        rows.append(("**Total**", total, hits, _percent(hits, total)))
    out += _table(["Categoría", "POIs API", "Cruzan", "%"], rows)
    out += ["### Distancia en línea recta de cada evento al servicio de OSM más cercano", ""]
    out += _table(["Servicio", "Mediana (m)", "Percentil 90 (m)", "Eventos con distancia"], m["emergency"])
    events, covered, holiday, carnival = m["calendar"]
    out += ["### Cruce de eventos con el calendario (por fecha local)", "",
            f"- Eventos dentro del periodo del calendario: {_fmt(covered)} de {_fmt(events)} ({_percent(covered, events)}).",
            f"- En festivo: {_fmt(holiday)} ({_percent(holiday, events)}).",
            f"- En Carnaval: {_fmt(carnival)} ({_percent(carnival, events)}).", ""]
    return "\n".join(out)


def write(text, run_id, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"quality_{run_id}.md"
    path.write_text(text, encoding="utf-8")
    return path
