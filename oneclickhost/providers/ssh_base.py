"""Shared Windows OpenSSH reverse-tunnel process management."""
import codecs
import json
import os
import queue
import re
import secrets
import subprocess
import threading
import time
import urllib.parse
from collections import deque
from pathlib import Path
from typing import Any, Callable
from oneclickhost.constants import MAX_PROVIDER_DIAGNOSTICS, PROVIDER_LABELS, PROVIDER_METADATA
from oneclickhost.paths import APP_DIR, DATA_DIR, SSH_CONFIG_PATH, SSH_DATA_DIR
from oneclickhost.providers.base import TunnelProvider
from oneclickhost.security.host_keys import SSHHostKeyStore
from oneclickhost.security.redaction import redact_diagnostic_text
from oneclickhost.security.url_validation import parse_provider_public_url, validate_provider_public_url
from oneclickhost.server.file_security import stat_module
from oneclickhost.system.openssh import OpenSSHClientManager
from oneclickhost.system.windows_jobs import WindowsJobProcess


def validate_local_forward_target(local_url: str) -> bool:
    """Accept only the active site's plain HTTP loopback URL and port."""
    try:
        parsed = urllib.parse.urlsplit(local_url)
        return (
            parsed.scheme == "http"
            and parsed.hostname == "127.0.0.1"
            and parsed.port is not None
            and 1 <= parsed.port <= 65535
            and parsed.path in ("", "/")
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


class SSHTunnelProvider(TunnelProvider):
    """One OpenSSH reverse-forward process owned by one website session."""

    provider_id = ""
    def __init__(self, site_id: str, output_callback: Callable[[str, str], None]) -> None:
        self.site_id = site_id
        self.output_callback = output_callback
        self.metadata = PROVIDER_METADATA[self.provider_id]
        self.process: Any = None
        self.url = ""
        self.connection_protocol = "SSH"
        self.started_at = 0.0
        self._lock = threading.RLock()
        self._url_ready = threading.Event()
        self._reader_done = threading.Event()
        self._reader: threading.Thread | None = None
        self._exit_callback: Callable[[], None] | None = None
        self._diagnostic_queue: queue.Queue[tuple[str, str]] = queue.Queue(maxsize=MAX_PROVIDER_DIAGNOSTICS)
        self._diagnostic_drops = 0
        self._diagnostic_worker: threading.Thread | None = None
        self._output_tail = deque(maxlen=32)
        self._last_stage = "SSH_CLIENT_AVAILABLE"

    def get_public_url(self) -> str:
        return self.url

    def validate_public_url(self, url: str) -> bool:
        return validate_provider_public_url(self.provider_id, url)

    def get_capabilities(self) -> dict[str, Any]:
        return {"client": "Windows OpenSSH Client", "anonymous": True, "https": True}

    def get_health_probe_headers(self) -> dict[str, str]:
        if self.provider_id == "pinggy":
            return {"X-Pinggy-No-Screen": "1"}
        if self.provider_id == "serveo":
            return {"serveo-skip-browser-warning": "true"}
        if self.provider_id == "tunnl_gg":
            return {"tunnl-skip-browser-warning": "true"}
        return {}

    def get_limits(self) -> dict[str, Any]:
        return dict(self.metadata.get("limits", {}))

    def get_exit_reason(self) -> str:
        # Favor the latest provider output: welcome banners can be long and may
        # otherwise hide the actual authentication/forwarding failure.
        tail = " | ".join(list(self._output_tail)[-5:])
        if tail:
            return redact_diagnostic_text(tail)[-900:]
        return f"{PROVIDER_LABELS[self.provider_id]} SSH process exited."

    @staticmethod
    def _ensure_blank_askpass(provider_id: str) -> Path:
        """Install a fixed blank-answer helper for explicitly supported anonymous SSH auth."""
        if provider_id not in ("pinggy", "serveo"):
            raise RuntimeError("Blank SSH askpass is not enabled for this provider.")
        askpass = SSH_DATA_DIR / f"{provider_id}-blank-askpass.cmd"
        expected = b"@echo off\r\necho.\r\n"
        if os.path.lexists(askpass):
            info = askpass.lstat()
            attrs = getattr(info, "st_file_attributes", 0)
            reparse = getattr(stat_module(), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if askpass.is_symlink() or attrs & reparse or not askpass.is_file() or getattr(info, "st_nlink", 1) > 1:
                raise RuntimeError(f"The {PROVIDER_LABELS[provider_id]} askpass helper is not a safe app-managed regular file.")
            if askpass.read_bytes() != expected:
                raise RuntimeError(f"The {PROVIDER_LABELS[provider_id]} askpass helper was changed; refusing to run it.")
            return askpass
        descriptor = os.open(askpass, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(expected)
            handle.flush()
            os.fsync(handle.fileno())
        return askpass

    @staticmethod
    def _isolated_environment(provider_id: str = "") -> dict[str, str]:
        env = os.environ.copy()
        env.pop("SSH_AUTH_SOCK", None)
        env.pop("SSH_ASKPASS", None)
        env.pop("GIT_SSH", None)
        env.pop("GIT_SSH_COMMAND", None)
        profile = SSH_DATA_DIR / "profile"
        profile.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(profile)
        env["USERPROFILE"] = str(profile)
        env["NO_COLOR"] = "1"
        if provider_id in ("pinggy", "serveo"):
            askpass = SSHTunnelProvider._ensure_blank_askpass(provider_id)
            # The providers' documented anonymous modes use a blank
            # noninteractive response. This helper returns only an empty line
            # and is selected only after the official host key has been pinned.
            env["SSH_ASKPASS"] = str(askpass)
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env["DISPLAY"] = "1"
        return env

    def _arguments(self, local_port: int, ssh_port: int | None = None) -> list[str]:
        host = str(self.metadata["host"])
        port = int(ssh_port or self.metadata["port"])
        username = str(self.metadata.get("username") or "")
        destination = f"{username}@{host}" if username else host
        forward = f"{self.metadata['remote_port']}:127.0.0.1:{int(local_port)}"
        arguments = ["-F", str(SSH_CONFIG_PATH), "-T", "-p", str(port), "-R", forward,
                     "-o", "ExitOnForwardFailure=yes"]
        if getattr(self, "diagnostic", False):
            arguments.insert(0, "-vvv")
        if self.provider_id == "pinggy":
            arguments.extend((
                "-o", "BatchMode=no", "-o", "PasswordAuthentication=yes",
                "-o", "PreferredAuthentications=password", "-o", "NumberOfPasswordPrompts=1",
            ))
        elif self.provider_id == "serveo":
            arguments.extend((
                "-o", "BatchMode=no", "-o", "PasswordAuthentication=no",
                "-o", "KbdInteractiveAuthentication=yes",
                "-o", "PreferredAuthentications=keyboard-interactive",
                "-o", "NumberOfPasswordPrompts=1",
            ))
        if self.provider_id == "tunnl_gg":
            arguments.insert(0, "-n")
        arguments.extend((destination, *self.metadata.get("arguments", ())))
        return arguments

    def start(self, local_url: str, timeout: float, cancelled: threading.Event) -> str:
        status = OpenSSHClientManager.check()
        if not status.available:
            raise RuntimeError(status.reason)
        try:
            port_text = urllib.parse.urlsplit(local_url).port
        except ValueError as exc:
            raise ValueError("The local forwarding address is invalid.") from exc
        if not port_text or not (1 <= int(port_text) <= 65535):
            raise ValueError("The SSH tunnel requires the active website's allocated local port.")
        if not validate_local_forward_target(local_url):
            raise ValueError("SSH forwarding is restricted to this website's 127.0.0.1 port.")
        ports = tuple(int(item) for item in self.metadata.get("ports", (self.metadata["port"],)))
        with self._lock:
            if self.process and self.process.poll() is None:
                raise RuntimeError("This site's SSH tunnel is already running.")
        deadline = time.monotonic() + max(1.0, float(timeout))
        previous_error = ""
        for port_index, ssh_port in enumerate(ports):
            SSHHostKeyStore.ensure_pinned_host(
                self.provider_id, Path(status.executable), timeout=min(15.0, max(2.0, deadline - time.monotonic())),
                port=ssh_port,
            )
            with self._lock:
                self.url = ""
                self._url_ready.clear()
                self._reader_done.clear()
                self._stopping = False
                self._last_stage = "SSH_CLIENT_AVAILABLE"
                arguments = self._arguments(int(port_text), ssh_port)
                # Provider URL output is sent on the SSH session channel, so
                # keep stdin open without allocating a PTY. Pinggy's blank
                # password is answered only through its isolated askpass helper.
                keep_stdin_open = self.provider_id != "tunnl_gg"
                environment = self._isolated_environment(self.provider_id)
                try:
                    if os.name == "nt":
                        self.process = WindowsJobProcess.start(
                            Path(status.executable), arguments, APP_DIR, environment,
                            keep_stdin_open=keep_stdin_open,
                        )
                    else:
                        self.process = subprocess.Popen(
                            [status.executable, *arguments], cwd=str(APP_DIR), env=environment,
                            stdin=subprocess.PIPE if keep_stdin_open else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1, shell=False,
                        )
                except OSError as exc:
                    raise RuntimeError(f"Could not start the Windows OpenSSH Client ({type(exc).__name__}: {redact_diagnostic_text(str(exc))}).") from exc
                process = self.process
                self.started_at = time.monotonic()
                self._reader = threading.Thread(
                    target=self._read_output, args=(process,), name=f"ssh-output-{self.site_id[:8]}", daemon=True,
                )
                self._diagnostic_worker = threading.Thread(
                    target=self._consume_diagnostics, name=f"ssh-events-{self.site_id[:8]}", daemon=True,
                )
                self._reader.start()
                self._diagnostic_worker.start()

            while time.monotonic() < deadline:
                if cancelled.is_set():
                    self.stop()
                    raise InterruptedError("Publishing was stopped.")
                if self._url_ready.wait(0.2):
                    if self.url and self.alive():
                        return self.url
                process = self.process
                if process is None or process.poll() is not None:
                    code = process.returncode if process else "unknown"
                    self._reader_done.wait(1.0)
                    detail = self.get_exit_reason()
                    stage = f" Last SSH stage: {self._last_stage}." if getattr(self, "diagnostic", False) else ""
                    error = f"{PROVIDER_LABELS[self.provider_id]} SSH exited before providing an address (code {code}) on port {ssh_port}. {detail}{stage}"
                    self.stop()
                    if (
                        self.provider_id == "serveo" and port_index + 1 < len(ports)
                        and self._is_transport_failure(detail)
                    ):
                        previous_error = error
                        self.output_callback("WARNING", f"Serveo port {ssh_port} had a transport failure; trying its documented port {ports[port_index + 1]}.")
                        break
                    raise RuntimeError(error)
            else:
                self.stop()
                suffix = f" Previous attempt: {previous_error}" if previous_error else ""
                raise TimeoutError(f"{PROVIDER_LABELS[self.provider_id]} did not provide a public HTTPS address within {timeout:.0f} seconds.{suffix}")
        raise RuntimeError(previous_error or f"{PROVIDER_LABELS[self.provider_id]} could not establish its SSH tunnel.")

    @staticmethod
    def _is_transport_failure(detail: str) -> bool:
        value = str(detail).casefold()
        hard_failures = (
            "host key", "fingerprint", "permission denied", "authentication",
            "account required", "payment required", "too many connections",
            "rate limit", "forwarding failed", "administratively prohibited",
            "connection refused by forwarding server",
        )
        if any(term in value for term in hard_failures):
            return False
        return any(term in value for term in (
            "connection refused", "connection timed out", "operation timed out",
            "network is unreachable", "no route to host", "connection reset by",
        ))

    def wait_for_connection(self, timeout: float, cancelled: threading.Event) -> tuple[bool, str]:
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if cancelled.is_set():
                return False, "Publishing was stopped while waiting for the SSH tunnel."
            if not self.alive():
                return False, self.get_exit_reason()
            if self.url:
                # The subsequent unique HTTPS Health Check, not the SSH process,
                # is the authority for ONLINE state.
                return True, "SSH process is active; public HTTPS readiness is being verified."
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        return False, "SSH process did not provide a tunnel address before the readiness timeout."

    def _read_output(self, process: Any) -> None:
        stream = process.stdout
        if stream is None:
            self._reader_done.set()
            return
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        raw_stream = getattr(stream, "buffer", stream)
        read_chunk = getattr(raw_stream, "read1", raw_stream.read)
        partial = ""
        try:
            while True:
                raw_chunk = read_chunk(4096)
                if not raw_chunk:
                    break
                chunk = decoder.decode(raw_chunk) if isinstance(raw_chunk, bytes) else str(raw_chunk)
                partial = (partial + chunk)[-8192:]
                lines = partial.splitlines(keepends=True)
                partial = ""
                if lines and not lines[-1].endswith(("\n", "\r")):
                    partial = lines.pop()[-8192:]
                for raw_line in lines:
                    self._handle_output_line(raw_line)
                # Some providers emit one complete JSON object without a
                # newline. Treat a successfully decoded object, or an explicit
                # whitespace token delimiter, as the end of that record. Never
                # accept a URL merely because the current read chunk stopped.
                if partial and not self.url:
                    record = partial.strip()
                    complete_record = False
                    if record.startswith("{") and record.endswith("}"):
                        try:
                            json.loads(record)
                            complete_record = True
                        except (json.JSONDecodeError, TypeError):
                            pass
                    if not complete_record:
                        token = re.search(r"https://[^\s]+", partial, re.IGNORECASE)
                        complete_record = bool(token and token.end() < len(partial) and partial[token.end()].isspace())
                    if complete_record:
                        self._handle_output_line(partial)
                        partial = ""
            tail = decoder.decode(b"", final=True)
            partial = (partial + tail)[-8192:]
            if partial:
                self._handle_output_line(partial)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
            self._reader_done.set()
            if process.poll() is not None and not getattr(self, "_stopping", False):
                callback = self._exit_callback
                if callback:
                    try:
                        callback()
                    except Exception:
                        pass

    def _handle_output_line(self, raw_line: str) -> None:
        full_line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(raw_line)).strip()[:8192]
        if not full_line:
            return
        if getattr(self, "diagnostic", False):
            lowered_debug = full_line.casefold()
            if "connection established" in lowered_debug:
                self._last_stage = "TCP_CONNECTED"
            elif "remote protocol version" in lowered_debug:
                self._last_stage = "SSH_BANNER_RECEIVED"
            elif "host '" in lowered_debug and "is known and matches" in lowered_debug:
                self._last_stage = "HOST_KEY_VERIFIED"
            elif "authenticated to " in lowered_debug:
                self._last_stage = "AUTHENTICATED"
            elif "remote forward success" in lowered_debug:
                self._last_stage = "REVERSE_FORWARD_ACCEPTED"
            elif "entering interactive session" in lowered_debug:
                self._last_stage = "SESSION_CHANNEL_READY"
            elif "kex:" in lowered_debug or "ssh2_msg_kexinit" in lowered_debug:
                self._last_stage = "SSH_HANDSHAKE_COMPLETED"
        if not self.url:
            candidate = parse_provider_public_url(self.provider_id, full_line)
            if candidate:
                self.url = candidate
                self._url_ready.set()
        line = full_line[:1800]
        self._output_tail.append(redact_diagnostic_text(line)[:180])
        lowered = line.casefold()
        if any(term in lowered for term in ("too many", "rate limit", "limit exceeded", "authentication", "permission denied")):
            level = "WARNING" if "too many" in lowered or "rate" in lowered else "ERROR"
        elif any(term in lowered for term in ("error", "failed", "refused", "closed", "warning", "warn")):
            level = "ERROR" if "error" in lowered or "failed" in lowered or "refused" in lowered else "WARNING"
        else:
            level = "INFO"
        try:
            self._diagnostic_queue.put_nowait((level, redact_diagnostic_text(line)[:500]))
        except queue.Full:
            self._diagnostic_drops += 1

    def _consume_diagnostics(self) -> None:
        while not self._reader_done.is_set() or not self._diagnostic_queue.empty():
            try:
                level, line = self._diagnostic_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.output_callback(level, line)
            except Exception:
                pass
        if self._diagnostic_drops:
            try:
                self.output_callback("WARNING", f"{self._diagnostic_drops} SSH diagnostic lines were dropped from the bounded queue.")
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
                    errors.append(f"Could not terminate the managed SSH process: {redact_diagnostic_text(str(exc))}")
            except OSError as exc:
                errors.append(f"Could not terminate the managed SSH process: {redact_diagnostic_text(str(exc))}")
        if isinstance(process, WindowsJobProcess):
            process.close_job()
            if process.poll() is None:
                try:
                    process.wait(timeout=4)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    errors.append(f"SSH process remained active after its Job Object closed: {redact_diagnostic_text(str(exc))}")
        if process.poll() is None:
            errors.append("The managed SSH process is still running.")
        else:
            with self._lock:
                if self.process is process:
                    self.process = None
        if self._reader and self._reader.is_alive():
            self._reader.join(timeout=2)
        if self._reader and self._reader.is_alive() and process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass
            self._reader.join(timeout=2)
        if self._diagnostic_worker and self._diagnostic_worker.is_alive():
            self._diagnostic_worker.join(timeout=2)
        if (self._reader and self._reader.is_alive()) or (self._diagnostic_worker and self._diagnostic_worker.is_alive()):
            errors.append("SSH output reader threads did not stop.")
        if isinstance(process, WindowsJobProcess) and process.poll() is not None:
            process.close()
        elif getattr(process, "stdin", None) is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        if errors:
            raise RuntimeError(" ".join(errors))

    def alive(self) -> bool:
        with self._lock:
            return bool(self.process and self.process.poll() is None)
