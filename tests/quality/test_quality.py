import pytest

from src.quality import checks, report
from src.transform.config import load_config


class FakeStore:
    def __init__(self, answer=(0, 10), tables=()):
        self.answer, self.tables = answer, set(tables)

    def one(self, sql, params=None):
        return self.answer

    def table_exists(self, name):
        return name in self.tables


@pytest.fixture
def all_checks():
    return checks.build_checks(load_config())


def test_check_ids_are_unique_and_cover_every_dimension(all_checks):
    ids = [c.check_id for c in all_checks]
    assert len(ids) == len(set(ids))
    assert {c.dimension for c in all_checks} >= {"completitud", "unicidad", "rangos", "integridad", "recuentos"}


def test_dw_checks_are_skipped_until_the_model_exists(all_checks):
    results = checks.run_checks(FakeStore(), all_checks, "r1")
    skipped = {r.check.check_id for r in results if r.status == "skipped"}
    assert skipped == {"CNT-dw-events", "CNT-dw-readings"}
    assert checks.overall_status(results) == "success"


def test_only_error_checks_change_the_status(all_checks):
    warnings = [c for c in all_checks if c.severity == "warning"]
    assert checks.overall_status(checks.run_checks(FakeStore((2, 10)), warnings, "r1")) == "success"
    assert checks.overall_status(checks.run_checks(FakeStore((2, 10)), all_checks, "r1")) == "partial"


def test_report_renders_matches_and_comparison(all_checks):
    metrics = {"run_id": "r1", "extracted": [("events", 72333)], "transformed": [], "staging": [("stg_events", 5)],
               "quarantine": [("readings", "R-READ-07", 3456, 3456)],
               "baseline": [("Duplicados", "6.912 filas", "cuarentena", 0, "duplicados")],
               "sources": [], "poi_distance_m": 200, "poi_match": [("police", 4, 3)], "emergency": [],
               "calendar": (10, 10, 1, 0)}
    text = report.render(checks.run_checks(FakeStore(), all_checks, "r1"), metrics, "success")
    assert "72.333" in text and "75.0 %" in text and "100.0 %" in text and "Comparación con la Fase 1" in text


def test_count_checks_with_nothing_to_count_are_skipped(all_checks):
    counts = [c for c in all_checks if c.check_id in ("CNT-events", "CNT-readings")]
    assert {r.status for r in checks.run_checks(FakeStore((0, 0)), counts, "r1")} == {"skipped"}
