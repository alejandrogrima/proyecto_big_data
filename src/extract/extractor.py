"""Orquestación de la extracción: inventario -> lecturas -> eventos (+ detalle de activos)."""
import json
import os
from dataclasses import dataclass, field
from datetime import timedelta

import requests

from .http_client import ApiClient, ApiError
from .inventory import extract_catalog, extract_paginated
from .runlog import RunStats, close_logging, new_run_id, setup_logging
from .store import PostgresStore
from .timeseries import extract_events, extract_readings
from .timeutils import now_utc

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_CONFIG = os.path.join(ROOT, "config", "extract.json")
INVENTORY_ORDER = ["stations", "pois", "roads", "poi_types", "road_types"]
ALL_ENDPOINTS = INVENTORY_ORDER + ["readings", "events"]


def load_config(path=None):
    with open(path or DEFAULT_CONFIG, encoding="utf-8") as f:
        return json.load(f)


def load_dotenv(path=os.path.join(ROOT, ".env")):
    """Carga .env sin dependencias extra (no pisa variables ya definidas)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Context:
    cfg: dict
    store: PostgresStore
    client: ApiClient
    log: object
    run_id: str
    mode: str = "incremental"
    since: str = None
    until: str = None
    dry_run: bool = False
    now: object = field(default_factory=now_utc)
    stats: RunStats = field(default_factory=RunStats)


def run_extract(conn, mode="incremental", endpoints=None, since=None, until=None, dry_run=False,
                cfg=None, client=None, run_id=None, log_dir=None, verbose=False, now=None,
                store=None, manage_run=True):
    """Ejecuta la extracción y devuelve un resumen (dict).

    mode: 'incremental' (desde el watermark) o 'full' (desde history_start).
    manage_run: True cuando se usa sola (python -m src.extract): crea y cierra su fila
    en meta.pipeline_runs. False cuando la llama main.py, que ya ha creado la ejecución
    con su run_id: entonces solo rellena meta.run_endpoints y meta.run_errors.
    """
    cfg = cfg or load_config()
    run_id = run_id or new_run_id()
    log = setup_logging(run_id, log_dir or os.path.join(ROOT, "logs"), verbose)
    store = store or PostgresStore(conn)
    base_url = os.environ.get("ARUBA_API_URL", cfg["api"]["default_base_url"])
    client = client or ApiClient(base_url, cfg["api"], log)
    ctx = Context(cfg, store, client, log, run_id, mode, since, until, dry_run, now or now_utc())
    wanted = [e for e in ALL_ENDPOINTS if not endpoints or e in endpoints]
    unknown = set(endpoints or []) - set(ALL_ENDPOINTS)
    if unknown:
        raise ValueError(f"Endpoints desconocidos: {sorted(unknown)}")

    if manage_run:
        store.start_run(run_id, mode, {"endpoints": wanted, "since": since, "until": until,
                                       "dry_run": dry_run, "base_url": base_url})
    log.info("Run %s · modo %s · %s", run_id, mode, ", ".join(wanted))
    try:
        if not dry_run and not _api_reachable(client, cfg, log):
            raise _ApiUnreachable()
        station_ids = None
        refresh_hours = cfg["inventory"].get("refresh_hours", 0)
        for name in [e for e in INVENTORY_ORDER if e in wanted]:
            icfg = cfg["inventory"][name]
            # En incremental, el inventario (casi estático) solo se vuelve a descargar si
            # la última copia tiene más de refresh_hours. En full, o si se pide
            # expresamente con -e, se descarga siempre.
            if mode == "incremental" and not endpoints and _inventory_is_fresh(store, name, refresh_hours):
                ctx.stats.get(name)["status"] = "up_to_date"
                log.info("%s: copia de hace menos de %d h, no se vuelve a descargar", name, refresh_hours)
                continue
            try:
                if dry_run:
                    log.info("[dry-run] inventario %s", name)
                    ctx.stats.get(name)["status"] = "dry_run"
                elif icfg["page_size"]:
                    items = extract_paginated(ctx, name, icfg["path"], icfg["page_size"],
                                              cfg["inventory"]["retry_page_sizes"])
                    if name == "stations":
                        station_ids = [s["id"] for s in items]
                else:
                    extract_catalog(ctx, name, icfg["path"])
            except (ApiError, ValueError) as exc:
                _fail(ctx, name, "*", exc)

        if "readings" in wanted:
            station_ids = station_ids or store.latest_inventory_ids("stations")
            if not station_ids:
                _fail(ctx, "readings", "*", RuntimeError(
                    "No hay estaciones: ejecuta antes el inventario (o --seed)"))
            else:
                extract_readings(ctx, station_ids)
        if "events" in wanted:
            extract_events(ctx)
    except _ApiUnreachable:
        _fail(ctx, "api", "*", RuntimeError(API_UNREACHABLE_MSG))
    finally:
        for (ep, ent), st in ctx.stats.items.items():
            if st["status"] == "pending":
                st["status"] = "ok"
            store.save_run_endpoint(run_id, ep, ent, st)
        status = ctx.stats.status
        errors = ctx.stats.errors
        summary_err = "; ".join(e for s in ctx.stats.items.values() for e in s["errors"])[:2000] or None
        if manage_run:
            store.finish_run(run_id, status, client.requests_total, client.retries_total,
                             ctx.stats.records, errors, summary_err)
        log.info("Fin %s · estado=%s · peticiones=%d · reintentos=%d · registros=%d · errores=%d",
                 run_id, status, client.requests_total, client.retries_total, ctx.stats.records, errors)
        close_logging(log)

    return {"run_id": run_id, "status": status, "requests": client.requests_total,
            "retries": client.retries_total, "records": ctx.stats.records, "errors": errors,
            "endpoints": ctx.stats.by_endpoint(),
            "detail": {f"{ep}|{ent}": st for (ep, ent), st in ctx.stats.items.items()}}


API_UNREACHABLE_MSG = ("La API no responde (¿está conectada la VPN?). No se ha extraído nada "
                       "y los watermarks no cambian: vuelve a ejecutar cuando haya conexión.")


class _ApiUnreachable(Exception):
    """La comprobación previa no llega a la API: no tiene sentido seguir."""


def _api_reachable(client, cfg, log):
    """Comprueba en unos segundos que hay conexión con la API antes de extraer.

    Cuenta como accesible cualquier respuesta HTTP (aunque sea un error): lo que se
    detecta es la falta de red (VPN caída, servidor apagado). Sin esto, cada endpoint
    agotaría sus 5 reintentos y una ejecución sin VPN tardaría más de media hora.
    """
    path = cfg["api"].get("health_path")
    if not path:
        return True
    url = client.base_url.split("/api/")[0] + path
    try:
        client.session.get(url, timeout=cfg["api"].get("health_timeout_seconds", 10))
        return True
    except (requests.ConnectionError, requests.Timeout) as exc:
        log.error("Sin conexión con la API en %s: %s", url, exc)
        return False


def _inventory_is_fresh(store, endpoint, refresh_hours):
    """True si la última descarga de ese inventario tiene menos de refresh_hours.

    Se compara con el reloj real porque extracted_at también se guarda con el reloj real.
    """
    if not refresh_hours:
        return False
    last = store.last_extracted_at(endpoint)
    return last is not None and now_utc() - last < timedelta(hours=refresh_hours)


def _fail(ctx, endpoint, entity, exc):
    st = ctx.stats.get(endpoint, entity)
    st["status"] = "failed"
    st["errors"].append(str(exc))
    ctx.store.log_error(ctx.run_id, endpoint, entity, str(exc), None,
                        getattr(exc, "status", None), getattr(exc, "attempts", None))
    ctx.log.error("%s FALLIDO: %s", endpoint, exc)
