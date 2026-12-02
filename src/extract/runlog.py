"""Log de ejecución: fichero legible en logs/ y estadísticas por endpoint para meta.*"""
import logging
import os
import sys
import uuid

from .timeutils import now_utc


def new_run_id():
    return now_utc().strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]


def setup_logging(run_id, log_dir="logs", verbose=False):
    os.makedirs(log_dir, exist_ok=True)
    log = logging.getLogger(f"aruba.extract.{run_id}")
    log.setLevel(logging.DEBUG)
    log.propagate = False
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(os.path.join(log_dir, f"extract_{run_id}.log"), encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    ch.setFormatter(fmt)
    log.addHandler(fh)
    log.addHandler(ch)
    return log


def close_logging(log):
    for h in list(log.handlers):
        h.close()
        log.removeHandler(h)


def new_stats():
    return {"status": "pending", "requests": 0, "records": 0, "responses_new": 0,
            "windows_ok": 0, "windows_split": 0, "windows_saturated": 0,
            "unique_ids": None, "expected_total": None,
            "watermark_before": None, "watermark_after": None, "errors": []}


class RunStats:
    """Estadísticas de una ejecución, indexadas por (endpoint, entity)."""

    def __init__(self):
        self.items = {}

    def get(self, endpoint, entity="*"):
        return self.items.setdefault((endpoint, entity), new_stats())

    @property
    def errors(self):
        return sum(len(s["errors"]) for s in self.items.values())

    @property
    def records(self):
        return sum(s["records"] for s in self.items.values())

    @property
    def status(self):
        states = {s["status"] for s in self.items.values()}
        if "failed" in states:
            return "partial" if states - {"failed"} else "failed"
        return "success"

    def by_endpoint(self):
        out = {}
        for (ep, _), s in self.items.items():
            agg = out.setdefault(ep, {"records": 0, "requests": 0, "responses_new": 0,
                                      "errors": 0, "failed": 0})
            agg["records"] += s["records"]
            agg["requests"] += s["requests"]
            agg["responses_new"] += s["responses_new"]
            agg["errors"] += len(s["errors"])
            agg["failed"] += s["status"] == "failed"
        return out
