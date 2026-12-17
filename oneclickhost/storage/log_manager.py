"""Bounded in-memory and rotating file logging."""
import logging
import re
import threading
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from oneclickhost.paths import LOG_DIR
from oneclickhost.storage.settings import SettingsManager
from oneclickhost.version import APP_NAME

class LogManager:
    MAX_MEMORY_RECORDS = 3000

    def __init__(self, settings: SettingsManager) -> None:
        self.settings = settings
        self.records: deque[dict[str, str]] = deque(maxlen=self.MAX_MEMORY_RECORDS)
        self._lock = threading.RLock()
        self._logger = logging.getLogger(f"{APP_NAME}.runtime")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False
        self._logger.handlers.clear()
        self._file_handler: RotatingFileHandler | None = None
        self.configure()
        logging.getLogger("waitress").setLevel(logging.ERROR)

    def configure(self) -> None:
        with self._lock:
            if self._file_handler:
                self._logger.removeHandler(self._file_handler)
                self._file_handler.close()
                self._file_handler = None
            if self.settings.get("write_logs_file", True):
                try:
                    handler = RotatingFileHandler(
                        LOG_DIR / "1clickhost.log",
                        maxBytes=int(self.settings.get("log_max_mb", 5)) * 1024 * 1024,
                        backupCount=3,
                        encoding="utf-8",
                    )
                    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s"))
                    minimum = {
                        "INFO": logging.INFO,
                        "WARNING": logging.WARNING,
                        "ERROR": logging.ERROR,
                    }.get(str(self.settings.get("log_level", "INFO")), logging.INFO)
                    handler.setLevel(minimum)
                    self._logger.addHandler(handler)
                    self._file_handler = handler
                except OSError:
                    self._file_handler = None

    def add(self, level: str, site: str, source: str, message: str) -> dict[str, str]:
        level = level.upper() if level.upper() in ("INFO", "OK", "WARNING", "ERROR") else "INFO"
        clean_message = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(message)).strip()[:1000]
        record = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "level": level,
            "site": str(site or "App")[:100],
            "provider": "",
            "source": str(source or "App")[:80],
            "message": clean_message,
        }
        with self._lock:
            self.records.append(record)
            logging_level = {"INFO": logging.INFO, "OK": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}[level]
            self._logger.log(logging_level, "[%s] %s", record["source"], f"[{record['site']}] {clean_message}")
        return record

    def snapshot(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self.records)

    def close(self) -> None:
        """Flush and release the owned rotating file handler; safe to repeat."""
        with self._lock:
            handler = self._file_handler
            if handler is None:
                return
            self._logger.removeHandler(handler)
            try:
                handler.flush()
            except OSError:
                pass
            try:
                handler.close()
            finally:
                self._file_handler = None
