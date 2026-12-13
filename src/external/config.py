"""Configuración de las fuentes externas (config/external.json) y caja de la isla."""
import json

from src.utils.config import ROOT


def load_config() -> dict:
    cfg = json.loads((ROOT / "config" / "external.json").read_text(encoding="utf-8"))
    # La caja de la isla es la misma que usa la transformación: una sola definición.
    transform = json.loads((ROOT / "config" / "transform.json").read_text(encoding="utf-8"))
    cfg["bbox"] = transform["bbox"]
    return cfg
