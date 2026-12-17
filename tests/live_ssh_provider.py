"""One-provider-at-a-time live SSH tunnel check using only example_site.

This explicitly creates a temporary public URL. Use only a provider named by
--provider; cleanup always terminates that provider and the local web server.
"""

import argparse
import hashlib
import importlib.util
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
import oneclickhost.paths as paths_module
import oneclickhost.providers.ssh_base as ssh_base_module
import oneclickhost.security.host_keys as host_keys_module


from oneclickhost import compat as APP


class MemoryStore:
    def __init__(self, site_id: str, provider_id: str) -> None:
        self.site = {
            "id": site_id, "name": "example_site", "path": str(APP.EXAMPLE_DIR),
            "provider": provider_id, "status": "CONNECTING", "public_url": "",
        }

    def get(self, site_id: str):
        return self.site.copy() if site_id == self.site["id"] else None

    def update(self, site_id: str, **values):
        if site_id != self.site["id"]:
            return None
        self.site.update(values)
        return self.site.copy()


class MemorySettings:
    def get(self, key, default=None):
        values = {"language": "en", "public_check_timeout": 120}
        return values.get(key, default)


class MemoryLogs:
    def __init__(self):
        self.records = []

    def add(self, level, site, source, message):
        record = {"level": level, "site": site, "source": source, "message": message}
        self.records.append(record)
        return record


def curl(url: str, output: Path, headers: dict[str, str]) -> tuple[int, str]:
    command = ["curl.exe", "--silent", "--show-error", "--max-time", "15", "--output", str(output), "--write-out", "%{http_code}"]
    for name, value in headers.items():
        command.extend(("--header", f"{name}: {value}"))
    command.append(url)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)
        status = int(result.stdout.strip()[-3:]) if result.stdout.strip()[-3:].isdigit() else 0
        error = APP.redact_diagnostic_text(result.stderr.strip())[:400]
        return status, error
    except (OSError, subprocess.SubprocessError) as exc:
        return 0, f"{type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))}"


def local_port_available(port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def edge_executable() -> Path | None:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def run(provider_id: str, force_tty: bool = False, serveo_port: int | None = None) -> None:
    test_started_at = time.monotonic()
    if provider_id not in APP.SSH_PROVIDER_CLASSES:
        raise ValueError(f"Unknown SSH provider id: {provider_id}")
    if not APP.EXAMPLE_DIR.is_dir():
        raise FileNotFoundError("example_site is missing")
    ssh_status = APP.OpenSSHClientManager.check(refresh=True)
    if not ssh_status.available:
        raise RuntimeError(ssh_status.reason)

    original_paths = (
        paths_module.DATA_DIR, host_keys_module.DATA_DIR, host_keys_module.SSH_DATA_DIR,
        host_keys_module.SSH_CONFIG_PATH, host_keys_module.SSH_KNOWN_HOSTS_PATH,
        ssh_base_module.DATA_DIR, ssh_base_module.SSH_DATA_DIR, ssh_base_module.SSH_CONFIG_PATH,
    )
    cancelled = threading.Event()
    logs = MemoryLogs()
    store = MemoryStore("live-example", provider_id)
    session = APP.SiteSession(
        "live-example", store, MemorySettings(), logs, lambda _event: None,
    )
    def provider_output(level: str, line: str) -> None:
        if provider_id in ("localhost_run", "serveo"):
            lowered = line.casefold()
            if any(marker in lowered for marker in ("tunnel", "url", "forward", "warning", "error", "https://", "channel")):
                safe_line = APP.redact_diagnostic_text(line)
                safe_line = re.sub(r"https?://[^\s\"']+", "[url-redacted]", safe_line)
                safe_line = re.sub(r"(?<!\d)(?:\d{1,3}-){3}\d{1,3}(?=\.)", "[ip-redacted]", safe_line)
                print(f"Provider diagnostic [{level}]: {safe_line[:450]}", flush=True)
        session._provider_line(level, line)

    provider = APP.SSH_PROVIDER_CLASSES[provider_id]("live-example", provider_output)
    provider.diagnostic = True
    if provider_id == "serveo" and serveo_port:
        provider.metadata = dict(provider.metadata)
        provider.metadata["ports"] = (int(serveo_port),)
    # Keep one controlled attempt verbose so an early provider disconnect is
    # distinguishable from DNS, host-key, authentication, and forwarding errors.
    original_arguments = provider._arguments
    def diagnostic_arguments(local_port: int, ssh_port: int | None = None) -> list[str]:
        arguments = original_arguments(local_port, ssh_port)
        if force_tty and "-T" in arguments:
            arguments[arguments.index("-T")] = "-tt"
        return arguments
    provider._arguments = diagnostic_arguments
    server = APP.StaticWebServer("live-example", APP.EXAMPLE_DIR, 8080, True)
    failures: list[str] = []
    public_url = ""
    local_port = 0
    index_name = "index.html" if (APP.EXAMPLE_DIR / "index.html").is_file() else "index.htm"
    expected_index = (APP.EXAMPLE_DIR / index_name).read_bytes()
    try:
        with tempfile.TemporaryDirectory(prefix="1clickhost-live-ssh-") as temporary:
            SSH_DIR = Path(temporary) / "ssh-data"
            paths_module.DATA_DIR = Path(temporary)
            host_keys_module.DATA_DIR = Path(temporary)
            host_keys_module.SSH_DATA_DIR = SSH_DIR
            host_keys_module.SSH_CONFIG_PATH = SSH_DIR / "config"
            host_keys_module.SSH_KNOWN_HOSTS_PATH = SSH_DIR / "known_hosts"
            ssh_base_module.DATA_DIR = Path(temporary)
            ssh_base_module.SSH_DATA_DIR = SSH_DIR
            ssh_base_module.SSH_CONFIG_PATH = SSH_DIR / "config"
            local_port = server.start(timeout=12, cancelled=cancelled)
            session.server = server
            session.local_url = f"http://127.0.0.1:{local_port}"
            session.provider = provider
            provider.set_exit_callback(session._on_provider_exit)
            print(f"Provider: {APP.PROVIDER_LABELS[provider_id]}")
            print(f"OpenSSH: {ssh_status.version}")
            target_port = serveo_port or provider.metadata["port"]
            print(f"SSH target: {APP.PROVIDER_METADATA[provider_id]['host']}:{target_port}")
            try:
                url_started_at = time.monotonic()
                public_url = provider.start(session.local_url, 90, cancelled)
            except Exception:
                for line in provider._output_tail:
                    safe_line = re.sub(r"https?://[^\s\"']+", "[url-redacted]", line)
                    safe_line = re.sub(r"(?<!\d)(?:\d{1,3}-){3}\d{1,3}(?=\.)", "[ip-redacted]", safe_line)
                    print(f"SSH output (sanitized): {safe_line}")
                raise
            session.public_url = public_url
            store.update("live-example", status="VERIFYING", public_url=public_url)
            print("Public URL received: yes (UNVERIFIED; not printed)")
            print(f"Time to public URL: {time.monotonic() - url_started_at:.2f}s")
            print(f"Transport: {provider.get_transport_name()}")
            print(f"TLS proxy route: {APP.urllib_proxy_summary(public_url)}")

            verify_started_at = time.monotonic()
            verified, reason, retry_after = session._verify_public_until(120)
            print(f"1ClickHost unique HTTPS Health Check + root HEAD: {'PASS' if verified else 'FAIL'}; {reason[:260]}")
            print(f"Time to Health Check result: {time.monotonic() - verify_started_at:.2f}s")
            if retry_after:
                print(f"Retry-After received: {retry_after:.0f} seconds")
            if not verified:
                failures.append(f"Application public verification failed: {reason}")

            health_url = public_url.rstrip("/") + "/.1clickhost-health/" + urllib.parse.quote(server.health_session_id, safe="") + "?live=1"
            health_headers = {**provider.get_health_probe_headers(), APP.PROBE_HEADER: server.probe_token}
            try:
                status, _headers, body = APP.bounded_https_get(
                    health_url, 12, APP.MAX_PUBLIC_HEALTH_BODY, health_headers,
                )
                health_ok = status == 200 and body == server.health_body
            except APP.HealthRequestError as exc:
                status, health_ok = 0, False
                print(f"urllib health detail: {exc.category} ({exc.exception_type}): {exc.detail}")
            print(f"Python urllib unique endpoint: {'PASS' if health_ok else 'FAIL'}; HTTP {status}; exact session response={'yes' if health_ok else 'no'}")
            if not health_ok:
                failures.append(f"urllib unique endpoint returned HTTP {status} or unexpected content")

            with tempfile.TemporaryDirectory(prefix="1clickhost-live-ssh-probes-") as probe_temp:
                root_file = Path(probe_temp) / "root.bin"
                root_headers = {**provider.get_health_probe_headers(), "User-Agent": f"{APP.APP_NAME}/{APP.APP_USER_AGENT_VERSION}"}
                curl_status, curl_error = curl(public_url.rstrip("/") + "/", root_file, root_headers)
                curl_bytes = root_file.read_bytes() if root_file.exists() else b""
                root_ok = curl_status == 200 and hashlib.sha256(curl_bytes).digest() == hashlib.sha256(expected_index).digest()
                print(f"curl.exe public root: {'PASS' if root_ok else 'FAIL'}; HTTP {curl_status}; expected index content={'yes' if root_ok else 'no'}; {curl_error or 'no transport error'}")
                if not root_ok:
                    failures.append(f"curl.exe root check failed with HTTP {curl_status}")

                try:
                    urllib_status, _headers, urllib_root = APP.bounded_https_get(
                        public_url.rstrip("/") + "/?live_probe=urllib", 12, len(expected_index) + 1,
                        root_headers,
                    )
                    urllib_root_ok = urllib_status == 200 and urllib_root == expected_index
                except APP.HealthRequestError as exc:
                    urllib_status, urllib_root_ok = 0, False
                    print(f"urllib root detail: {exc.category} ({exc.exception_type}): {exc.detail}")
                print(f"Python urllib public root: {'PASS' if urllib_root_ok else 'FAIL'}; HTTP {urllib_status}; expected index content={'yes' if urllib_root_ok else 'no'}")
                if not urllib_root_ok:
                    failures.append(f"urllib root check failed with HTTP {urllib_status}")

            edge = edge_executable()
            if edge:
                with tempfile.TemporaryDirectory(prefix="1clickhost-live-edge-") as browser_temp:
                    try:
                        browser = subprocess.run(
                            [
                                str(edge), "--headless=new", "--disable-gpu", "--disable-extensions",
                                f"--user-data-dir={Path(browser_temp) / 'profile'}", "--dump-dom",
                                public_url.rstrip("/") + "/",
                            ],
                            capture_output=True, text=True, timeout=30, check=False,
                        )
                        browser_dom = APP.redact_diagnostic_text(browser.stdout[-20000:]).casefold()
                        title_match = re.search(r"<title[^>]*>(.*?)</title>", browser_dom, re.DOTALL)
                        browser_title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else "(no title)"
                        site_visible = (
                            "your website is online!" in browser_dom
                            and "say hello" in browser_dom
                        )
                        warning_visible = any(
                            phrase in browser_dom for phrase in (
                                "continue to site", "screening", "browser warning", "runs on someone's computer",
                                "site is being served through a tunnel", "phishing", "hosted on a personal computer",
                            "caution - you are about to visit", "served for free through pinggy.io",
                            )
                        )
                        if not site_visible and any(name in browser_dom for name in (
                            provider_id.replace("_", "."), APP.PROVIDER_LABELS[provider_id].casefold(),
                        )) and any(word in browser_dom for word in ("continue", "warning", "screen")):
                            warning_visible = True
                        if site_visible:
                            browser_result = "site content rendered"
                        elif warning_visible:
                            browser_result = "provider interstitial shown (expected for this free mode)"
                        else:
                            browser_result = "neither site nor a recognized provider interstitial was detected"
                        print(
                            f"Microsoft Edge headless root: {browser_result}; title={browser_title[:100]!r}; "
                            f"exit={browser.returncode}; diagnostic={APP.redact_diagnostic_text(browser.stderr[-400:]) or 'none'}"
                        )
                        if not site_visible and not warning_visible:
                            failures.append("Browser did not render the example site or an identifiable provider warning page")
                    except (OSError, subprocess.SubprocessError) as exc:
                        print(f"Microsoft Edge headless root: unavailable ({type(exc).__name__}: {APP.redact_diagnostic_text(str(exc))})")
            else:
                print("Microsoft Edge headless root: not run; Edge executable was not found.")
            print(f"Local visitor request count: {server.count()}")
            if server.count() < 1:
                failures.append("No public root request reached example_site")
    finally:
        cancelled.set()
        try:
            provider.stop()
        finally:
            server.block_requests()
            server.stop()
            (paths_module.DATA_DIR, host_keys_module.DATA_DIR, host_keys_module.SSH_DATA_DIR,
             host_keys_module.SSH_CONFIG_PATH, host_keys_module.SSH_KNOWN_HOSTS_PATH,
             ssh_base_module.DATA_DIR, ssh_base_module.SSH_DATA_DIR,
             ssh_base_module.SSH_CONFIG_PATH) = original_paths
    print(f"SSH process stopped: {not provider.alive()}")
    released = local_port_available(local_port)
    print(f"Local port released: {released}")
    post_stop_health_served = False
    post_stop_root_served = False
    if public_url:
        health_url = public_url.rstrip("/") + "/.1clickhost-health/" + urllib.parse.quote(server.health_session_id, safe="") + "?after_stop=1"
        try:
            health_status, _headers, health_body = APP.bounded_https_get(
                health_url, 8, APP.MAX_PUBLIC_HEALTH_BODY,
                {**provider.get_health_probe_headers(), APP.PROBE_HEADER: server.probe_token},
            )
            post_stop_health_served = health_status == 200 and health_body == server.health_body
        except APP.HealthRequestError:
            pass
        try:
            root_status, _headers, root_body = APP.bounded_https_get(
                public_url.rstrip("/") + "/?after_stop=1", 8, len(expected_index) + 1,
                {**provider.get_health_probe_headers(), "User-Agent": f"{APP.APP_NAME}/{APP.APP_USER_AGENT_VERSION}"},
            )
            post_stop_root_served = root_status == 200 and hashlib.sha256(root_body).digest() == hashlib.sha256(expected_index).digest()
        except APP.HealthRequestError:
            pass
    print(
        "Post-STOP still serves this session: "
        f"health_body={post_stop_health_served}; example_site_root={post_stop_root_served}"
    )
    print(f"Total controlled test duration: {time.monotonic() - test_started_at:.2f}s")
    if provider.alive():
        failures.append("Managed SSH process remained active after Stop")
    if not released:
        failures.append("Local server port remained occupied after Stop")
    if post_stop_health_served or post_stop_root_served:
        failures.append("The public tunnel still serves this session after Stop")
    if failures:
        raise RuntimeError("\n".join(failures))
    print("PASS: live SSH tunnel and cleanup checks completed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", required=True, choices=APP.SSH_PROVIDER_IDS)
    parser.add_argument("--serveo-port", type=int, choices=(22, 443), help="limit a Serveo live test to one documented SSH port")
    parser.add_argument("--force-tty", action="store_true", help="diagnostic only; tests whether the provider requires a PTY")
    args = parser.parse_args()
    run(args.provider, args.force_tty, args.serveo_port)


if __name__ == "__main__":
    main()
