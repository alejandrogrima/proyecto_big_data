"""Recuentos por entidad y registros de cuarentena."""
import json
from dataclasses import asdict, dataclass


@dataclass
class EntityStats:
    """Cuadre de recuentos (lo usa la Persona C en los controles entre capas):

        records_in == staged + skipped_existing + quarantined

    - staged: filas escritas en staging (insertadas o actualizadas por upsert)
    - skipped_existing: ya estaban en staging (misma id) o son versiones antiguas
    - quarantined: registros de esta ejecución enviados a quarantine
    - moved_to_quarantine: filas que YA estaban en staging y se retiran a cuarentena
      (p. ej. la serie perdedora del día duplicado llegada en una ejecución anterior);
      no entran en la identidad porque no son registros de esta ejecución.
    """
    status: str = "pending"
    responses: int = 0
    records_in: int = 0
    staged: int = 0
    skipped_existing: int = 0
    quarantined: int = 0
    moved_to_quarantine: int = 0
    ignored_conflicts: int = 0     # filas que Postgres descartó por clave única (no debería pasar)
    error: str = None

    def reconciles(self):
        return self.records_in == self.staged + self.skipped_existing + self.quarantined

    def as_dict(self):
        return asdict(self)


def quarantine_record(raw, rej, resp, index, run_id):
    """Fila de quarantine.<entidad>: el registro ORIGINAL + regla + motivo + run_id."""
    rid = raw.get("id") if isinstance(raw, dict) else None
    source_id = str(rid) if rid not in (None, "") else f"NOID:{resp['response_id']}:{index}"
    return {"source_record_id": source_id, "rule_id": rej.rule_id, "reason": rej.reason[:1000],
            "payload": json.dumps(raw, default=str, ensure_ascii=False),
            "source_response_id": resp["response_id"], "run_id": run_id}


def quarantine_from_row(row, rule_id, reason, source_id, response_id, run_id):
    """Cuarentena de una fila ya transformada (cuando no se conserva el original)."""
    return {"source_record_id": source_id, "rule_id": rule_id, "reason": reason[:1000],
            "payload": json.dumps(row, default=str, ensure_ascii=False),
            "source_response_id": response_id, "run_id": run_id}
