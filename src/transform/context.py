"""Contexto de una ejecución de la transformación."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .timeutils import UTC, get_zone


@dataclass
class Ctx:
    cfg: dict
    run_id: str
    now: datetime
    src_tz: object
    local_tz: object
    station_ids: set = field(default_factory=set)
    road_ids: set = field(default_factory=set)
    poi_types: set = field(default_factory=set)
    road_types: set = field(default_factory=set)
    observed_at: datetime = None          # extracted_at de la respuesta que se procesa
    source_response_id: int = None
    hits: Counter = field(default_factory=Counter)   # registros afectados por regla
    inventory_seen: dict = field(default_factory=dict)
    ts_range: list = field(default_factory=lambda: [None, None])  # lecturas nuevas: min/max ts_utc

    def hit(self, rule_id, n=1):
        self.hits[rule_id] += n

    def touch_ts(self, ts):
        lo, hi = self.ts_range
        self.ts_range = [ts if lo is None or ts < lo else lo, ts if hi is None or ts > hi else hi]


def make_ctx(cfg, run_id, now):
    t = cfg["time"]
    return Ctx(cfg=cfg, run_id=run_id, now=now.astimezone(UTC),
               src_tz=get_zone(t["source_timezone"]), local_tz=get_zone(t["local_timezone"]))
