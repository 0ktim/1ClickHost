"""Version-compatible settings storage and validation."""
import copy
import threading
from typing import Any
from oneclickhost.constants import DEFAULT_PROVIDER_ID, PROVIDER_IDS
from oneclickhost.paths import ASSETS_DIR, BIN_DIR, DATA_DIR, EXAMPLE_DIR, LICENSES_DIR, LOG_DIR, SETTINGS_PATH
from oneclickhost.storage.json_io import atomic_json_write, safe_json_read

DEFAULT_SETTINGS: dict[str, Any] = {
    "language": "bg",
    "theme": "dark",
    "remember_sites": True,
    "restore_last_site": True,
    "last_site_id": "",
    "auto_port": True,
    "preferred_port": 8080,
    "stop_all_on_exit": True,
    "auto_reconnect": True,
    "reconnect_attempts": 3,
    "connect_timeout": 90,
    "public_check_timeout": 120,
    "public_health_interval": 60,
    "cloudflare_protocol": "auto",
    "default_provider": DEFAULT_PROVIDER_ID,
    "auto_copy_url": False,
    "cloudflared_version": "",
    "write_logs_file": True,
    "log_level": "INFO",
    "logging_mode": "normal",
    "log_max_mb": 5,
    "auto_start_windows": False,
    "minimize_to_tray": False,
    "notify_success": True,
    "confirm_on_exit": True,
}

class SettingsManager:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        LICENSES_DIR.mkdir(parents=True, exist_ok=True)
        EXAMPLE_DIR.mkdir(parents=True, exist_ok=True)
        loaded = safe_json_read(SETTINGS_PATH, DEFAULT_SETTINGS.copy())
        self._lock = threading.RLock()
        self.values = DEFAULT_SETTINGS.copy()
        if isinstance(loaded, dict):
            self.values.update(loaded)
        self.values["stop_all_on_exit"] = True
        self._validate()
        self.save()

    def _validate(self) -> None:
        if self.values.get("language") not in ("bg", "en"):
            self.values["language"] = "bg"
        if self.values.get("theme") not in ("dark", "light", "system"):
            self.values["theme"] = "dark"
        for key in (
            "remember_sites", "restore_last_site", "auto_port", "stop_all_on_exit",
            "auto_reconnect", "auto_copy_url", "write_logs_file",
            "auto_start_windows", "minimize_to_tray", "notify_success", "confirm_on_exit",
        ):
            if not isinstance(self.values.get(key), bool):
                self.values[key] = bool(DEFAULT_SETTINGS.get(key, False))
        bounds = {
            "preferred_port": (8080, 1024, 65535),
            "reconnect_attempts": (3, 0, 8),
            "connect_timeout": (90, 15, 120),
            "public_check_timeout": (120, 30, 300),
            "log_max_mb": (5, 1, 25),
        }
        for key, (default, minimum, maximum) in bounds.items():
            try:
                parsed = int(self.values.get(key, default))
            except (TypeError, ValueError):
                parsed = default
            self.values[key] = min(maximum, max(minimum, parsed))
        try:
            interval = int(self.values.get("public_health_interval", 60))
        except (TypeError, ValueError):
            interval = 60
        self.values["public_health_interval"] = interval if interval in (30, 60, 120, 300) else 60
        if self.values.get("cloudflare_protocol") not in ("auto", "quic", "http2"):
            self.values["cloudflare_protocol"] = "auto"
        if self.values.get("default_provider") not in PROVIDER_IDS:
            self.values["default_provider"] = DEFAULT_PROVIDER_ID
        if self.values.get("log_level") not in ("INFO", "WARNING", "ERROR"):
            self.values["log_level"] = "INFO"
        if self.values.get("logging_mode") not in ("normal", "diagnostic"):
            self.values["logging_mode"] = "normal"

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.values.get(key, default)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self.values.copy()

    def update(self, values: dict[str, Any]) -> None:
        with self._lock:
            self.values.update(values)
            self.values["stop_all_on_exit"] = True
            self._validate()
            atomic_json_write(SETTINGS_PATH, self.values)

    def save(self) -> None:
        with self._lock:
            atomic_json_write(SETTINGS_PATH, self.values)
