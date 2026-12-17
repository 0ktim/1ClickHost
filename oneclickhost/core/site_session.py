"""Independent per-site server, provider, health, and lifecycle session."""
import email.utils
import hashlib
import json
import math
import os
import queue
import random
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable
from oneclickhost.constants import (
    DEFAULT_PROVIDER_ID,
    MAX_AUTOMATIC_RETRY_AFTER_SECONDS,
    MAX_PUBLIC_HEALTH_BODY,
    PROBE_HEADER,
    PROVIDER_LABELS,
)
from oneclickhost.core.health_check import (HealthRequestError, bounded_https_get, _health_error_category,
    is_cloudflare_rate_limit_signal, is_http_status, is_transient_public_route_failure, urllib_proxy_summary)
from oneclickhost.core.utils import format_retry_duration, parse_retry_after, retry_cooldown_timestamp, utc_now
from oneclickhost.paths import BIN_DIR
from oneclickhost.providers.base import TunnelProvider
from oneclickhost.providers.registry import SSH_PROVIDER_CLASSES, create_tunnel_provider
from oneclickhost.providers.ssh_base import SSHTunnelProvider
from oneclickhost.security.redaction import redact_diagnostic_text
from oneclickhost.security.url_validation import validate_provider_public_url
from oneclickhost.server.file_security import SecurityManager
from oneclickhost.server.static_server import StaticWebServer
from oneclickhost.storage.log_manager import LogManager
from oneclickhost.storage.site_store import SiteStore
from oneclickhost.storage.settings import SettingsManager
from oneclickhost.system.cloudflared_installer import CloudflaredInstaller
from oneclickhost.system.openssh import OpenSSHClientManager
from oneclickhost.localization.translator import BG, EN
from oneclickhost.version import HTTP_USER_AGENT

class SiteSession:
    def __init__(
        self,
        site_id: str,
        store: SiteStore,
        settings: SettingsManager,
        logs: LogManager,
        ui_event: Callable[[dict[str, Any]], None],
        generation: int = 0,
        is_current: Callable[[], bool] | None = None,
    ) -> None:
        self.site_id = site_id
        self.store = store
        self.settings = settings
        self.logs = logs
        self.ui_event = ui_event
        self.generation = generation
        self.is_current = is_current or (lambda: True)
        self.stop_event = threading.Event()
        self._monitor_wakeup = threading.Event()
        self.provider_id = str((self.store.get(site_id) or {}).get("provider") or DEFAULT_PROVIDER_ID)
        self.server: StaticWebServer | None = None
        self.provider: TunnelProvider | None = None
        self.provider_exit_event = threading.Event()
        self.local_url = ""
        self.public_url = ""
        self.started_monotonic = 0.0
        self._cleanup_lock = threading.RLock()
        self._resource_lock = threading.Lock()
        self._closing = False
        self._cleaned = False
        self.resources_released = False
        self.finished_event = threading.Event()
        self._last_progress = 0.0
        self._state_lock = threading.RLock()
        self._consecutive_health_failures = 0
        self._last_successful_health_check = ""
        self._retry_after = 0.0
        self._retry_deadline = 0.0
        self._provider_rate_limited = False
        self._provider_output_rate_limited = False

    def _site_name(self) -> str:
        site = self.store.get(self.site_id)
        return str(site.get("name", self.site_id)) if site else self.site_id

    def emit(
        self,
        level: str,
        source: str,
        message: str,
        status: str | None = None,
        **updates: Any,
    ) -> None:
        with self._state_lock:
            site = self.store.get(self.site_id)
            if not site or not self.is_current():
                return
            if self.stop_event.is_set() and status not in (None, "OFFLINE", "ERROR"):
                return
            if status:
                current_status = str(site.get("status", "OFFLINE"))
                allowed = {
                    "OFFLINE": {"STARTING"},
                    "STARTING": {"CONNECTING", "STOPPING", "ERROR", "OFFLINE"},
                    "CONNECTING": {"VERIFYING", "STOPPING", "ERROR", "RECONNECTING", "OFFLINE"},
                    "VERIFYING": {"ONLINE", "RECONNECTING", "STOPPING", "ERROR", "OFFLINE"},
                    "ONLINE": {"VERIFYING", "RECONNECTING", "STOPPING", "ERROR", "OFFLINE"},
                    "RECONNECTING": {"VERIFYING", "CONNECTING", "STOPPING", "ERROR", "OFFLINE"},
                    "STOPPING": {"OFFLINE", "ERROR"},
                    "ERROR": {"STARTING", "OFFLINE"},
                }
                if status == current_status or status in allowed.get(current_status, set()):
                    updates["status"] = status
                else:
                    return
            updated = self.store.update(self.site_id, **updates) if updates else site
            updated = updated or site
        record = self._log(level, source, message)
        self.ui_event({"kind": "site", "site_id": self.site_id, "site": updated, "log": record})

    def _log(self, level: str, source: str, message: str) -> dict[str, str] | None:
        record = self.logs.add(level, self._site_name(), source, message)
        if isinstance(record, dict):
            record["provider"] = self.provider_id
        return record

    def _register_resource(self, attribute: str, resource: Any) -> bool:
        """Atomically attach a newly created resource to this uncancelled generation."""
        with self._resource_lock:
            if self._closing or self.stop_event.is_set() or not self.is_current():
                return False
            setattr(self, attribute, resource)
            return True

    def request_stop(self) -> None:
        """Signal cancellation and block new local requests without doing cleanup here."""
        with self._resource_lock:
            self._closing = True
            self.stop_event.set()
            self._monitor_wakeup.set()
            server = self.server
            if server:
                server.block_requests()

    def progress(self, percent: int, message: str) -> None:
        now = time.monotonic()
        if percent not in (0, 100) and now - self._last_progress < 0.4:
            return
        self._last_progress = now
        self.ui_event({
            "kind": "progress", "site_id": self.site_id,
            "percent": percent, "message": message,
        })

    @staticmethod
    def _probe(
        url: str,
        token: str,
        timeout: float = 4.0,
        expected_body: bytes | None = None,
        probe_token: str = "",
    ) -> bool:
        try:
            health_url = (
                url.rstrip("/") + "/.1clickhost-health/"
                + urllib.parse.quote(token, safe="") + f"?probe={secrets.token_urlsafe(8)}"
            )
            headers = {"Cache-Control": "no-store", "Accept-Encoding": "identity"}
            if probe_token:
                headers[PROBE_HEADER] = probe_token
            request_obj = urllib.request.Request(
                health_url, headers=headers,
                method="GET",
            )
            with urllib.request.urlopen(request_obj, timeout=timeout) as response:
                body = response.read(MAX_PUBLIC_HEALTH_BODY + 1)
                return response.status == 200 and body == expected_body
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False

    def _remember_retry_after(self, delay: float) -> float:
        if delay <= 0:
            return max(0.0, self._retry_deadline - time.monotonic())
        now = time.monotonic()
        new_deadline = now + delay
        old_deadline = self._retry_deadline
        self._retry_deadline = max(old_deadline, new_deadline)
        self._retry_after = max(0.0, self._retry_deadline - now)
        self._provider_rate_limited = True
        self.store.update(
            self.site_id,
            retry_after_until=retry_cooldown_timestamp(self._retry_after),
        )
        if self._retry_deadline > old_deadline:
            language = str(self.settings.get("language", "bg")) if self.settings else "bg"
            translations = EN if language == "en" else BG
            if self._retry_after > MAX_AUTOMATIC_RETRY_AFTER_SECONDS:
                message = translations["retry_stopped"]
            else:
                message = (
                    translations["retry_limited"] + " "
                    + translations["retry_after"].format(time=format_retry_duration(self._retry_after))
                )
            self._log("WARNING", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), message)
            self.ui_event({"kind": "notification", "message": message})
        return self._retry_after

    def _clear_retry_after(self) -> None:
        self._retry_after = 0.0
        self._retry_deadline = 0.0
        self._provider_rate_limited = False
        self._provider_output_rate_limited = False
        site = self.store.get(self.site_id)
        if site and site.get("retry_after_until"):
            self.store.update(self.site_id, retry_after_until="")

    def _wait_for_retry(self, backoff: float = 0.0) -> str:
        if self.stop_event.is_set():
            return "cancelled"
        delay = max(float(backoff), self._retry_deadline - time.monotonic())
        if delay > MAX_AUTOMATIC_RETRY_AFTER_SECONDS:
            return "policy"
        if delay <= 0:
            return "elapsed"
        return "cancelled" if self.stop_event.wait(delay) else "elapsed"

    def _retry_stopped_message(self) -> str:
        language = str(self.settings.get("language", "bg")) if self.settings else "bg"
        return (EN if language == "en" else BG)["retry_stopped"]

    def _rate_limit_message(self) -> str:
        language = str(self.settings.get("language", "bg")) if self.settings else "bg"
        return (EN if language == "en" else BG)["retry_rate_limit"]

    @staticmethod
    def _public_health_check(
        base_url: str,
        session_id: str,
        expected_body: bytes,
        expected_index_sha256: str,
        timeout: float = 5.0,
        verify_index: bool = True,
        probe_token: str = "",
        provider_id: str = DEFAULT_PROVIDER_ID,
        provider_headers: dict[str, str] | None = None,
    ) -> tuple[bool, float, str]:
        if not validate_provider_public_url(provider_id, base_url):
            return False, 0.0, f"The {PROVIDER_LABELS.get(provider_id, 'selected provider')} URL failed HTTPS host validation."

        health_path = (
            "/.1clickhost-health/" + urllib.parse.quote(session_id, safe="")
            + f"?probe={secrets.token_urlsafe(8)}"
        )
        probe_headers = dict(provider_headers or {})
        probe_headers["User-Agent"] = f"{HTTP_USER_AGENT} health check"
        if probe_token:
            probe_headers[PROBE_HEADER] = probe_token
        try:
            status, headers, body = bounded_https_get(
                base_url.rstrip("/") + health_path, timeout, MAX_PUBLIC_HEALTH_BODY, probe_headers,
            )
        except HealthRequestError as exc:
            return False, 0.0, f"Health endpoint {exc}."
        except Exception as exc:
            category = _health_error_category(exc, "health request")
            return False, 0.0, f"Health endpoint {category} ({type(exc).__name__}): {redact_diagnostic_text(str(exc))}."
        if status in (429, 503):
            value = headers.get("Retry-After", "") if headers else ""
            retry_after = parse_retry_after(value)
            return False, retry_after or 0.0, f"Health endpoint returned HTTP {status}; Retry-After={value or 'absent'}."
        if status == 407:
            return False, 0.0, "Proxy error: health endpoint returned HTTP 407 (proxy authentication required)."
        if status != 200:
            return False, 0.0, f"Health endpoint returned HTTP {status}."
        if body != expected_body:
            got_hash = hashlib.sha256(body).hexdigest()
            expected_hash = hashlib.sha256(expected_body).hexdigest()
            return False, 0.0, (
                f"Health endpoint content mismatch: expected {len(expected_body)} bytes sha256={expected_hash}; "
                f"received {len(body)} bytes sha256={got_hash}."
            )

        if not verify_index:
            return True, 0.0, "Public session health check passed."

        try:
            index_url = base_url.rstrip("/") + f"/?__1clickhost_probe={secrets.token_urlsafe(8)}"
            status, index_headers, _body = bounded_https_get(
                index_url, timeout, 0, probe_headers, method="HEAD",
            )
        except HealthRequestError as exc:
            return False, 0.0, f"Index page {exc}."
        except Exception as exc:
            category = _health_error_category(exc, "index request")
            return False, 0.0, f"Index page {category} ({type(exc).__name__}): {redact_diagnostic_text(str(exc))}."
        if status == 407:
            return False, 0.0, "Proxy error: index request returned HTTP 407 (proxy authentication required)."
        if status in (429, 503):
            value = index_headers.get("Retry-After", "") if index_headers else ""
            retry_after = parse_retry_after(value)
            return False, retry_after or 0.0, f"Index request returned HTTP {status}; Retry-After={value or 'absent'}."
        if status != 200:
            return False, 0.0, f"Index request returned HTTP {status}."
        return True, 0.0, "Public HTTPS and website route checks passed."

    def _verify_public_until(self, timeout: float) -> tuple[bool, str, float]:
        deadline = time.monotonic() + max(1.0, float(timeout))
        last_reason = "The public address did not pass its health check."
        last_logged_reason = ""
        last_logged_at = 0.0
        retry_after = 0.0
        waited_for_provider = False
        self._log(
            "INFO", "Health Check",
            f"Starting public HTTPS verification ({timeout:.0f}s timeout); urllib proxy selection: "
            f"{urllib_proxy_summary(self.public_url)}.",
        )
        provider = self.provider
        if provider is not None:
            remaining = max(0.0, deadline - time.monotonic())
            connected, connection_detail = provider.wait_for_connection(remaining, self.stop_event)
            if not connected:
                self._log("ERROR", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), connection_detail)
                return False, connection_detail, 0.0
            protocol = provider.get_transport_name()
            self._log(
                "INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"),
                f"Tunnel process ready; transport={protocol}.",
            )
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if not self.is_current():
                return False, "This publishing session was replaced.", 0.0
            if self._provider_output_rate_limited:
                return False, self._rate_limit_message(), 0.0
            server = self.server
            if not server:
                return False, "The local server is no longer available.", 0.0
            request_timeout = min(5.0, max(0.2, deadline - time.monotonic()))
            ok, retry_after, last_reason = self._public_health_check(
                self.public_url, server.health_session_id, server.health_body,
                server.index_sha256, timeout=request_timeout, probe_token=server.probe_token,
                provider_id=self.provider_id,
                provider_headers=provider.get_health_probe_headers() if provider else None,
            )
            if ok:
                if self.stop_event.is_set() or not self.is_current():
                    return False, "This publishing session was stopped or replaced.", 0.0
                self._clear_retry_after()
                return True, "Public health check passed.", 0.0
            now = time.monotonic()
            rate_limited = is_http_status(last_reason, 429)
            transient = is_transient_public_route_failure(last_reason)
            should_log = last_reason != last_logged_reason or now - last_logged_at >= (20.0 if transient else 5.0)
            if should_log:
                if transient:
                    message = f"Waiting for public DNS/route readiness: {last_reason}"
                    self._log("INFO", "Health Check", message)
                else:
                    self._log("ERROR", "Health Check", last_reason)
                last_logged_reason = last_reason
                last_logged_at = now
            if rate_limited:
                self._provider_rate_limited = True
                if not retry_after:
                    message = self._rate_limit_message()
                    self._log("WARNING", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), message)
                    self.ui_event({"kind": "notification", "message": message})
                    return False, message, 0.0
            elif not transient:
                return False, last_reason, 0.0
            if retry_after:
                remaining = self._remember_retry_after(retry_after)
                if remaining > MAX_AUTOMATIC_RETRY_AFTER_SECONDS:
                    return False, f"{PROVIDER_LABELS.get(self.provider_id, 'Provider')} requires a longer wait; automatic retries have stopped.", remaining
                if waited_for_provider:
                    return False, last_reason, remaining
                waited_for_provider = True
                if self._wait_for_retry() == "cancelled":
                    return False, "This publishing session was stopped.", remaining
                # A provider delay is mandatory and can exceed the normal
                # verification window. Allow one request after that full delay.
                deadline = max(deadline, time.monotonic() + 5.0)
            else:
                remaining_window = max(0.0, deadline - time.monotonic())
                if remaining_window > 0:
                    self.stop_event.wait(min(1.0 + random.uniform(0.0, 0.75), remaining_window))
        return False, last_reason, retry_after

    def run(self) -> None:
        site = self.store.get(self.site_id)
        if not site:
            self.finished_event.set()
            return
        final_status = "OFFLINE"
        final_message = "Publishing was stopped."
        preserve_error = False
        try:
            root = SecurityManager.validate_site_root(site["path"])
            self.emit(
                "INFO", "Site", f"Preparing {site['name']}.", status="STARTING",
                error="", public_url="", local_url="", health_status="PENDING",
            )
            if self.stop_event.is_set():
                raise InterruptedError("Publishing was stopped.")

            executable: Path | None = None
            if self.provider_id == "cloudflare":
                executable, version = CloudflaredInstaller.ensure(self.progress)
                self.settings.update({"cloudflared_version": version})
            elif self.provider_id in SSH_PROVIDER_CLASSES:
                ssh_status = OpenSSHClientManager.check()
                if not ssh_status.available:
                    raise RuntimeError(ssh_status.reason)
                self.emit("INFO", "OpenSSH", f"Using {ssh_status.version}.")
            else:
                raise RuntimeError(f"Unsupported tunnel provider identifier: {self.provider_id!r}.")
            if self.stop_event.is_set():
                raise InterruptedError("Publishing was stopped.")

            preferred = int(self.settings.get("preferred_port", 8080))
            server = StaticWebServer(
                self.site_id, root, preferred,
                bool(self.settings.get("auto_port", True)),
            )
            if not self._register_resource("server", server):
                server.stop()
                raise InterruptedError("Publishing was stopped before the local server could start.")
            local_port = server.start(cancelled=self.stop_event)
            self.local_url = f"http://127.0.0.1:{local_port}"
            self.emit(
                "OK", "Server", f"Local server started on port {local_port}.",
                status="CONNECTING", port=local_port, local_url=self.local_url,
            )
            if self.stop_event.is_set():
                raise InterruptedError("Publishing was stopped.")

            provider = create_tunnel_provider(
                self.provider_id, self.site_id, self._provider_line, executable,
                str(self.settings.get("cloudflare_protocol", "auto")),
            )
            if isinstance(provider, SSHTunnelProvider):
                provider.diagnostic = self.settings.get("logging_mode", "normal") == "diagnostic"
            provider.set_exit_callback(self._on_provider_exit)
            if not self._register_resource("provider", provider):
                provider.stop()
                raise InterruptedError("Publishing was stopped before Cloudflared could start.")
            timeout = int(self.settings.get("connect_timeout", 90))
            self.emit("INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "Starting tunnel process...")
            self.public_url = provider.start(self.local_url, timeout, self.stop_event)
            if self.stop_event.is_set():
                raise InterruptedError("Publishing was stopped.")
            self.emit(
                "INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"),
                f"Public HTTPS address received (UNVERIFIED): {self.public_url}",
                status="VERIFYING", public_url=self.public_url,
                local_url=self.local_url, port=self.port, health_status="CHECKING",
            )
            if not provider.alive():
                raise RuntimeError(f"{PROVIDER_LABELS.get(self.provider_id, 'Tunnel')} stopped after creating its public address.")
            if not self.server or not self._probe(
                self.local_url, server.health_session_id, timeout=3,
                expected_body=server.health_body, probe_token=server.probe_token,
            ):
                raise RuntimeError("The local website stopped responding after the tunnel started.")
            verified, reason, retry_after = self._verify_public_until(
                int(self.settings.get("public_check_timeout", 120))
            )
            if self.stop_event.is_set() or not self.is_current():
                raise InterruptedError("Publishing was stopped.")
            if not verified:
                raise RuntimeError(reason)
            self.store.update(self.site_id, retry_after_until="")
            self.started_monotonic = time.monotonic()
            self._last_successful_health_check = utc_now()
            self._consecutive_health_failures = 0
            self.emit(
                "INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"),
                f"Public HTTPS health check passed. Address: {self.public_url}",
                status="ONLINE", public_url=self.public_url,
                local_url=self.local_url, port=self.port,
                started_at=utc_now(), requests=self.server.count(), error="",
                health_status="PASS", health_failures=0,
                health_check_at=self._last_successful_health_check,
            )
            self.ui_event({"kind": "published", "site_id": self.site_id, "url": self.public_url})
            final_status, final_message, preserve_error = self._monitor()
        except InterruptedError:
            final_status = "OFFLINE"
            final_message = "Publishing was stopped."
        except Exception as exc:
            if self.stop_event.is_set():
                final_status = "OFFLINE"
                final_message = "Publishing was stopped."
            else:
                message = self._friendly_error(exc)
                self.emit(
                    "ERROR", "Publish", message, status="ERROR", error=message,
                    health_status="FAIL" if self.public_url else "PENDING",
                )
                final_status = "ERROR"
                final_message = message
                preserve_error = True
        finally:
            if not self._cleaned:
                self._cleanup(
                    final_status=final_status, message=final_message,
                    preserve_error=preserve_error,
                )
            self.finished_event.set()

    def _on_provider_exit(self) -> None:
        if not self.stop_event.is_set() and self.is_current():
            self.provider_exit_event.set()
            self._monitor_wakeup.set()

    def _provider_line(self, level: str, line: str) -> None:
        safe_line = redact_diagnostic_text(line[:500])
        source = PROVIDER_LABELS.get(self.provider_id, "Tunnel")
        is_rate_limited = is_cloudflare_rate_limit_signal(safe_line) or bool(re.search(
            r"(?i)(too many requests|rate limit|rate limited|http(?:\s+status)?\s+429)", safe_line
        ))
        if is_rate_limited:
            self._provider_rate_limited = True
            self._provider_output_rate_limited = True
        if self.settings and self.settings.get("logging_mode", "normal") == "diagnostic":
            self.emit(level, source, safe_line)
            return
        if is_rate_limited:
            self.emit("WARNING", source, f"{source} reported an explicit rate limit; automatic tunnel replacement is disabled.")
            return
        normalized_level = str(level).upper()
        lower = safe_line.casefold()
        if normalized_level in ("ERROR", "ERR") or any(term in lower for term in (
            "connection lost", "connection terminated", "failed to serve", "disconnected from edge",
        )):
            self.emit("WARNING", source, f"{source} reported a tunnel diagnostic; enable Diagnostic logging for details.")

    @staticmethod
    def _friendly_error(exc: BaseException) -> str:
        text = str(exc).strip()
        lower = text.casefold()
        if isinstance(exc, FileNotFoundError) or "does not exist" in lower:
            return "The selected website folder or its index.html file is missing."
        if isinstance(exc, PermissionError) or "permission" in lower or "access is denied" in lower:
            return "Windows denied access to a file or folder. Check its permissions."
        if isinstance(exc, TimeoutError):
            if "did not provide a public https address" in lower:
                return text[:240]
            return "The operation timed out. Check your internet connection and try again."
        if isinstance(exc, urllib.error.URLError) or "name or service not known" in lower:
            return f"Could not reach {PROVIDER_LABELS.get(self.provider_id, 'the tunnel provider')}. Check your internet connection or firewall."
        if "port" in lower and ("unavailable" in lower or "used" in lower):
            return "The selected local port is in use. Choose another port or enable automatic selection."
        if not text:
            return "The website could not be published."
        if len(text) > 240:
            text = text[:237] + "..."
        return text

    def _monitor(self) -> tuple[str, str, bool]:
        interval = max(30, min(300, int(self.settings.get("public_health_interval", 60))))
        next_health_check = time.monotonic() + interval + random.uniform(0.0, min(5.0, interval * 0.05))
        last_visitor_count = server.count() if (server := self.server) else 0
        last_visitor_at = time.monotonic()
        pinggy_warning_sent = False
        while not self.stop_event.is_set():
            self._monitor_wakeup.clear()
            if self.provider_exit_event.is_set():
                next_health_check = min(next_health_check, time.monotonic())
            wait_time = max(0.0, next_health_check - time.monotonic())
            if wait_time > 0:
                self._monitor_wakeup.wait(wait_time)
            if self.stop_event.is_set():
                break
            if not self.provider_exit_event.is_set() and time.monotonic() < next_health_check:
                continue
            if not self.is_current():
                return "OFFLINE", "", False
            server = self.server
            provider = self.provider
            if not server:
                if self.stop_event.is_set():
                    return "OFFLINE", "Publishing was stopped.", False
                return "ERROR", "The local server is no longer available.", True
            if provider:
                limits = provider.get_limits()
                uptime = max(0.0, time.monotonic() - self.started_monotonic)
                max_session = int(limits.get("max_session_seconds", 0) or 0)
                if max_session and uptime >= max_session:
                    return "ERROR", f"{PROVIDER_LABELS.get(self.provider_id, 'Provider')} free session limit reached; start a new session if permitted by the provider.", True
                if self.provider_id == "pinggy" and max_session and uptime >= max_session - 120 and not pinggy_warning_sent:
                    self.emit("WARNING", self.provider_id, "The provider's documented free-session limit is approaching; no automatic renewal will be attempted.")
                    pinggy_warning_sent = True
                visitor_count = server.count()
                if visitor_count != last_visitor_count:
                    last_visitor_count = visitor_count
                    last_visitor_at = time.monotonic()
                idle_seconds = int(limits.get("idle_seconds", 0) or 0)
                if idle_seconds and time.monotonic() - last_visitor_at >= idle_seconds:
                    return "ERROR", f"{PROVIDER_LABELS.get(self.provider_id, 'Provider')} free idle limit reached; automatic renewal is disabled.", True
            if provider and provider.alive():
                ok, retry_after, reason = self._public_health_check(
                    self.public_url, server.health_session_id, server.health_body,
                    server.index_sha256, timeout=5, verify_index=False,
                    probe_token=server.probe_token, provider_id=self.provider_id,
                    provider_headers=provider.get_health_probe_headers(),
                )
            else:
                reason = provider.get_exit_reason() if provider else "Tunnel process exited."
                ok, retry_after = False, 0.0
                self.provider_exit_event.set()
                self._consecutive_health_failures = max(2, self._consecutive_health_failures)
                nonrecoverable = re.search(
                    r"(?i)(host key|fingerprint|permission denied|authentication|account required|payment required|"
                    r"forwarding failed|too many tunnels|rate limit|quota|session expired|limit reached)",
                    reason,
                )
                if nonrecoverable or self._provider_rate_limited:
                    return "ERROR", f"{PROVIDER_LABELS.get(self.provider_id, 'Provider')} stopped for a non-retryable reason: {reason[:220]}", True
            if self.stop_event.is_set() or not self.is_current():
                break
            if ok:
                self._consecutive_health_failures = 0
                self._clear_retry_after()
                self._last_successful_health_check = utc_now()
                self.store.update(self.site_id, health_status="PASS", health_failures=0,
                                  health_check_at=self._last_successful_health_check,
                                  requests=server.count())
                self.ui_event({"kind": "metrics", "site_id": self.site_id, "requests": server.count()})
                next_health_check = time.monotonic() + interval
                continue

            if retry_after:
                remaining_retry = self._remember_retry_after(retry_after)
                if remaining_retry > MAX_AUTOMATIC_RETRY_AFTER_SECONDS:
                    return "ERROR", self._retry_stopped_message(), True
            elif is_http_status(reason, 429):
                self._provider_rate_limited = True
                return "ERROR", self._rate_limit_message(), True
            self._consecutive_health_failures += 1
            self.store.update(self.site_id, health_status="FAIL", health_failures=self._consecutive_health_failures)
            if self._consecutive_health_failures < 3:
                self._log("WARNING", "Health", reason[:240])
                next_health_check = max(time.monotonic() + interval, self._retry_deadline)
                continue

            if not self.settings.get("auto_reconnect", True):
                self.emit("ERROR", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "The public health check failed three times.",
                          status="ERROR", error="Public health check failed.")
                return "ERROR", "Public health check failed three times.", True

            old_url = self.public_url
            max_attempts = int(self.settings.get("reconnect_attempts", 3))
            self.emit(
                "WARNING", PROVIDER_LABELS.get(self.provider_id, "Tunnel"),
                f"Public health check failed three times; recovering connection (up to {max_attempts} attempts).",
                status="RECONNECTING", health_status="FAIL", health_failures=3,
            )

            recovered = False
            for probe_attempt in range(2):
                if self.stop_event.is_set() or not self.is_current():
                    break
                local_ok = self._probe(
                    self.local_url, server.health_session_id, timeout=3,
                    expected_body=server.health_body, probe_token=server.probe_token,
                )
                if local_ok and provider and provider.alive():
                    wait_result = self._wait_for_retry(float(2 ** probe_attempt))
                    if wait_result == "policy":
                        return "ERROR", self._retry_stopped_message(), True
                    if wait_result == "cancelled":
                        break
                    ok, retry_after, _reason = self._public_health_check(
                        old_url, server.health_session_id, server.health_body,
                        server.index_sha256, timeout=5, probe_token=server.probe_token,
                        provider_id=self.provider_id,
                        provider_headers=provider.get_health_probe_headers() if provider else None,
                    )
                    if retry_after:
                        self._remember_retry_after(retry_after)
                    elif is_http_status(_reason, 429):
                        self._provider_rate_limited = True
                    if retry_after or is_http_status(_reason, 429):
                        return "ERROR", self._rate_limit_message(), True
                    if ok:
                        recovered = True
                        break
                else:
                    break
            if self.stop_event.is_set() or not self.is_current():
                break
            if recovered:
                self.emit(
                    "INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "The existing tunnel is being verified again.",
                    status="VERIFYING", health_status="CHECKING",
                )
                verified_again = bool(
                    self.server is server and self.provider is provider and provider and provider.alive()
                    and self._probe(
                        self.local_url, server.health_session_id, timeout=3,
                        expected_body=server.health_body, probe_token=server.probe_token,
                    )
                )
                if verified_again and not self.stop_event.is_set() and self.is_current():
                    verified_again, retry_after, _reason = self._public_health_check(
                        old_url, server.health_session_id, server.health_body,
                        server.index_sha256, timeout=5, probe_token=server.probe_token,
                        provider_id=self.provider_id,
                        provider_headers=provider.get_health_probe_headers() if provider else None,
                    )
                    if retry_after:
                        self._remember_retry_after(retry_after)
                    elif is_http_status(_reason, 429):
                        self._provider_rate_limited = True
                    if retry_after or is_http_status(_reason, 429):
                        return "ERROR", self._rate_limit_message(), True
                if verified_again and not self.stop_event.is_set() and self.is_current():
                    self._clear_retry_after()
                    self._consecutive_health_failures = 0
                    self._last_successful_health_check = utc_now()
                    self.provider_exit_event.clear()
                    self.emit("OK", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "The existing public connection recovered.",
                              status="ONLINE", health_status="PASS", health_failures=0,
                              health_check_at=self._last_successful_health_check, error="")
                    next_health_check = time.monotonic() + 30 + random.uniform(0, 5)
                    continue
                self.emit(
                    "WARNING", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "The existing tunnel could not be re-verified.",
                    status="RECONNECTING", health_status="FAIL",
                )

            if self._provider_rate_limited:
                return "ERROR", self._rate_limit_message(), True

            reconnected = False
            for attempt in range(1, max_attempts + 1):
                if self.stop_event.is_set() or not self.is_current():
                    break
                backoff = min(2 ** (attempt - 1) + random.uniform(0, 1), 30)
                wait_result = self._wait_for_retry(backoff)
                if wait_result == "policy":
                    return "ERROR", self._retry_stopped_message(), True
                if wait_result == "cancelled":
                    break
                try:
                    if not self._probe(
                        self.local_url, server.health_session_id, timeout=3,
                        expected_body=server.health_body, probe_token=server.probe_token,
                    ):
                        raise RuntimeError("The local server health check failed.")
                    if provider:
                        provider.stop()
                        with self._resource_lock:
                            if self.provider is provider:
                                self.provider = None
                    executable = BIN_DIR / "cloudflared.exe" if self.provider_id == "cloudflare" else None
                    new_provider = create_tunnel_provider(
                        self.provider_id, self.site_id, self._provider_line, executable,
                        str(self.settings.get("cloudflare_protocol", "auto")),
                    )
                    if isinstance(new_provider, SSHTunnelProvider):
                        new_provider.diagnostic = self.settings.get("logging_mode", "normal") == "diagnostic"
                    new_provider.set_exit_callback(self._on_provider_exit)
                    if not self._register_resource("provider", new_provider):
                        new_provider.stop()
                        raise InterruptedError("Publishing was stopped before tunnel recovery.")
                    self.provider_exit_event.clear()
                    self.emit("INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), f"Starting reconnect attempt {attempt}/{max_attempts}.",
                              status="CONNECTING", public_url="")
                    new_url = new_provider.start(
                        self.local_url, int(self.settings.get("connect_timeout", 90)),
                        self.stop_event,
                    )
                    if self.stop_event.is_set() or not self.is_current():
                        raise InterruptedError("Publishing was stopped.")
                    self.public_url = new_url
                    self.emit("INFO", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), f"New public address received (UNVERIFIED): {new_url}",
                              status="VERIFYING", public_url=new_url, health_status="CHECKING")
                    verified, verify_reason, retry_after = self._verify_public_until(
                        int(self.settings.get("public_check_timeout", 120))
                    )
                    self._retry_after = max(self._retry_after, retry_after)
                    if not verified:
                        raise RuntimeError(verify_reason)
                    if self.stop_event.is_set() or not self.is_current():
                        raise InterruptedError("Publishing was stopped.")
                    reconnected = True
                    self._consecutive_health_failures = 0
                    self._clear_retry_after()
                    self._last_successful_health_check = utc_now()
                    self.emit(
                        "OK", PROVIDER_LABELS.get(self.provider_id, "Tunnel"),
                        "Tunnel reconnected with a new address." if old_url != new_url else "Tunnel reconnected.",
                        status="ONLINE", public_url=new_url, error="", health_status="PASS",
                        health_failures=0, health_check_at=self._last_successful_health_check,
                    )
                    if old_url != new_url:
                        self.ui_event({"kind": "url_changed", "site_id": self.site_id, "url": new_url})
                    break
                except InterruptedError:
                    break
                except Exception as exc:
                    self.emit("WARNING", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), f"Reconnect attempt {attempt} failed: {self._friendly_error(exc)}")
                    if self._provider_rate_limited:
                        return "ERROR", self._retry_stopped_message(), True
                    if self.provider:
                        self.provider.stop()
                        with self._resource_lock:
                            if self.provider is not None and not self.provider.alive():
                                self.provider = None
            if self.stop_event.is_set():
                break
            if not reconnected:
                self.emit("ERROR", PROVIDER_LABELS.get(self.provider_id, "Tunnel"), "The reconnection attempts were exhausted.",
                          status="ERROR", public_url="", error="Reconnection attempts exhausted.")
                return "ERROR", "Reconnection attempts were exhausted.", True
            next_health_check = time.monotonic() + interval

        if self.stop_event.is_set():
            return "OFFLINE", "Publishing was stopped.", False
        return "ERROR", "The monitoring task ended unexpectedly.", True

    def stop(self) -> None:
        self.request_stop()

    def _cleanup(self, final_status: str, message: str, preserve_error: bool = False) -> bool:
        with self._cleanup_lock:
            if self._cleaned:
                return self.resources_released
            if getattr(self, "_cleanup_in_progress", False):
                return False
            self._cleanup_in_progress = True
        with self._resource_lock:
            self._closing = True
            self.stop_event.set()
            provider = self.provider
            server = self.server
            if server:
                server.block_requests()

        errors: list[str] = []
        provider_stopped = provider is None
        server_stopped = server is None
        if provider:
            try:
                provider.stop()
                provider_stopped = not provider.alive()
                if not provider_stopped:
                    errors.append(f"{PROVIDER_LABELS.get(self.provider_id, 'Tunnel')} process is still active after Stop.")
            except Exception as exc:
                errors.append(f"{PROVIDER_LABELS.get(self.provider_id, 'Tunnel')} cleanup failed: {exc}")
        if server:
            try:
                server.stop()
                server_stopped = server._server is None and not (server._thread and server._thread.is_alive())
                if not server_stopped:
                    errors.append("Waitress still owns an active server resource after Stop.")
            except Exception as exc:
                errors.append(f"Local server cleanup failed: {exc}")

        with self._resource_lock:
            if provider_stopped and self.provider is provider:
                self.provider = None
            if server_stopped and self.server is server:
                self.server = None
            self.resources_released = self.provider is None and self.server is None and not errors
        self._cleaned = self.resources_released
        with self._cleanup_lock:
            self._cleanup_in_progress = False

        if errors:
            final_status = "ERROR"
            message = "Resource cleanup did not complete: " + " ".join(errors)
            preserve_error = True
        site = self.store.get(self.site_id)
        if site and self.is_current():
            updates: dict[str, Any] = {
                "status": final_status, "public_url": "", "local_url": "",
                "started_at": "", "port": 0,
            }
            updates["error"] = message if preserve_error else ""
            self.store.update(self.site_id, **updates)
            if message:
                level = "ERROR" if final_status == "ERROR" else "INFO"
                record = self._log(level, "Site", message)
                self.ui_event({
                    "kind": "site", "site_id": self.site_id,
                    "site": self.store.get(self.site_id), "log": record,
                })
        return self.resources_released

    @property
    def port(self) -> int:
        return self.server.port if self.server else 0

    def request_count(self) -> int:
        return self.server.count() if self.server else 0

    def uptime_seconds(self) -> int:
        return int(time.monotonic() - self.started_monotonic) if self.started_monotonic else 0
