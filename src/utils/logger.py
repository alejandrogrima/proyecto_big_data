"""Logger común: todos los módulos escriben los mensajes con el mismo formato."""
import logging

from src.utils.config import settings

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
logging.basicConfig(level=settings.log_level, format=_FORMAT)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
