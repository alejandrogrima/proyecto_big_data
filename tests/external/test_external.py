from datetime import date

import pytest
import requests

from src.external import holidays_aw, osm, run as external
from src.external.config import load_config


@pytest.fixture
def cfg():
    return load_config()


def element(i, tags, lat=12.52, lon=-70.03, kind="node"):
    el = {"type": kind, "id": i, "tags": tags}
    el.update({"lat": lat, "lon": lon} if kind == "node" else {"center": {"lat": lat, "lon": lon}})
    return el


def test_query_uses_the_island_bounding_box(cfg):
    assert "(12.38,-70.1,12.66,-69.84)" in osm.build_query(cfg)


def test_parse_keeps_known_categories_inside_the_island(cfg):
    body = {"elements": [
        element(1, {"amenity": "hospital", "name": "H"}),
        element(2, {"tourism": "hotel"}, kind="way"),
        element(3, {"amenity": "police"}, lat=11.0),     # fuera de la isla
        element(4, {"amenity": "bench"}),                # categoría que no interesa
        element(1, {"amenity": "hospital", "name": "H"}),  # repetido
    ]}
    assert [(r["osm_id"], r["category"]) for r in osm.parse(body, cfg)] == [
        ("node/1", "hospital"), ("way/2", "hotel")]


class Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def json(self):
        return self.body


def test_fetch_falls_back_to_the_next_server(cfg):
    answers = [Response(502, {}), Response(200, {"elements": [], "remark": "timeout"}),
               Response(200, {"elements": [element(1, {"amenity": "police"})]})]
    url, body = osm.fetch(cfg, post=lambda *a, **k: answers.pop(0), sleep=lambda s: None)
    assert url == cfg["osm"]["urls"][2] and len(body["elements"]) == 1


def test_fetch_gives_up_with_a_clear_error(cfg):
    with pytest.raises(osm.SourceError):
        osm.fetch(cfg, post=lambda *a, **k: Response(502, {}), sleep=lambda s: None)


def test_carnival_is_derived_from_easter():
    assert holidays_aw.carnival_days(2026) == [date(2026, 2, 15), date(2026, 2, 16), date(2026, 2, 17)]


def test_calendar_has_holidays_and_carnival(cfg):
    rows = {r["date"]: r for r in holidays_aw.build_calendar(cfg, date(2026, 12, 8))}
    assert rows["2026-01-01"]["is_holiday"]
    assert rows["2026-02-17"]["is_carnival"]
    assert min(rows) >= "2019-01-01" and max(rows) <= "2027-12-31"


class FakeStore:
    def __init__(self, fresh=False):
        self.fresh, self.rolled_back = fresh, False

    def is_fresh(self, source, days):
        return self.fresh

    def has_copy(self, source):
        return False

    def rollback(self):
        self.rolled_back = True


def test_a_failing_source_does_not_stop_the_others(cfg):
    def broken(*args):
        raise osm.SourceError("caído")
    store = FakeStore()
    result = external.run(None, "r1", store=store, cfg=cfg, loaders={"osm": broken, "calendar": lambda *a: 3})
    assert result["status"] == "partial" and result["sources"]["calendar"] == 3 and store.rolled_back


def test_fresh_osm_copy_is_not_downloaded_again(cfg):
    def must_not_run(*args):
        raise AssertionError("no debía descargar")
    result = external.run(None, "r1", store=FakeStore(fresh=True), cfg=cfg, loaders={"osm": must_not_run})
    assert result == {"status": "success", "sources": {"osm": "vigente"}}
