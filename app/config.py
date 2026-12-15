"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(env_path: Path) -> None:
    """Minimal .env loader without requiring external packages."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


BASE_DIR = Path(__file__).resolve().parent.parent
_load_dotenv(BASE_DIR / ".env")


@dataclass
class Settings:
    app_host: str = os.getenv("APP_HOST", "127.0.0.1")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    data_dir: Path = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).resolve()

    # DJI Air 3S / RC 2
    dji_api_key: str = os.getenv("DJI_API_KEY", "")
    rc2_flight_record_path: str = os.getenv("RC2_FLIGHT_RECORD_PATH", "")
    air3s_dcim_path: str = os.getenv("AIR3S_DCIM_PATH", "")

    # Notifications
    webhook_url: str = os.getenv("WEBHOOK_URL", "")
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "")

    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "")
    smtp_to: str = os.getenv("SMTP_TO", "")
    smtp_use_tls: bool = os.getenv("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes")

    # Auto-alert thresholds
    alert_min_battery_end: int = int(os.getenv("ALERT_MIN_BATTERY_END", "20"))
    alert_min_satellites: int = int(os.getenv("ALERT_MIN_SATELLITES", "10"))
    alert_max_kp_index: float = float(os.getenv("ALERT_MAX_KP_INDEX", "5.0"))
    alert_max_altitude_m: float = float(os.getenv("ALERT_MAX_ALTITUDE_M", "120.0"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "flights.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def keychains_dir(self) -> Path:
        return self.data_dir / "keychains"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.logs_dir,
            self.media_dir,
            self.reports_dir,
            self.keychains_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_dirs()
