"""Fechas de la transformación.

Decisión (documento de propuestas): la API etiqueta los timestamps como UTC ('Z')
pero se comportan como hora local. Se interpreta la marca de reloj en la zona
`source_timezone`, se convierte a UTC (`*_utc`) y se guarda también la hora local
de Aruba (`*_local`, sin zona: timestamp sin time zone, para que Power BI no la
reinterprete según la sesión).
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def get_zone(name):
    try:
        return ZoneInfo(name)
    except Exception as exc:  # falta tzdata en Windows, nombre mal escrito...
        raise RuntimeError(f"Zona horaria '{name}' no disponible ({exc}). "
                           "Instala la dependencia: pip install tzdata") from exc


def parse_wall_clock(value):
    """'2026-10-31T10:05:00Z' -> datetime SIN zona con la marca de reloj (la 'Z' se ignora).

    Acepta también fracciones de segundo, offset o espacio en lugar de 'T'.
    Lanza ValueError si no es una fecha.
    """
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("fecha vacía o no es texto")
    s = value.strip().replace("Z", "+00:00").replace("z", "+00:00")
    return datetime.fromisoformat(s).replace(tzinfo=None)


def to_utc_and_local(wall, src_tz, local_tz):
    """Marca de reloj (naive) en src_tz -> (UTC con zona, hora local naive)."""
    utc = wall.replace(tzinfo=src_tz).astimezone(UTC)
    return utc, utc.astimezone(local_tz).replace(tzinfo=None)


def as_utc(value):
    """datetime (con o sin zona) -> datetime UTC con zona."""
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
