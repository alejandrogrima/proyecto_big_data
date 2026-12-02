"""Cliente HTTP: pausa entre peticiones, timeout y reintentos con espera exponencial.

Política (docs/decisiones.md · Extracción):
- Pausa fija de 0,1 s antes de cada petición, para no saturar la API.
- Hasta 5 reintentos con esperas de 1, 2, 4, 8 y 16 s ante 429, 5xx,
  timeouts y errores de conexión. Si la API manda Retry-After, se respeta.
- Cualquier otro 4xx (401, 404, 422...) es un error definitivo: no se reintenta.
"""
import time
from dataclasses import dataclass, field

import requests


class ApiError(Exception):
    def __init__(self, message, status=None, url=None, attempts=0):
        super().__init__(message)
        self.status = status
        self.url = url
        self.attempts = attempts


@dataclass
class ApiResponse:
    body: bytes
    status: int
    url: str
    params: dict
    attempts: int
    elapsed_ms: int
    headers: dict = field(default_factory=dict)

    @property
    def text(self):
        return self.body.decode("utf-8")


class ApiClient:
    def __init__(self, base_url, api_cfg, logger, sleep=time.sleep, session=None):
        self.base_url = base_url.rstrip("/")
        self.timeout = api_cfg["timeout_seconds"]
        self.pause = api_cfg.get("pause_seconds", 0.1)
        self.max_retries = api_cfg["max_retries"]
        self.backoff = list(api_cfg["backoff_seconds"])
        self.retry_statuses = set(api_cfg["retry_statuses"])
        self.log = logger
        self.sleep = sleep
        self.session = session or requests.Session()
        self.session.headers.setdefault("Accept-Encoding", "gzip")
        self.requests_total = 0
        self.retries_total = 0

    def delay_for(self, retry_number, retry_after=None):
        """Espera antes del reintento nº `retry_number` (1, 2, ...)."""
        base = self.backoff[min(retry_number, len(self.backoff)) - 1]
        return max(base, retry_after) if retry_after is not None else base

    def get(self, path, params=None):
        url = f"{self.base_url}{path}"
        params = dict(params or {})
        last = None
        for attempt in range(1, self.max_retries + 2):
            if self.pause:
                self.sleep(self.pause)
            self.requests_total += 1
            retry_after = None
            t0 = time.monotonic()
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
                elapsed = int((time.monotonic() - t0) * 1000)
                if r.status_code == 200:
                    return ApiResponse(r.content, 200, r.url, params, attempt, elapsed,
                                       {k: v for k, v in r.headers.items()
                                        if k.lower() in ("content-type", "date", "etag")})
                if r.status_code not in self.retry_statuses:
                    raise ApiError(f"HTTP {r.status_code} (no reintentable): {r.text[:200]}",
                                   r.status_code, r.url, attempt)
                last = f"HTTP {r.status_code}"
                ra = r.headers.get("Retry-After", "")
                retry_after = float(ra) if ra.replace(".", "", 1).isdigit() else None
                status = r.status_code
            except (requests.ConnectionError, requests.Timeout) as exc:
                last, status = f"{type(exc).__name__}: {exc}", None

            if attempt > self.max_retries:
                raise ApiError(f"Reintentos agotados ({self.max_retries}): {last}", status, url, attempt)
            delay = self.delay_for(attempt, retry_after)
            self.retries_total += 1
            self.log.warning("Intento %d fallido (%s) en %s · reintento en %ss", attempt, last, path, delay)
            self.sleep(delay)
