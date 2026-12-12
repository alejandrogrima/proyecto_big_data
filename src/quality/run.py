"""CALIDAD AUTOMATIZADA — comprobaciones en cada carga + informe.

Salida: meta.quality_results y reports/quality_<run_id>.md. Ver docs/calidad.md.
"""
from src.external.config import load_config as load_external_config
from src.transform.config import load_config as load_transform_config
from src.utils.config import ROOT
from src.utils.logger import get_logger

from . import checks, metrics, report
from .store import QualityStore

log = get_logger(__name__)


def run(conn, run_id: str) -> dict:
    store = QualityStore(conn)
    results = checks.run_checks(store, checks.build_checks(load_transform_config()), run_id)
    store.save(run_id, results)
    status = checks.overall_status(results)
    distance = load_external_config()["match"]["poi_max_distance_m"]
    path = report.write(report.render(results, metrics.collect(store, run_id, distance), status),
                        run_id, ROOT / "reports")
    conn.commit()
    for r in results:
        if r.status == "failed":
            log.warning("[run %s] %s (%s): %s de %s", run_id, r.check.check_id, r.check.severity,
                        r.violations, r.total)
    log.info("[run %s] Calidad %s · informe en %s", run_id, status, path)
    return {"status": status, "report": str(path),
            "failed": [r.check.check_id for r in results if r.status == "failed"]}
