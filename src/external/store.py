"""Único acceso a PostgreSQL del bloque de fuentes externas."""
import hashlib
import json


class ExternalStore:
    def __init__(self, conn):
        self.conn = conn

    def is_fresh(self, source: str, max_age_days: int) -> bool:
        row = self.conn.execute(
            """SELECT count(*) FROM raw.ext_downloads
                WHERE source = %s AND checked_at > now() - make_interval(days => %s)""",
            (source, max_age_days)).fetchone()
        return row[0] > 0

    def has_copy(self, source: str) -> bool:
        return self.conn.execute("SELECT count(*) FROM raw.ext_downloads WHERE source = %s",
                                 (source,)).fetchone()[0] > 0

    def save(self, source, url, license_, request, records, run_id, original=None) -> None:
        """Guarda la respuesta original y los registros extraídos de ella."""
        payload = {"records": records, "original": original}
        sha = hashlib.sha256(json.dumps(records, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.conn.execute(
            """INSERT INTO raw.ext_downloads
                 (source, url, license, request, record_count, payload, payload_sha256, run_id)
               VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s)
               ON CONFLICT (source, payload_sha256) DO UPDATE SET checked_at = now()""",
            (source, url, license_, request, len(records),
             json.dumps(payload, ensure_ascii=False), sha, run_id))
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()
