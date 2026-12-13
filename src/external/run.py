"""FUENTES EXTERNAS — fuentes públicas → esquema raw.

Salida: raw.ext_downloads (respuesta original + fuente, licencia, fecha y run_id) y las vistas
staging.stg_ext_osm_pois y staging.stg_ext_calendar. Ver docs/fuentes_externas.md.

Si una fuente falla, el resto del pipeline sigue: la ejecución queda como 'partial' y se
mantiene la última copia descargada.
"""
from datetime import date

from src.utils.logger import get_logger

from . import holidays_aw, osm
from .config import load_config
from .store import ExternalStore

log = get_logger(__name__)


def _load_osm(store, cfg, run_id):
    url, body = osm.fetch(cfg)
    records = osm.parse(body, cfg)
    if not records:
        raise osm.SourceError("ningún elemento válido dentro de la isla")
    store.save("osm", url, cfg["osm"]["license"], osm.build_query(cfg), records, run_id, original=body)
    return len(records)


def _load_calendar(store, cfg, run_id):
    records = holidays_aw.build_calendar(cfg, date.today())
    store.save("calendar", "python://holidays", cfg["calendar"]["license"],
               f"country={cfg['calendar']['country']}", records, run_id)
    return len(records)


def run(conn, run_id: str, store=None, cfg=None, loaders=None) -> dict:
    cfg = cfg or load_config()
    store = store or ExternalStore(conn)
    loaders = loaders or {"osm": _load_osm, "calendar": _load_calendar}
    summary = {"status": "success", "sources": {}}
    for source, loader in loaders.items():
        try:
            # El calendario se calcula en local (es barato); OSM solo se vuelve a pedir si caduca.
            if source == "osm" and store.is_fresh(source, cfg["refresh_days"]):
                summary["sources"][source] = "vigente"
                log.info("[run %s] %s: la copia tiene menos de %d días, no se descarga",
                         run_id, source, cfg["refresh_days"])
                continue
            n = loader(store, cfg, run_id)
            summary["sources"][source] = n
            log.info("[run %s] %s: %d registros", run_id, source, n)
        except Exception as exc:
            store.rollback()
            summary["status"] = "partial"
            summary["sources"][source] = f"error: {exc}"[:300]
            kept = "se mantiene la copia anterior" if store.has_copy(source) else "no hay copia anterior"
            log.error("[run %s] %s falló (%s): %s", run_id, source, kept, exc)
    return summary
