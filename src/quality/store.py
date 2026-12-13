"""Único acceso a PostgreSQL del bloque de calidad."""


class QualityStore:
    def __init__(self, conn):
        self.conn = conn

    def all(self, sql, params=None):
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql, params=None):
        return self.conn.execute(sql, params).fetchone()

    def table_exists(self, name):
        return self.one("SELECT to_regclass(%s) IS NOT NULL", (name,))[0]

    def save(self, run_id, results):
        for r in results:
            c = r.check
            self.conn.execute(
                """INSERT INTO meta.quality_results (run_id, check_id, dimension, layer, description,
                       severity, status, violations, total)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (run_id, check_id) DO UPDATE SET status = EXCLUDED.status,
                       violations = EXCLUDED.violations, total = EXCLUDED.total, checked_at = now()""",
                (run_id, c.check_id, c.dimension, c.layer, c.description, c.severity,
                 r.status, r.violations, r.total))
        self.conn.commit()
