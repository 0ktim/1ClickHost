"""Per-site configuration persistence and compatibility migration."""
import os
import threading
import uuid
from pathlib import Path
from typing import Any
from oneclickhost.constants import DEFAULT_PROVIDER_ID, PROVIDER_IDS
from oneclickhost.core.state_machine import ACTIVE_STATUSES
from oneclickhost.core.utils import utc_now
from oneclickhost.paths import SITES_PATH
from oneclickhost.storage.json_io import atomic_json_write, safe_json_read
from oneclickhost.storage.log_manager import LogManager
from oneclickhost.storage.settings import SettingsManager

class SiteStore:
    def __init__(self, settings: SettingsManager, logs: LogManager) -> None:
        self.settings = settings
        self.logs = logs
        self._lock = threading.RLock()
        loaded = safe_json_read(SITES_PATH, [])
        self.sites: list[dict[str, Any]] = []
        if isinstance(loaded, list):
            for item in loaded:
                if not isinstance(item, dict) or not item.get("path"):
                    continue
                site = {
                    "id": str(item.get("id") or uuid.uuid4()),
                    "name": str(item.get("name") or Path(str(item["path"])).name or "Website"),
                    "path": str(item.get("path")),
                    # Files created before multi-tunnel support always keep
                    # their historical Cloudflare behavior. Preserve unknown
                    # identifiers so the UI can require an explicit choice.
                    "provider": str(item.get("provider") or DEFAULT_PROVIDER_ID)[:80],
                    "created_at": str(item.get("created_at") or utc_now()),
                    "public_consent": bool(item.get("public_consent", False)),
                    "serveo_privacy_acknowledged": bool(item.get("serveo_privacy_acknowledged", False)),
                    "status": "OFFLINE",
                    "port": 0,
                    "public_url": "",
                    "local_url": "",
                    "started_at": "",
                    "requests": 0,
                    "error": "",
                    "retry_after_until": str(item.get("retry_after_until") or ""),
                }
                self.sites.append(site)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [site.copy() for site in self.sites]

    def get(self, site_id: str) -> dict[str, Any] | None:
        with self._lock:
            for site in self.sites:
                if site["id"] == site_id:
                    return site.copy()
        return None

    def _persist(self) -> None:
        if self.settings.get("remember_sites", True):
            serializable = []
            for site in self.sites:
                serializable.append({
                    "id": site["id"], "name": site["name"], "path": site["path"],
                    "created_at": site["created_at"], "public_consent": site["public_consent"],
                    "provider": site.get("provider", DEFAULT_PROVIDER_ID),
                    "serveo_privacy_acknowledged": bool(site.get("serveo_privacy_acknowledged", False)),
                    "retry_after_until": site.get("retry_after_until", ""),
                })
            atomic_json_write(SITES_PATH, serializable)
        else:
            atomic_json_write(SITES_PATH, [])

    def add(
        self, folder: Path, name: str | None = None, provider_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        resolved = folder.resolve(strict=True)
        key = os.path.normcase(str(resolved))
        selected_provider = provider_id or str(self.settings.get("default_provider", DEFAULT_PROVIDER_ID))
        if selected_provider not in PROVIDER_IDS:
            raise ValueError(f"Unsupported tunnel provider identifier: {selected_provider!r}.")
        with self._lock:
            for site in self.sites:
                try:
                    if os.path.normcase(str(Path(site["path"]).resolve(strict=True))) == key:
                        return site.copy(), False
                except OSError:
                    if os.path.normcase(os.path.abspath(site["path"])) == key:
                        return site.copy(), False
            site = {
                "id": uuid.uuid4().hex,
                "name": (name or resolved.name or "Website").strip()[:100],
                "path": str(resolved),
                "provider": selected_provider,
                "created_at": utc_now(),
                "public_consent": False,
                "serveo_privacy_acknowledged": False,
                "status": "OFFLINE",
                "port": 0,
                "public_url": "",
                "local_url": "",
                "started_at": "",
                "requests": 0,
                "error": "",
                "retry_after_until": "",
            }
            self.sites.append(site)
            self._persist()
            self.logs.add("OK", site["name"], "Sites", "Website folder added.")
            return site.copy(), True

    def update(self, site_id: str, **values: Any) -> dict[str, Any] | None:
        with self._lock:
            for site in self.sites:
                if site["id"] == site_id:
                    site.update(values)
                    self._persist()
                    return site.copy()
        return None

    def rename(self, site_id: str, name: str) -> bool:
        name = name.strip()[:100]
        if not name:
            return False
        with self._lock:
            for site in self.sites:
                if site["id"] == site_id:
                    site["name"] = name
                    self._persist()
                    return True
        return False

    def remove(self, site_id: str) -> dict[str, Any] | None:
        with self._lock:
            for index, site in enumerate(self.sites):
                if site["id"] == site_id:
                    removed = self.sites.pop(index)
                    self._persist()
                    return removed.copy()
        return None

    def set_consent(self, site_id: str) -> None:
        self.update(site_id, public_consent=True)

    def set_provider(self, site_id: str, provider_id: str) -> bool:
        if provider_id not in PROVIDER_IDS:
            return False
        site = self.get(site_id)
        if not site or site.get("status") in ACTIVE_STATUSES:
            return False
        self.update(site_id, provider=provider_id)
        return True

    def acknowledge_serveo_privacy(self, site_id: str) -> None:
        self.update(site_id, serveo_privacy_acknowledged=True)
