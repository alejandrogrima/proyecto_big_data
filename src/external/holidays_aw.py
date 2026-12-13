"""Festivos oficiales de Aruba (python-holidays, 'AW') y días de Carnaval."""
from datetime import date, timedelta

import holidays
from dateutil.easter import easter


def carnival_days(year: int) -> list:
    """Domingo, lunes y martes anteriores al Miércoles de Ceniza (Pascua − 49, − 48, − 47)."""
    return [easter(year) - timedelta(days=d) for d in (49, 48, 47)]


def build_calendar(cfg: dict, today: date) -> list:
    """Una fila por fecha especial (festivo y/o Carnaval) entre first_year y hoy + years_ahead."""
    cal = cfg["calendar"]
    years = range(cal["first_year"], today.year + cal["years_ahead"] + 1)
    official = holidays.country_holidays(cal["country"], years=years)
    carnival = {d for y in years for d in carnival_days(y)}
    return [{"date": d.isoformat(), "name": official.get(d) or "Carnaval",
             "is_holiday": d in official, "is_carnival": d in carnival}
            for d in sorted(set(official) | carnival)]
