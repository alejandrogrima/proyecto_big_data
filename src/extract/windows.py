"""Ventanas semiabiertas [inicio, fin): contiguas, sin huecos ni solapes.

La API trata `from` y `to` como INCLUSIVOS (un día devuelve 289 lecturas), así
que al pedir una ventana se envía `to = fin - 1 s`. Así un registro con
timestamp == fin pertenece solo a la ventana siguiente.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from .timeutils import iso


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime  # exclusivo

    @property
    def duration(self):
        return self.end - self.start

    @property
    def request_end(self):
        """Valor de `to` que se envía a la API (inclusivo)."""
        return self.end - timedelta(seconds=1)

    def split(self):
        """Dos mitades contiguas, cortadas al segundo."""
        mid = self.start + timedelta(seconds=int(self.duration.total_seconds() // 2))
        return Window(self.start, mid), Window(mid, self.end)

    def contains(self, ts):
        return self.start <= ts < self.end

    def __str__(self):
        return f"[{iso(self.start)}, {iso(self.end)})"


def build_windows(start, end, size):
    """Ventanas consecutivas de tamaño `size` que cubren [start, end) exactamente."""
    if size.total_seconds() <= 0:
        raise ValueError("El tamaño de ventana debe ser positivo")
    out, cur = [], start
    while cur < end:
        nxt = min(cur + size, end)
        out.append(Window(cur, nxt))
        cur = nxt
    return out


def find_gaps_and_overlaps(windows, expected_start=None, expected_end=None):
    """(huecos, solapes) de una lista de ventanas."""
    gaps, overlaps = [], []
    ordered = sorted(windows, key=lambda w: (w.start, w.end))
    if not ordered:
        if expected_start and expected_end and expected_start < expected_end:
            gaps.append(Window(expected_start, expected_end))
        return gaps, overlaps
    if expected_start and ordered[0].start > expected_start:
        gaps.append(Window(expected_start, ordered[0].start))
    covered = ordered[0].end
    for w in ordered[1:]:
        if w.start > covered:
            gaps.append(Window(covered, w.start))
        elif w.start < covered:
            overlaps.append(Window(w.start, min(w.end, covered)))
        covered = max(covered, w.end)
    if expected_end and covered < expected_end:
        gaps.append(Window(covered, expected_end))
    return gaps, overlaps
