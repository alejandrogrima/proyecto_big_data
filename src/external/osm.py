"""OpenStreetMap (Overpass API): servicios de emergencia, colegios y hoteles de Aruba."""
import time

import requests

from src.utils.logger import get_logger

log = get_logger(__name__)


class SourceError(RuntimeError):
    """La fuente externa no ha devuelto datos utilizables."""


def build_query(cfg: dict) -> str:
    """Consulta Overpass por la caja de la isla (sur, oeste, norte, este)."""
    (south, north), (west, east) = cfg["bbox"]["lat"], cfg["bbox"]["lon"]
    box = f"({south},{west},{north},{east})"
    osm = cfg["osm"]
    amenity = "|".join(osm["amenities"])
    tourism = "|".join(osm["tourism"])
    return (f'[out:json][timeout:90];(nwr["amenity"~"^({amenity})$"]{box};'
            f'nwr["tourism"~"^({tourism})$"]{box};);out center tags;')


def fetch(cfg: dict, post=requests.post, sleep=time.sleep):
    """Prueba cada servidor, con varias vueltas. Devuelve (url, respuesta JSON)."""
    osm, query, errors = cfg["osm"], build_query(cfg), []
    for round_no in range(osm["rounds"]):
        for url in osm["urls"]:
            try:
                r = post(url, data={"data": query}, headers={"User-Agent": osm["user_agent"]},
                         timeout=osm["timeout_seconds"])
                r.raise_for_status()
                body = r.json()
                # Overpass responde 200 aunque la consulta se corte: lo avisa en 'remark'.
                if body.get("remark"):
                    raise SourceError(body["remark"])
                if not body.get("elements"):
                    raise SourceError("respuesta sin elementos")
                return url, body
            except (requests.RequestException, ValueError, SourceError) as exc:
                errors.append(f"{url}: {exc}")
                log.warning("OSM: fallo en %s (%s)", url, exc)
        if round_no < osm["rounds"] - 1:
            sleep(osm["pause_seconds"] * (round_no + 1))
    raise SourceError("OSM no disponible: " + " | ".join(errors[-3:]))


def parse(body: dict, cfg: dict) -> list:
    """Un registro por elemento con categoría y coordenadas dentro de la isla."""
    (south, north), (west, east) = cfg["bbox"]["lat"], cfg["bbox"]["lon"]
    records = {}
    for el in body.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("amenity") in cfg["osm"]["amenities"]:
            category = tags["amenity"]
        elif tags.get("tourism") in cfg["osm"]["tourism"]:
            category = tags["tourism"]
        else:
            continue
        point = el if "lat" in el else el.get("center", {})   # ways y relations traen 'center'
        lat, lon = point.get("lat"), point.get("lon")
        if lat is None or lon is None or not (south <= lat <= north and west <= lon <= east):
            continue
        osm_id = f"{el['type']}/{el['id']}"
        records[osm_id] = {"osm_id": osm_id, "category": category, "name": tags.get("name"),
                           "latitude": lat, "longitude": lon}
    return sorted(records.values(), key=lambda r: r["osm_id"])
