"""StagingStore en memoria con la misma interfaz que src.transform.store.StagingStore.

Permite probar el flujo completo (idempotencia, watermark, duplicados, SCD2) sin PostgreSQL.
"""
from collections import defaultdict

from src.transform.catalog import RULES
from src.transform.lifecycle import HISTORY_COLS


class MemoryStaging:
    def __init__(self):
        self.responses = []                     # raw.api_responses simulado
        self.tables = defaultdict(dict)         # 'staging.stg_x' -> {clave: fila}
        self.quarantined = defaultdict(dict)    # entidad -> {(source_record_id, rule_id): registro}
        self.watermarks = {}
        self.history = []
        self.rule_results, self.entity_stats, self.diagnostics = {}, {}, []
        self.runs = {}
        self.commits = 0

    # ---- raw simulado
    def add_response(self, endpoint, entity, payload, extracted_at, run_id="extract1"):
        rid = len(self.responses) + 1
        self.responses.append({"response_id": rid, "run_id": run_id, "endpoint": endpoint, "entity": entity,
                               "extracted_at": extracted_at, "source": "test", "payload": payload})
        return rid

    # ---- interfaz
    def commit(self): self.commits += 1
    def rollback(self): pass
    def start_run(self, run_id, mode, args): self.runs[run_id] = {"mode": mode, "status": "running"}
    def finish_run(self, run_id, status, err): self.runs[run_id].update(status=status, error=err)
    def get_watermark(self, name): return self.watermarks.get(name, 0)
    def set_watermark(self, name, rid, run_id): self.watermarks[name] = max(self.watermarks.get(name, 0), rid)
    def reset_watermarks(self, names=None):
        for n in (names or list(self.watermarks)):
            self.watermarks.pop(n, None)
    def sync_catalog(self, rules): self.catalog = list(rules)
    def save_rule_results(self, run_id, hits, rules): self.rule_results[run_id] = dict(hits)
    def save_entity_stats(self, run_id, entity, st): self.entity_stats[(run_id, entity)] = st
    def save_diagnostic(self, run_id, name, result): self.diagnostics.append((name, result))

    def iter_responses(self, endpoints, after_id, batch=3):
        for r in self.responses:
            if r["endpoint"] in endpoints and r["response_id"] > after_id:
                yield r

    def upsert(self, table, rows, key, update=True, cols=None):
        n = 0
        t = self.tables[table]
        for r in rows:
            r = {c: r.get(c) for c in cols} if cols else dict(r)
            if table.endswith("stg_readings"):
                if r["reading_id"] in t or any(x["station_id"] == r["station_id"] and x["ts_utc"] == r["ts_utc"]
                                               for x in t.values()):
                    continue
                r.setdefault("is_station_outlier", False)
                t[r["reading_id"]] = {**r, "is_station_outlier": False}
                n += 1
                continue
            if r[key] in t and not update:
                continue
            old = t.get(r[key], {})
            t[r[key]] = {**old, **r}
            n += 1
        return n

    def quarantine(self, entity, records):
        n = 0
        for r in records:
            k = (r["source_record_id"], r["rule_id"])
            if k not in self.quarantined[entity]:
                self.quarantined[entity][k] = r
                n += 1
        return n

    def ids(self, table, col): return {str(v[col]) for v in self.tables[table].values()}

    def readings_between(self, sid, a, b):
        return [dict(r) for r in self.tables["staging.stg_readings"].values()
                if r["station_id"] == sid and a <= r["ts_utc"] <= b]

    def delete_readings(self, ids):
        for i in ids:
            self.tables["staging.stg_readings"].pop(i, None)
        return len(ids)

    def flag_station_outliers(self, a, b, max_dev, min_stations):
        rows = [r for r in self.tables["staging.stg_readings"].values() if a <= r["ts_utc"] < b]
        by_ts = defaultdict(list)
        for r in rows:
            by_ts[r["ts_utc"]].append(r)
        for lst in by_ts.values():
            for var, thr in max_dev.items():
                vals = sorted(r[var] for r in lst if r[var] is not None)
                if len(vals) < min_stations:
                    for r in lst: r["is_station_outlier"] = False
                    continue
                m = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
                for r in lst:
                    r["is_station_outlier"] = r[var] is not None and abs(r[var] - m) > thr
        return sum(1 for r in rows if r["is_station_outlier"])

    def current_versions(self, ids):
        return {h["event_id"]: dict(h) for h in self.history if h["is_current"] and h["event_id"] in ids}

    def write_versions(self, closing, new_rows):
        for eid, ver, valid_to in closing:
            for h in self.history:
                if h["event_id"] == eid and h["version_no"] == ver and h["is_current"]:
                    h["is_current"], h["valid_to"] = False, valid_to
        for r in new_rows:
            assert all(c in r for c in HISTORY_COLS)
            self.history.append(dict(r))

    def elapsed_active_events(self, now):
        keys = ("event_id", "started_at_utc", "resolved_at_utc", "resolved_at_local", "severity", "version_no")
        return [{k: e[k] for k in keys} for e in self.tables["staging.stg_events"].values()
                if e["is_active"] and e["resolved_at_utc"] is not None and e["resolved_at_utc"] <= now]

    def update_event_state(self, rows):
        for r in rows:
            e = self.tables["staging.stg_events"][r["event_id"]]
            e.update(is_active=r["is_active"], duration_h=r["duration_h"], observed_at=r["observed_at"],
                     version_no=r["version_no"])

    def uv_profile_by_month(self, tz): return getattr(self, "_uv", {})
    def daily_profile(self, tz): return getattr(self, "_daily", {})
