"""Cloudflare Quick Tunnel process and edge-readiness management."""
import os
import queue
import re
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable
from oneclickhost.constants import MAX_PROVIDER_DIAGNOSTICS
from oneclickhost.paths import APP_DIR, DATA_DIR
from oneclickhost.providers.base import TunnelProvider
from oneclickhost.security.redaction import redact_diagnostic_text
from oneclickhost.system.windows_jobs import WindowsJobProcess
from oneclickhost.core.health_check import is_cloudflare_rate_limit_signal
from oneclickhost.security.url_validation import parse_provider_public_url

class CloudflareTunnelManager(TunnelProvider):
    provider_id = "cloudflare"
    URL_PATTERN = re.compile(
        r"https://(?!api\.trycloudflare\.com\b)[a-z0-9][a-z0-9-]{0,61}[a-z0-9]?\.trycloudflare\.com",
        re.IGNORECASE,
    )

    def __init__(
        self, executable: Path, site_id: str, output_callback: Callable[[str, str], None],
        protocol: str = "auto",
    ) -> None:
        self.executable = executable
        self.site_id = site_id
        self.output_callback = output_callback
        self.protocol = protocol if protocol in ("auto", "quic", "http2") else "auto"
        self.process: Any = None
        self._lock = threading.RLock()
        self._output: queue.Queue[str] = queue.Queue(maxsize=MAX_PROVIDER_DIAGNOSTICS)
        self._url_ready = threading.Event()
        self._edge_connected = threading.Event()
        self._reader_done = threading.Event()
        self._diagnostic_drops = 0
        self._reader: threading.Thread | None = None
        self._diagnostics: threading.Thread | None = None
        self._exit_callback: Callable[[], None] | None = None
        self._stopping = False
        self.url = ""
        self.connection_protocol = ""

    @staticmethod
    def isolated_environment() -> dict[str, str]:
        env = os.environ.copy()
        profile = DATA_DIR / "cloudflared-home"
        profile.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(profile)
        env["USERPROFILE"] = str(profile)
        env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(str(profile))
        env["APPDATA"] = str(profile / "AppData" / "Roaming")
        env["LOCALAPPDATA"] = str(profile / "AppData" / "Local")
        Path(env["APPDATA"]).mkdir(parents=True, exist_ok=True)
        Path(env["LOCALAPPDATA"]).mkdir(parents=True, exist_ok=True)
        env["NO_COLOR"] = "1"
        return env

    def start(self, local_url: str, timeout: float, cancelled: threading.Event) -> str:
        with self._lock:
            if self.process and self.process.poll() is None:
                raise RuntimeError("This site's tunnel is already running.")
            try:
                arguments = ["tunnel", "--protocol", self.protocol, "--url", local_url]
                if os.name == "nt":
                    self.process = WindowsJobProcess.start(
                        self.executable, arguments, APP_DIR, self.isolated_environment(),
                    )
                else:
                    self.process = subprocess.Popen(
                        [str(self.executable), *arguments], cwd=str(APP_DIR),
                        env=self.isolated_environment(), stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                        encoding="utf-8", errors="replace", bufsize=1,
                    )
            except OSError as exc:
                raise RuntimeError(f"Could not start Cloudflared inside its Windows Job Object: {exc}") from exc
            process = self.process
            self._reader = threading.Thread(target=self._read_output, args=(process,), name=f"tunnel-log-{self.site_id[:8]}", daemon=True)
            self._diagnostics = threading.Thread(target=self._consume_output, name=f"tunnel-events-{self.site_id[:8]}", daemon=True)
            self._reader.start()
            self._diagnostics.start()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancelled.is_set():
                self.stop()
                raise InterruptedError("Publishing was stopped.")
            if self._url_ready.wait(0.2):
                with self._lock:
                    candidate = self.url
                    process = self.process
                if candidate and process is not None and process.poll() is None:
                    return candidate
                if candidate:
                    raise RuntimeError("Cloudflared stopped while its Quick Tunnel address was being checked.")
            with self._lock:
                process = self.process
            if process is None or process.poll() is not None:
                code = process.returncode if process else "unknown"
                raise RuntimeError(f"Cloudflared exited before creating a tunnel (code {code}).")
        self.stop()
        raise TimeoutError("Cloudflared did not return a Quick Tunnel address before the timeout.")

    def wait_for_connection(self, timeout: float, cancelled: threading.Event) -> tuple[bool, str]:
        """Wait for Cloudflared's actual Edge registration, not just its URL banner."""
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if cancelled.is_set():
                return False, "Publishing was stopped while waiting for Cloudflare Edge registration."
            if self._edge_connected.wait(min(0.2, max(0.0, deadline - time.monotonic()))):
                return True, "Registered tunnel connection received."
            process = self.process
            if process is None or process.poll() is not None:
                code = process.returncode if process else "unknown"
                return False, f"Cloudflared exited before registering a tunnel connection (code {code})."
        return False, f"No 'Registered tunnel connection' event arrived within {timeout:.0f} seconds."

    def _read_output(self, process: subprocess.Popen[str]) -> None:
        stream = process.stdout
        if stream is None:
            return
        try:
            for raw_line in iter(lambda: stream.readline(8192), ""):
                line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw_line).strip()
                if line:
                    line = line[:2000]
                    lowered = line.casefold()
                    if "registered tunnel connection" in lowered:
                        self._edge_connected.set()
                    protocol_match = re.search(r"\bprotocol=([a-z0-9_-]+)", line, re.IGNORECASE)
                    if protocol_match:
                        self.connection_protocol = protocol_match.group(1).casefold()
                    candidate = parse_provider_public_url("cloudflare", line)
                    if candidate:
                        with self._lock:
                            self.url = candidate
                        self._url_ready.set()
                    try:
                        self._output.put_nowait(line)
                    except queue.Full:
                        self._diagnostic_drops += 1
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
            self._reader_done.set()
            if process.poll() is not None and not self._stopping and self._exit_callback:
                try:
                    self._exit_callback()
                except Exception:
                    pass

    def _consume_output(self) -> None:
        while not self._reader_done.is_set() or not self._output.empty():
            try:
                line = self._output.get(timeout=0.2)
            except queue.Empty:
                continue
            lowered = line.casefold()
            if "registered tunnel connection" in lowered:
                self._edge_connected.set()
            protocol_match = re.search(r"\bprotocol=([a-z0-9_-]+)", line, re.IGNORECASE)
            if protocol_match:
                self.connection_protocol = protocol_match.group(1).casefold()
            level_match = re.search(r"(?:^|\s)(INF|INFO|WRN|WARN|WARNING|ERR|ERROR)(?:\s|$)", line, re.IGNORECASE)
            if level_match:
                marker = level_match.group(1).upper()
                level = "INFO" if marker in ("INF", "INFO") else "WARNING" if marker in ("WRN", "WARN", "WARNING") else "ERROR"
            elif any(token in lowered for token in ("failed", "error", "unable to", "retrying")) or is_cloudflare_rate_limit_signal(line):
                level = "WARNING"
            else:
                continue
            safe_line = redact_diagnostic_text(line)[:500]
            try:
                self.output_callback(level, safe_line)
            except Exception:
                pass
        if self._diagnostic_drops:
            try:
                self.output_callback(
                    "WARNING",
                    f"{self._diagnostic_drops} Cloudflared diagnostic lines were dropped after the bounded queue filled.",
                )
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            process = self.process
            self._stopping = True
        if process is None:
            return
        errors: list[str] = []
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                try:
                    if isinstance(process, WindowsJobProcess):
                        process.kill_tree()
                    else:
                        process.kill()
                    process.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    errors.append(f"Could not force the tunnel process to stop: {exc}")
            except OSError as exc:
                errors.append(f"Could not terminate the tunnel process: {exc}")
        if isinstance(process, WindowsJobProcess):
            # Closing the last Job Object handle is the final containment boundary
            # for any descendants Cloudflared may have started.
            process.close_job()
            if process.poll() is None:
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    errors.append("The Cloudflared process remained active after closing its Job Object.")
                except OSError as exc:
                    errors.append(f"Could not verify Cloudflared shutdown: {exc}")
        elif process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f"The tunnel process remained active after force termination: {exc}")

        if process.poll() is None:
            errors.append("The tunnel process is still running.")
        else:
            with self._lock:
                if self.process is process:
                    self.process = None
        if self._reader and self._reader.is_alive():
            self._reader.join(timeout=2)
        if self._reader and self._reader.is_alive() and process.stdout is not None:
            try:
                process.stdout.close()
            except OSError as exc:
                errors.append(f"Could not close the Cloudflared output pipe: {exc}")
            self._reader.join(timeout=2)
        if self._diagnostics and self._diagnostics.is_alive():
            self._diagnostics.join(timeout=2)
        if (self._reader and self._reader.is_alive()) or (self._diagnostics and self._diagnostics.is_alive()):
            errors.append("Cloudflared output worker threads did not stop.")
        if isinstance(process, WindowsJobProcess):
            if process.poll() is not None:
                process.close()
        if errors:
            raise RuntimeError(" ".join(errors))

    def alive(self) -> bool:
        with self._lock:
            return bool(self.process and self.process.poll() is None)
