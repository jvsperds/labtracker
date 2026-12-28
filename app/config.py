import os
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


DATA_DIR = Path(os.getenv("DATA_DIR", "./data")).resolve()
DB_PATH = DATA_DIR / "labtracker.db"
UPLOADS_DIR = DATA_DIR / "uploads"

APP_SECRET_KEY = os.getenv("APP_SECRET_KEY", "dev-insecure-secret-change-me")
SESSION_COOKIE_NAME = "labtracker_session"
SESSION_TTL_DAYS = int(os.getenv("SESSION_TTL_DAYS", "14"))
COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)
ALLOW_REGISTRATION = _env_bool("ALLOW_REGISTRATION", False)
SEED_DEMO_DATA = _env_bool("SEED_DEMO_DATA", True)

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin").strip().lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "changeme123")
ADMIN_DISPLAY_NAME = os.getenv("ADMIN_DISPLAY_NAME", "Admin").strip() or "Admin"

MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "25")) * 1024 * 1024
