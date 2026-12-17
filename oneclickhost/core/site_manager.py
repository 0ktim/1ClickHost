"""Thread-safe site registry, multi-site coordination, and shutdown."""
import threading
import time
from pathlib import Path
from typing import Any, Callable
from oneclickhost.constants import DEFAULT_PROVIDER_ID, LIVE_VERIFIED_PROVIDER_IDS, PROVIDER_IDS, PROVIDER_LABELS, PROVIDER_METADATA
from oneclickhost.core.site_session import SiteSession
from oneclickhost.core.state_machine import ACTIVE_STATUSES
from oneclickhost.core.utils import format_retry_duration
from oneclickhost.storage.log_manager import LogManager
from oneclickhost.storage.settings import SettingsManager
from oneclickhost.storage.site_store import SiteStore

class SiteManager:
    ACTIVE_STATUSES = set(ACTIVE_STATUSES)

    def __init__(
        self,
        store: SiteStore,
        settings: SettingsManager,
        logs: LogManager,
        ui_event: Callable[[dict[str, Any]], None],
    ) -> None:
        self.store = store
        self.settings = settings
        self.logs = logs
        self.ui_event = ui_event
        self.sessions: dict[str, SiteSession] = {}
        self._lock = threading.RLock()
        self._threads: dict[str, threading.Thread] = {}
        self._generations: dict[str, int] = {}
        self._shutting_down = False
        self._shutdown_worker_active = False
        self._shutdown_complete = threading.Event()
        self._restart_events: set[threading.Event] = set()

    def _log(self, provider_id: str, level: str, site_name: str, source: str, message: str) -> dict[str, str] | None:
        record = self.logs.add(level, site_name, source, message)
        if isinstance(record, dict):
            record["provider"] = provider_id
        return record

    def add_site(
        self, folder: Path, name: str | None = None, provider_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        site, added = self.store.add(folder, name, provider_id)
        if site is None:
            raise RuntimeError("Could not add website.")
        return site, added

    def start_site(self, site_id: str) -> bool:
        with self._lock:
            if self._shutting_down:
                return False
            site = self.store.get(site_id)
            if not site:
                return False
            provider_id = str(site.get("provider") or DEFAULT_PROVIDER_ID)
            if provider_id not in PROVIDER_IDS:
                message = f"Unknown tunnel provider identifier {provider_id!r}; choose a supported provider explicitly."
                self._log(provider_id, "ERROR", site["name"], "Provider", message)
                self.ui_event({"kind": "notification", "message": message})
                return False
            if provider_id not in LIVE_VERIFIED_PROVIDER_IDS:
                message = f"{PROVIDER_LABELS.get(provider_id, provider_id)} is not enabled because its anonymous live mode has not passed the required public test."
                self._log(provider_id, "WARNING", site["name"], "Provider", message)
                self.ui_event({"kind": "notification", "message": message})
                return False
            if site.get("status") in self.ACTIVE_STATUSES:
                return False
            limit = int(PROVIDER_METADATA.get(provider_id, {}).get("limits", {}).get("max_concurrent_tunnels", 0) or 0)
            if limit:
                active_same_provider = sum(
                    1 for current in self.store.snapshot()
                    if current.get("provider") == provider_id
                    and current.get("status") in self.ACTIVE_STATUSES
                )
                if active_same_provider >= limit:
                    message = f"{PROVIDER_LABELS[provider_id]} documents at most {limit} concurrent tunnels; stop one before starting another."
                    self._log(provider_id, "WARNING", site["name"], "Provider", message)
                    self.ui_event({"kind": "notification", "message": message})
                    return False
            previous = self.sessions.get(site_id)
            if previous and (
                not previous.finished_event.is_set() or not previous.resources_released
            ):
                message = "The previous publishing session has not released all resources yet."
                self._log(provider_id, "WARNING", site["name"], "Site", message)
                self.ui_event({"kind": "notification", "message": message})
                return False
            cooldown_raw = str(site.get("retry_after_until") or "")
            if cooldown_raw:
                try:
                    cooldown_until = datetime.fromisoformat(cooldown_raw)
                    if cooldown_until.tzinfo is None:
                        cooldown_until = cooldown_until.replace(tzinfo=timezone.utc)
                    remaining = (cooldown_until - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    remaining = 0.0
                if remaining > 0:
                    language = str(self.settings.get("language", "bg"))
                    translations = EN if language == "en" else BG
                    message = translations["retry_cooldown"].format(time=format_retry_duration(remaining))
                    self._log(provider_id, "WARNING", site["name"], "Health Check", message)
                    self.ui_event({"kind": "notification", "message": message})
                    return False
                self.store.update(site_id, retry_after_until="")
            generation = self._generations.get(site_id, 0) + 1
            self._generations[site_id] = generation
            self.store.update(site_id, _generation=generation)
            session = SiteSession(
                site_id, self.store, self.settings, self.logs, self.ui_event,
                generation=generation,
                is_current=lambda sid=site_id, gen=generation: bool(
                    (current := self.store.get(sid)) and current.get("_generation") == gen
                ),
            )
            self.sessions[site_id] = session
            self.store.update(
                site_id, status="STARTING", error="", public_url="", local_url="",
                port=0, started_at="", requests=0,
            )
            record = self._log(provider_id, "INFO", site["name"], "Site", "Publishing started.")
            self.ui_event({
                "kind": "site", "site_id": site_id,
                "site": self.store.get(site_id), "log": record,
            })
            worker = threading.Thread(target=session.run, name=f"start-{site_id[:8]}", daemon=True)
            self._threads[site_id] = worker
            worker.start()
            return True

    def stop_site(self, site_id: str) -> bool:
        with self._lock:
            session = self.sessions.get(site_id)
            site = self.store.get(site_id)
            if not site:
                return False
            if site.get("status") == "STOPPING":
                return False
            if not session:
                return False
            if site.get("status") not in self.ACTIVE_STATUSES:
                return False
            with session._state_lock:
                session.request_stop()
                self.store.update(site_id, status="STOPPING")
            return True

    def restart_site(self, site_id: str) -> bool:
        with self._lock:
            site = self.store.get(site_id)
            if self._shutting_down or not site:
                return False
            cancel_event = threading.Event()
            self._restart_events.add(cancel_event)
            self.stop_site(site_id)

        def restart_when_stopped() -> None:
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and not cancel_event.wait(0.1):
                    with self._lock:
                        if self._shutting_down:
                            return
                        current = self.store.get(site_id)
                        previous = self.sessions.get(site_id)
                        if not current:
                            return
                        ready = current.get("status") in {"OFFLINE", "ERROR"} and (
                            previous is None
                            or (previous.finished_event.is_set() and previous.resources_released)
                        )
                    if ready and self.start_site(site_id):
                        return
                if not self._shutting_down and not cancel_event.is_set():
                    self._log(
                        str(site.get("provider") or DEFAULT_PROVIDER_ID), "ERROR", site["name"],
                        "Site", "Website could not be restarted in time.",
                    )
            finally:
                with self._lock:
                    self._restart_events.discard(cancel_event)

        threading.Thread(target=restart_when_stopped, name=f"restart-{site_id[:8]}", daemon=True).start()
        return True

    def remove_site(self, site_id: str) -> bool:
        site = self.store.get(site_id)
        if not site or site.get("status") in self.ACTIVE_STATUSES:
            return False
        session = self.sessions.get(site_id)
        if session and (not session.finished_event.is_set() or not session.resources_released):
            return False
        self.sessions.pop(site_id, None)
        self._threads.pop(site_id, None)
        removed = self.store.remove(site_id)
        if removed:
            self.logs.add("INFO", removed["name"], "Sites", "Website removed from the saved list.")
        return bool(removed)

    def rename_site(self, site_id: str, name: str) -> bool:
        result = self.store.rename(site_id, name)
        if result:
            site = self.store.get(site_id)
            self.logs.add("INFO", site["name"] if site else name, "Sites", "Website renamed.")
        return result

    def snapshot(self) -> list[dict[str, Any]]:
        sites = self.store.snapshot()
        with self._lock:
            for site in sites:
                session = self.sessions.get(site["id"])
                if session:
                    site["requests"] = session.request_count()
                    site["uptime_seconds"] = session.uptime_seconds()
                    if session.port:
                        site["port"] = session.port
        return sites

    def is_active(self, site_id: str) -> bool:
        site = self.store.get(site_id)
        return bool(site and site.get("status") in self.ACTIVE_STATUSES)

    def active_count(self) -> int:
        return sum(1 for site in self.store.snapshot() if site.get("status") in self.ACTIVE_STATUSES)

    def start_all(self, site_ids: list[str]) -> None:
        for site_id in site_ids:
            self.start_site(site_id)

    def stop_all(self) -> None:
        if self._shutting_down:
            return
        for site in self.store.snapshot():
            if site.get("status") in self.ACTIVE_STATUSES:
                self.stop_site(site["id"])

    def begin_shutdown(self) -> None:
        """Close the start/restart gate before the asynchronous cleanup begins."""
        with self._lock:
            if self._shutting_down:
                return
            self._shutting_down = True
            for pending in tuple(self._restart_events):
                pending.set()

    def shutdown(self, timeout: float = 12.0) -> None:
        sessions: list[SiteSession] = []
        with self._lock:
            if self._shutdown_complete.is_set() or self._shutdown_worker_active:
                return
            self._shutdown_worker_active = True
            self._shutting_down = True
            for pending in tuple(self._restart_events):
                pending.set()
            for site_id, session in self.sessions.items():
                site = self.store.get(site_id)
                if site and site.get("status") in self.ACTIVE_STATUSES:
                    self.store.update(site_id, status="STOPPING")
                session.request_stop()
                sessions.append(session)
        deadline = time.monotonic() + timeout
        for session in sessions:
            thread = self._threads.get(session.site_id)
            if thread and thread is not threading.current_thread():
                thread.join(max(0, deadline - time.monotonic()))
        try:
            for session in sessions:
                thread = self._threads.get(session.site_id)
                if thread and thread.is_alive():
                    message = f"Cleanup did not finish within {timeout:.0f} seconds; resources may still be active."
                    site = self.store.get(session.site_id)
                    if site and session.is_current():
                        updated = self.store.update(
                            session.site_id, status="ERROR", error=message,
                            public_url="", local_url="",
                        )
                        record = self.logs.add("ERROR", site["name"], "Shutdown", message)
                        self.ui_event({"kind": "site", "site_id": session.site_id, "site": updated, "log": record})
                elif not session.resources_released:
                    session._cleanup(
                        "ERROR", "Shutdown is retrying cleanup of unreleased session resources.",
                        preserve_error=True,
                    )
        finally:
            with self._lock:
                self._shutdown_complete.set()
