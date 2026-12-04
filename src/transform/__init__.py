"""Transformación raw -> staging (Fase 2, Tarea 3).

    from src.transform import run_transform
    summary = run_transform(conn, run_id=run_id, mode="incremental")

Ver docs/transformacion.md y docs/trazabilidad.md.
"""
from .runner import run_transform

__all__ = ["run_transform"]
