"""Controlled real Quick Tunnel test against the repository's example_site.

Run separately from the unit suite. One temporary tunnel is created and always
stopped in a finally block. Keep it running at the browser prompt to compare a
real browser with curl.exe, urllib, and SiteSession's verification path.
"""

import hashlib
import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
import oneclickhost.providers.cloudflare as cloudflare_module


from oneclickhost import compat as APP


def curl_get(url: str, output: Path, header: str = "") -> tuple[int, str, str]:
    command = ["curl.exe", "--silent", "--show-error", "--max-time", "15", "--output", str(output), "--write-out", "%{http_code}"]
    if header:
        command.extend(["--header", header])
    command.append(url)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 0, "", f"{type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))}"
    try:
        status = int(result.stdout.strip()[-3:])
    except ValueError:
        status = 0
    return status, result.stdout, APP.redact_diagnostic_text(result.stderr.strip())


def curl_get_with_dns_retry(url: str, output: Path, header: str = "") -> tuple[int, str, str, int]:
    last = (0, "", "no response")
    for attempt in range(1, 4):
        last = curl_get(url, output, header)
        if last[0] != 0 or "could not resolve host" not in last[2].casefold():
            return (*last, attempt)
        if attempt < 3:
            time.sleep(2)
    return (*last, 3)


def edge_executable() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class FakeStore:
    def __init__(self, site_id: str) -> None:
        self.site = {"id": site_id, "name": "example_site", "path": str(APP.EXAMPLE_DIR), "status": "CONNECTING"}

    def get(self, site_id: str):
        return self.site.copy() if site_id == self.site["id"] else None

    def update(self, site_id: str, **values):
        if site_id != self.site["id"]:
            return None
        self.site.update(values)
        return self.site.copy()


class FakeSettings:
    def get(self, key, default=None):
        return {
            "language": "en",
            "public_check_timeout": 120,
            "cloudflare_protocol": os.environ.get("ONECLICKHOST_TEST_PROTOCOL", "auto"),
        }.get(key, default)


class FakeLogs:
    def __init__(self) -> None:
        self.records = []

    def add(self, level, site, source, message):
        record = {"level": level, "site": site, "source": source, "message": message}
        self.records.append(record)
        return record


def run() -> None:
    executable = APP.BIN_DIR / "cloudflared.exe"
    if not executable.is_file():
        raise FileNotFoundError("Cloudflared is not installed. Start the app once before this test.")
    if not APP.EXAMPLE_DIR.is_dir() or not any((APP.EXAMPLE_DIR / name).is_file() for name in ("index.html", "index.htm")):
        raise FileNotFoundError("The repository example_site folder needs index.html or index.htm.")

    protocol = os.environ.get("ONECLICKHOST_TEST_PROTOCOL", "auto")
    if protocol not in ("auto", "quic", "http2"):
        raise ValueError("ONECLICKHOST_TEST_PROTOCOL must be auto, quic, or http2.")
    cancelled = threading.Event()
    cleanup_errors: list[str] = []
    result_failures: list[str] = []
    diagnostics: list[str] = []
    registered_at: list[float] = []
    start_clock = time.monotonic()
    index_path = next(path for path in (APP.EXAMPLE_DIR / "index.html", APP.EXAMPLE_DIR / "index.htm") if path.is_file())
    index_probe_limit = index_path.stat().st_size + 1
    previous_data_dir = cloudflare_module.DATA_DIR
    server = APP.StaticWebServer("live-example-site", APP.EXAMPLE_DIR, 8080, True)
    logs = FakeLogs()
    session = APP.SiteSession(
        "live-example-site", FakeStore("live-example-site"), FakeSettings(), logs, lambda _event: None,
    )
    provider = APP.CloudflareTunnelManager(
        executable, "live-example-site", lambda level, line: session._provider_line(level, line), protocol,
    )
    public_url = ""
    local_port = 0
    root_bytes = b""
    try:
        with tempfile.TemporaryDirectory(prefix="1clickhost-live-example-") as temporary:
            cloudflare_module.DATA_DIR = Path(temporary) / "cloudflared-data"
            session.server = server
            local_port = server.start(timeout=12, cancelled=cancelled)
            session.local_url = f"http://127.0.0.1:{local_port}"
            if not APP.SiteSession._probe(
                session.local_url, server.health_session_id, timeout=4,
                expected_body=server.health_body, probe_token=server.probe_token,
            ):
                raise RuntimeError("The local example_site health endpoint failed before tunnel start.")
            session.provider = provider

            def output_callback(level: str, line: str) -> None:
                diagnostics.append(f"[{level}] {line}")
                if "registered tunnel connection" in line.casefold() and not registered_at:
                    registered_at.append(time.monotonic())
                session._provider_line(level, line)
                print(f"CLOUDFLARED {level}: {line}", flush=True)

            provider.output_callback = output_callback
            public_url = provider.start(session.local_url, timeout=60, cancelled=cancelled)
            session.public_url = public_url
            address_at = time.monotonic()
            session.store.update(session.site_id, status="VERIFYING", public_url=public_url)
            print(f"URL received at +{address_at - start_clock:.2f}s (UNVERIFIED): {public_url}", flush=True)
            print(f"Selected transport: {protocol}; urllib proxy selection: {APP.urllib_proxy_summary(public_url)}", flush=True)

            before_registered = not provider._edge_connected.is_set()
            if before_registered:
                print("Experiment: testing the public index immediately, before Edge registration.", flush=True)
                try:
                    early_status, early_headers, early_body = APP.bounded_https_get(
                        public_url + "/", 5, index_probe_limit,
                    )
                    print(
                        f"EARLY urllib index: HTTP {early_status}, bytes={len(early_body)}, "
                        f"server={early_headers.get('Server', 'unknown')}; registered={provider._edge_connected.is_set()}",
                        flush=True,
                    )
                except APP.HealthRequestError as exc:
                    print(
                        f"EARLY urllib index: {exc.category} ({exc.exception_type}): {exc.detail}; "
                        f"registered={provider._edge_connected.is_set()}", flush=True,
                    )
            else:
                print("Edge registration was already present when cloudflared returned the URL; no pre-registration probe was possible.", flush=True)

            remaining = 120
            connected, connection_detail = provider.wait_for_connection(remaining, cancelled)
            if not connected:
                recent = "\n".join(diagnostics[-25:])
                raise RuntimeError(f"Cloudflared Edge registration failed: {connection_detail}\n{recent}")
            registration_delay = registered_at[0] - start_clock if registered_at else time.monotonic() - start_clock
            print(f"Edge registration: +{registration_delay:.2f}s; negotiated protocol={provider.connection_protocol or 'unknown'}", flush=True)

            visitor_count_before_health = server.stats()["visitor_requests"]
            verify_started = time.monotonic()
            verified, reason, _retry_after = session._verify_public_until(120)
            verify_duration = time.monotonic() - verify_started
            print(
                f"1ClickHost SiteSession Health Check: {'PASS' if verified else 'FAIL'} "
                f"after {verify_duration:.2f}s — {reason}", flush=True,
            )
            if not verified:
                result_failures.append(f"1ClickHost SiteSession health check failed: {reason}")
            if server.stats()["visitor_requests"] != visitor_count_before_health:
                result_failures.append("The application's health verification changed the visitor request counter.")
            for record in logs.records:
                if record["source"] == "Health Check":
                    print(f"APP HEALTH LOG [{record['level']}]: {record['message']}", flush=True)

            root_path = index_path
            root_bytes = root_path.read_bytes()
            expected_hash = hashlib.sha256(root_bytes).hexdigest()
            with tempfile.TemporaryDirectory(prefix="1clickhost-live-probes-") as probe_temp:
                root_file = Path(probe_temp) / "curl-index.bin"
                health_file = Path(probe_temp) / "curl-health.bin"
                curl_status, _stdout, curl_error, curl_index_attempts = curl_get_with_dns_retry(
                    public_url + "/", root_file,
                )
                curl_hash = hashlib.sha256(root_file.read_bytes()).hexdigest() if root_file.exists() else ""
                print(f"curl.exe index: HTTP {curl_status}; index_sha256_matches={curl_hash == expected_hash}; attempts={curl_index_attempts}; {curl_error or 'no transport error'}", flush=True)
                if curl_status != 200 or curl_hash != expected_hash:
                    result_failures.append(f"curl.exe index failed: HTTP {curl_status}; {curl_error or 'index fingerprint mismatch'}")

                try:
                    urllib_status, _headers, urllib_body = APP.bounded_https_get(
                        public_url + "/?__client_probe=urllib", 12, index_probe_limit,
                    )
                    print(
                        f"Python urllib index: HTTP {urllib_status}; bytes={len(urllib_body)}; "
                        f"index_sha256_matches={hashlib.sha256(urllib_body).hexdigest() == expected_hash}", flush=True,
                    )
                except APP.HealthRequestError as exc:
                    urllib_status, urllib_body = 0, b""
                    print(f"Python urllib index: {exc.category} ({exc.exception_type}): {exc.detail}", flush=True)
                if urllib_status != 200 or urllib_body != root_bytes:
                    result_failures.append(f"Python urllib index failed: HTTP {urllib_status}")

                edge = edge_executable()
                if edge:
                    edge_result = subprocess.run(
                        [
                            str(edge), "--headless=new", "--disable-gpu", "--no-first-run",
                            f"--user-data-dir={Path(probe_temp) / 'edge-profile'}", "--dump-dom", public_url + "/",
                        ],
                        capture_output=True, text=True, timeout=25, check=False,
                    )
                    browser_ok = edge_result.returncode == 0 and "Your website is online!" in edge_result.stdout
                    print(
                        f"Microsoft Edge headless: {'PASS' if browser_ok else 'FAIL'}; "
                        f"title_present={'Your website is online!' in edge_result.stdout}; "
                        f"exit={edge_result.returncode}; "
                        f"stderr={APP.redact_diagnostic_text(edge_result.stderr[-300:]) or 'none'}", flush=True,
                    )
                    if not browser_ok:
                        result_failures.append("Microsoft Edge could not render the example_site title.")
                else:
                    print("Microsoft Edge headless: SKIP (browser executable not found).", flush=True)

                health_url = (
                    public_url + "/.1clickhost-health/" + urllib.parse.quote(server.health_session_id, safe="")
                    + "?client_probe=1"
                )
                health_header = f"{APP.PROBE_HEADER}: {server.probe_token}"
                curl_health_status, _stdout, curl_health_error, curl_health_attempts = curl_get_with_dns_retry(
                    health_url, health_file, health_header,
                )
                curl_health_ok = health_file.exists() and health_file.read_bytes() == server.health_body
                print(f"curl.exe unique health: HTTP {curl_health_status}; body_matches={curl_health_ok}; attempts={curl_health_attempts}; {curl_health_error or 'no transport error'}", flush=True)
                if curl_health_status != 200 or not curl_health_ok:
                    result_failures.append(f"curl.exe unique health failed: HTTP {curl_health_status}; {curl_health_error or 'body mismatch'}")

                try:
                    urllib_health_status, urllib_health_headers, urllib_health_body = APP.bounded_https_get(
                        health_url, 12, APP.MAX_PUBLIC_HEALTH_BODY, {APP.PROBE_HEADER: server.probe_token},
                    )
                    cache_control = str(urllib_health_headers.get("Cache-Control", "")).casefold()
                    no_store_ok = (
                        "no-store" in cache_control
                        and str(urllib_health_headers.get("Pragma", "")).casefold() == "no-cache"
                        and str(urllib_health_headers.get("Expires", "")) == "0"
                    )
                    print(
                        f"Python urllib unique health: HTTP {urllib_health_status}; "
                        f"body_matches={urllib_health_body == server.health_body}; no_store={no_store_ok}", flush=True,
                    )
                except APP.HealthRequestError as exc:
                    urllib_health_status, urllib_health_headers, urllib_health_body = 0, {}, b""
                    no_store_ok = False
                    print(f"Python urllib unique health: {exc.category} ({exc.exception_type}): {exc.detail}", flush=True)
                if urllib_health_status != 200 or urllib_health_body != server.health_body or not no_store_ok:
                    result_failures.append(f"Python urllib unique health failed: HTTP {urllib_health_status}")

            print("BROWSER_CHECK_URL=" + public_url, flush=True)
            print("The tunnel is still active. After checking the page in a browser, press Enter here to stop it.", flush=True)
            sys.stdin.readline()
    finally:
        cancelled.set()
        try:
            provider.stop()
        except Exception as exc:
            cleanup_errors.append(f"Cloudflared stop: {type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))}")
        try:
            server.stop()
        except Exception as exc:
            cleanup_errors.append(f"Local server stop: {type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))}")
        cloudflare_module.DATA_DIR = previous_data_dir
        if provider.alive():
            cleanup_errors.append("Cloudflared remained active after cleanup.")
        if local_port:
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                probe.bind(("127.0.0.1", local_port))
            except OSError as exc:
                cleanup_errors.append(f"Local port {local_port} remained bound: {exc}")
            finally:
                probe.close()
        if public_url:
            health_url = public_url + "/.1clickhost-health/" + server.health_session_id + "?after_stop=1"
            try:
                status, _headers, body = APP.bounded_https_get(
                    health_url, 8, APP.MAX_PUBLIC_HEALTH_BODY,
                    {APP.PROBE_HEADER: server.probe_token},
                )
                if status == 200 and body == server.health_body:
                    cleanup_errors.append("The stopped session health body remained reachable through the public route.")
                else:
                    print(f"After stop: unique health endpoint returned HTTP {status}.", flush=True)
            except Exception as exc:
                print(f"After stop: endpoint unavailable ({type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))}).", flush=True)
        if cleanup_errors:
            raise RuntimeError("Cleanup verification failed: " + " | ".join(cleanup_errors))
    print("PASS: cloudflared stopped and local port was released.", flush=True)
    if result_failures:
        for failure in result_failures:
            print("FAIL: " + failure, flush=True)
        raise RuntimeError("The controlled live public test did not pass all client checks.")
    print("PASS: registered Edge, example_site index, unique health endpoint, curl.exe, urllib, app health check, and cleanup.", flush=True)


if __name__ == "__main__":
    run()
