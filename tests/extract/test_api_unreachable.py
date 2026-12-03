"""Sin conexión con la API (p. ej. VPN caída), la extracción se detiene en segundos,
sin reintentar endpoint por endpoint y sin mover ningún watermark."""
import copy
import logging
import socket
import time

from src.extract.extractor import run_extract
from src.extract.http_client import ApiClient
from tests.extract.conftest import dt
from tests.extract.memory_store import MemoryStore


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                       # nadie escucha en este puerto
    return port


def test_unreachable_api_fails_fast_and_keeps_watermarks(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("ARUBA_API_URL", raising=False)
    c = copy.deepcopy(cfg)
    c["api"]["default_base_url"] = f"http://127.0.0.1:{_closed_port()}/api/v1"
    c["api"]["health_timeout_seconds"] = 2
    log = logging.getLogger("test")
    client = ApiClient(c["api"]["default_base_url"], c["api"], log, sleep=lambda s: None)
    store = MemoryStore()
    store.set_watermark("events", "*", dt("2020-01-02T00:00:00Z"), "anterior")

    t0 = time.monotonic()
    s = run_extract(None, cfg=c, client=client, store=store, until="2020-01-03T00:00:00Z",
                    log_dir=str(tmp_path / "logs"), now=dt("2020-01-03T00:00:00Z"))

    assert time.monotonic() - t0 < 10
    assert s["status"] == "failed"
    assert "VPN" in s["detail"]["api|*"]["errors"][0]
    assert client.requests_total == 0                       # ni un solo endpoint intentado
    assert store.get_watermark("events") == dt("2020-01-02T00:00:00Z")
    assert store.responses == []
