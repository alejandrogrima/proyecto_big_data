"""Sustituto en memoria de PostgresStore para los tests unitarios (sin base de datos).

Implementa la misma interfaz y la misma semántica: idempotencia por
(endpoint, entity, ventana, página, sha256) y watermark que nunca retrocede.
"""
import json

from src.extract.store import sha256_text
from src.extract.timeutils import now_utc, parse_ts


class MemoryStore:
    def __init__(self):
        self.runs, self.run_endpoints, self.errors = {}, {}, []
        self.watermarks, self.responses, self._keys = {}, [], set()

    def start_run(self, run_id, mode, args):
        self.runs[run_id] = {"mode": mode, "status": "running", "args": args}

    def finish_run(self, run_id, status, requests, retries, records, errors, error_summary):
        self.runs[run_id].update(status=status, requests=requests, retries=retries,
                                 records=records, errors=errors)

    def save_run_endpoint(self, run_id, endpoint, entity, st):
        # saved_at hace el papel de pipeline_runs.started_at en la consulta de PostgresStore
        self.run_endpoints[(run_id, endpoint, entity)] = dict(st, saved_at=now_utc())

    def log_error(self, run_id, endpoint, entity, message, window=None, status=None, attempts=None):
        self.errors.append((run_id, endpoint, entity, message))

    def get_watermark(self, endpoint, entity="*"):
        return self.watermarks.get((endpoint, entity))

    def set_watermark(self, endpoint, entity, value, run_id):
        cur = self.watermarks.get((endpoint, entity))
        self.watermarks[(endpoint, entity)] = max(cur, value) if cur else value

    def reset_watermark(self, endpoint, entity=None):
        for k in [k for k in self.watermarks if k[0] == endpoint and (entity is None or k[1] == entity)]:
            del self.watermarks[k]

    def save_response(self, run_id, endpoint, entity, resp_meta, payload_text, record_count,
                      window=None, page=None, page_size=None, saturated=False, source="api",
                      advance_watermark=False):
        sha = sha256_text(payload_text)
        key = (endpoint, entity, window.start if window else None, window.end if window else None,
               page_size or 0, page or 0, sha)
        new = key not in self._keys
        if new:
            self._keys.add(key)
            self.responses.append({"run_id": run_id, "endpoint": endpoint, "entity": entity,
                                   "window": window, "payload": json.loads(payload_text),
                                   "record_count": record_count, "saturated": saturated,
                                   "params": resp_meta.get("params"), "source": source,
                                   "extracted_at": parse_ts(resp_meta.get("extracted_at"))})
        if advance_watermark and window is not None:
            self.set_watermark(endpoint, entity, window.end, run_id)
        return new

    def last_extracted_at(self, endpoint):
        dates = [r["extracted_at"] for r in self.responses if r["endpoint"] == endpoint and r["extracted_at"]]
        dates += [st["saved_at"] for (run_id, ep, _), st in self.run_endpoints.items()
                  if ep == endpoint and st.get("status") == "ok"
                  and self.runs.get(run_id, {}).get("mode") != "seed"]
        return max(dates) if dates else None

    def latest_inventory_ids(self, endpoint, id_field="id"):
        rows = [r for r in self.responses if r["endpoint"] == endpoint]
        if not rows:
            return []
        last = rows[-1]["run_id"]
        return sorted({i[id_field] for r in rows if r["run_id"] == last for i in r["payload"]["items"]})

    def coverage(self, endpoint):
        return [(r["entity"], r["window"].start, r["window"].end, r["run_id"], r["source"])
                for r in self.responses if r["endpoint"] == endpoint and r["window"]]

    def saturated_windows(self, endpoint):
        return [r for r in self.responses if r["endpoint"] == endpoint and r["saturated"]]

    # utilidades de los tests
    def records(self, endpoint, entity=None):
        out = {}
        for r in self.responses:
            if r["endpoint"] == endpoint and (entity is None or r["entity"] == entity):
                for rec in r["payload"]:
                    out[rec["id"]] = rec
        return out


def parse(s):
    return parse_ts(s)
