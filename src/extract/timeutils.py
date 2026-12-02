"""Fechas: todo se maneja como datetime con zona, en UTC."""
from datetime import datetime, timedelta, timezone

UTC = timezone.utc


def parse_ts(value):
    """ISO-8601 (con 'Z' u offset) -> datetime UTC. None -> None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC)


def iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_utc():
    return datetime.now(UTC).replace(microsecond=0)


def floor_to(dt, minutes):
    """Redondea hacia abajo a un múltiplo de `minutes` minutos."""
    dt = dt.replace(second=0, microsecond=0)
    return dt - timedelta(minutes=dt.minute % minutes) if minutes > 0 else dt
