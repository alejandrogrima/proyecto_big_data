"""Bloque de extracción (Tarea 2 · Persona A).

API Aruba -> raw.api_responses (JSONB) con watermark en meta.watermarks
y log de cada ejecución en meta.pipeline_runs / meta.run_endpoints.

Punto de entrada para el orquestador:
    from src.extract import run_extract
    summary = run_extract(conn, mode="incremental")
"""
__version__ = "2.0.0"

from .extractor import run_extract  # noqa: E402,F401
