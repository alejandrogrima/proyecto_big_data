"""Auditoría de raw: ¿cubren las ventanas guardadas todo el periodo sin huecos?

- Huecos: tramos entre history_start y el watermark sin ninguna ventana guardada.
- Solapes dentro de una misma ejecución: no debería haber ninguno (ventanas [ini, fin)).
- Solapes entre ejecuciones: en eventos son la relectura de 7 días (esperados);
  en lecturas solo aparecen si se hizo una recarga puntual con --since.
"""
from collections import defaultdict

from .timeutils import iso, parse_ts
from .windows import Window, find_gaps_and_overlaps


def audit(store, cfg, log):
    ok = True
    history = parse_ts(cfg["time"]["history_start"])
    for endpoint in ("readings", "events"):
        rows = store.coverage(endpoint)
        if not rows:
            log.info("%s: sin datos en raw", endpoint)
            continue
        by_entity = defaultdict(list)
        for entity, a, b, run, _src in rows:
            by_entity[entity].append((Window(a, b), run))
        for entity, items in sorted(by_entity.items()):
            wm = store.get_watermark(endpoint, entity)
            gaps, cross = find_gaps_and_overlaps([w for w, _ in items], history, wm)
            per_run = defaultdict(list)
            for w, run in items:
                per_run[run].append(w)
            same_run = sum(len(find_gaps_and_overlaps(ws)[1]) for ws in per_run.values())
            status = "OK" if not gaps and not same_run else "REVISAR"
            ok &= status == "OK"
            key = endpoint if entity == "*" else f"{endpoint}[{entity}]"
            log.info("%-50s %s · %d ventanas · watermark %s · huecos %d · solapes en una ejecución %d"
                     " · relecturas entre ejecuciones %d", key, status, len(items),
                     iso(wm) if wm else "-", len(gaps), same_run, len(cross))
            for g in gaps[:5]:
                log.warning("   hueco %s", g)
        sat = store.saturated_windows(endpoint)
        if sat:
            ok = False
            log.warning("%s: %d ventanas saturadas (pueden faltar datos)", endpoint, len(sat))
    return ok
