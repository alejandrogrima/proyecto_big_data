"""API falsa que imita a la real (comprobado el 01/12/2026), con sus defectos:

- /api/v1 como prefijo; inventario paginado {items,total,limit,offset,has_more}
- /roads con orden no único: en cada borde de página repite el último tramo de la
  página anterior y se salta uno (como en la Fase 1)
- lecturas y eventos: `from`/`to` INCLUSIVOS, orden descendente,
  limit por defecto 1.000 y máximo 10.000 (422 por encima)
- /events/{id}
- un 503 cada `fail_every` peticiones (fallos intermitentes)
"""
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

UTC = timezone.utc
STATIONS = ["st-a", "st-b"]
N_ROADS = 47
N_POIS = 60
ORIGIN = datetime(2019, 12, 31, 23, 0, tzinfo=UTC)


def z(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def p(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def readings(station, start, end):
    """Una lectura cada 5 min, extremos incluidos, de más reciente a más antigua."""
    first = max(start, ORIGIN)
    step = 300
    secs = int((first - ORIGIN).total_seconds())
    t = ORIGIN + timedelta(seconds=-(-secs // step) * step)  # primer múltiplo de 5 min >= from
    out = []
    while t <= end:
        out.append({"id": f"{station}-{z(t)}", "station_id": station, "timestamp": z(t),
                    "temperature_c": 28.0, "wind_direction_deg": 45})
        t += timedelta(minutes=5)
    return out[::-1]


def event_at(k, now):
    t = ORIGIN + timedelta(hours=1) + timedelta(seconds=3000 * k)
    resolved = t + timedelta(hours=2)
    return {"id": f"ev{k}", "type": "accident", "severity": "low", "started_at": z(t),
            "resolved_at": z(resolved)}


def events(start, end, now):
    k = max(0, int((start - ORIGIN - timedelta(hours=1)).total_seconds() // 3000))
    out = []
    while True:
        e = event_at(k, now)
        t = p(e["started_at"])
        if t > end:
            break
        if t >= start:
            out.append(e)
        k += 1
    return out[::-1]


def page(items, offset, limit):
    return {"items": items[offset:offset + limit], "total": len(items), "limit": limit,
            "offset": offset, "has_more": offset + limit < len(items)}


def roads_page(offset, limit):
    ids = [f"rd{i:03d}" for i in range(N_ROADS)]
    chunk = ids[offset:offset + limit]
    if offset and chunk:
        chunk[0] = ids[offset - 1]  # defecto: repite el último de la página anterior, se salta uno
    return {"items": [{"id": i} for i in chunk], "total": N_ROADS, "limit": limit,
            "offset": offset, "has_more": offset + limit < N_ROADS}


class State:
    def __init__(self):
        self.requests = 0
        self.fail_every = 9
        self.events_down_from = None
        self.now = datetime(2026, 12, 1, tzinfo=UTC)


def make_handler(state):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            state.requests += 1
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if state.fail_every and state.requests % state.fail_every == 0:
                return self.send(503, {"detail": "temporarily unavailable"})
            path = u.path
            if path == "/health":
                return self.send(200, {"status": "ok"})
            if not path.startswith("/api/v1/"):
                return self.send(404, {"detail": "Not Found"})
            parts = path[len("/api/v1/"):].strip("/").split("/")
            lim, off = int(q.get("limit", 1000)), int(q.get("offset", 0))
            if lim > 10000:
                return self.send(422, {"detail": "limit <= 10000"})
            if parts == ["stations"]:
                return self.send(200, page([{"id": s, "code": s.upper()} for s in STATIONS], off, min(lim, 20)))
            if parts == ["pois"]:
                return self.send(200, page([{"id": f"poi{i}"} for i in range(N_POIS)], off, min(lim, 50)))
            if parts == ["roads"]:
                return self.send(200, roads_page(off, min(lim, 20)))
            if parts in (["pois", "types"], ["roads", "types"]):
                return self.send(200, [{"value": "a"}, {"value": "b"}])
            if len(parts) == 3 and parts[0] == "stations" and parts[2] == "readings":
                return self.send(200, readings(parts[1], p(q["from"]), p(q["to"]))[:lim])
            if parts == ["events"]:
                start = p(q["from"])
                if state.events_down_from and start >= state.events_down_from:
                    return self.send(500, {"detail": "boom"})
                return self.send(200, events(start, p(q["to"]), state.now)[:lim])
            if len(parts) == 2 and parts[0] == "events":
                return self.send(200, event_at(int(parts[1][2:]), state.now))
            if parts[0] == "export":
                return self.send(401, {"detail": "Not authenticated"})
            return self.send(404, {"detail": "Not Found"})
    return H


def start_server():
    state = State()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state, f"http://127.0.0.1:{srv.server_address[1]}/api/v1"
