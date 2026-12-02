"""Lee la configuración del fichero .env (nunca escribir credenciales en el código)."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]   # carpeta raíz del repo
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    db_user: str = os.getenv("POSTGRES_USER", "aruba")
    db_password: str = os.getenv("POSTGRES_PASSWORD", "")
    db_name: str = os.getenv("POSTGRES_DB", "aruba")
    db_host: str = os.getenv("POSTGRES_HOST", "localhost")
    db_port: int = int(os.getenv("POSTGRES_PORT", "5432"))
    api_base_url: str = os.getenv("ARUBA_API_URL", "")
    seed_dir: Path = ROOT / os.getenv("SEED_DIR", "data/fase1")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


settings = Settings()
