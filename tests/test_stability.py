import ctypes
import email.utils
import hashlib
import importlib.util
import io
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import oneclickhost.core.site_session as site_session_module
import oneclickhost.storage.log_manager as log_manager_module


from oneclickhost import compat as APP


class PublicHealthCheckTests(unittest.TestCase):
    BASE_URL = "https://blue-forest.trycloudflare.com"
    SESSION_ID = "random-session-id-for-test"
    HEALTH_BODY = b"only-this-session"
    INDEX = b"<html><body>correct index</body></html>"
    INDEX_HASH = hashlib.sha256(INDEX).hexdigest()

    def check(self, responses):
        with mock.patch.object(site_session_module, "bounded_https_get", side_effect=responses) as fetch:
            result = APP.SiteSession._public_health_check(
                self.BASE_URL, self.SESSION_ID, self.HEALTH_BODY, self.INDEX_HASH,
            )
        return result, fetch

    def test_public_health_checks_session_and_lite_root_route(self):
        result, fetch = self.check([
            (200, {}, self.HEALTH_BODY),
            (200, {}, self.INDEX),
        ])
        self.assertTrue(result[0])
        self.assertEqual(fetch.call_count, 2)
        self.assertIn("/.1clickhost-health/", fetch.call_args_list[0].args[0])

    def test_wrong_health_body_and_missing_public_root_are_rejected(self):
        wrong_session, _ = self.check([(200, {}, b"another session")])
        self.assertFalse(wrong_session[0])
        missing_root, _ = self.check([(200, {}, self.HEALTH_BODY), (404, {}, b"")])
        self.assertFalse(missing_root[0])

    def test_http_errors_redirects_and_rate_limit_are_rejected(self):
        for status in (302, 404, 429, 502, 503):
            with self.subTest(status=status):
                result, _ = self.check([(status, {"Retry-After": "7"}, b"error page")])
                self.assertFalse(result[0])
                if status in (429, 503):
                    self.assertEqual(result[1], 7.0)

    def test_retry_after_seconds_and_http_dates_are_parsed_without_shortening(self):
        for value in ("5", "60", "120", "300", "3600"):
            with self.subTest(value=value):
                self.assertEqual(APP.parse_retry_after(value), float(value))
        now = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)
        future = email.utils.format_datetime(datetime(2026, 11, 29, 18, 5, tzinfo=timezone.utc), usegmt=True)
        past = email.utils.format_datetime(datetime(2026, 11, 29, 17, 59, tzinfo=timezone.utc), usegmt=True)
        self.assertEqual(APP.parse_retry_after(future, now), 300.0)
        self.assertEqual(APP.parse_retry_after(past, now), 0.0)
        for value in (None, "", "nonsense", "-5", "  "):
            with self.subTest(value=value):
                self.assertIsNone(APP.parse_retry_after(value, now))

    def test_public_health_requests_send_private_probe_header_and_cache_buster(self):
        with mock.patch.object(site_session_module, "bounded_https_get", side_effect=[
            (200, {}, self.HEALTH_BODY), (200, {}, self.INDEX),
        ]) as fetch:
            result = APP.SiteSession._public_health_check(
                self.BASE_URL, self.SESSION_ID, self.HEALTH_BODY, self.INDEX_HASH,
                probe_token="private-test-token",
            )
        self.assertTrue(result[0])
        for call in fetch.call_args_list:
            url, _timeout, _limit, headers = call.args
            self.assertIn("probe=", url)
            self.assertEqual(headers[APP.PROBE_HEADER], "private-test-token")
        self.assertEqual(fetch.call_args_list[1].kwargs.get("method"), "HEAD")

    def test_dns_timeout_and_tls_failures_are_rejected(self):
        for error in (
            urllib.error.URLError("DNS failure"),
            TimeoutError("connection timeout"),
            ssl.SSLError("invalid certificate"),
        ):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(site_session_module, "bounded_https_get", side_effect=error):
                    result = APP.SiteSession._public_health_check(
                        self.BASE_URL, self.SESSION_ID, self.HEALTH_BODY, self.INDEX_HASH,
                    )
                self.assertFalse(result[0])

    def test_health_check_preserves_network_failure_categories_and_causes(self):
        errors = (
            (urllib.error.URLError(socket.gaierror("getaddrinfo failed")), "DNS error"),
            (ssl.SSLError("certificate verify failed"), "TLS error"),
            (TimeoutError("connect timed out"), "Connection timeout"),
            (urllib.error.URLError(TimeoutError("wrapped connect timeout")), "Connection timeout"),
            (urllib.error.URLError(ConnectionRefusedError("connection refused")), "Connection refused"),
            (urllib.error.URLError("Tunnel connection failed: 407 Proxy Authentication Required"), "Proxy error"),
        )
        for error, category in errors:
            with self.subTest(category=category):
                with mock.patch.object(APP.urllib.request, "build_opener") as build_opener:
                    build_opener.return_value.open.side_effect = error
                    with self.assertRaises(APP.HealthRequestError) as raised:
                        APP.bounded_https_get(self.BASE_URL, 1, 1024)
                self.assertEqual(raised.exception.category, category)
                root = error.reason if isinstance(error, urllib.error.URLError) and isinstance(error.reason, BaseException) else error
                self.assertIn(type(root).__name__, str(raised.exception))

    def test_response_read_timeout_is_distinguished_from_connection_timeout(self):
        class StalledResponse:
            status = 200
            headers = {}
            fp = None

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _amount):
                raise socket.timeout("response stalled")

        with mock.patch.object(APP.urllib.request, "build_opener") as build_opener:
            build_opener.return_value.open.return_value = StalledResponse()
            with self.assertRaises(APP.HealthRequestError) as raised:
                APP.bounded_https_get(self.BASE_URL, 1, 1024)
        self.assertEqual(raised.exception.category, "Read timeout")
        self.assertEqual(raised.exception.phase, "response read")

    def test_http_status_and_wrong_health_content_are_reported_separately(self):
        status, _ = self.check([(407, {}, b"proxy")])
        self.assertIn("Proxy error", status[2])
        content, _ = self.check([(200, {}, b"wrong")])
        self.assertIn("content mismatch", content[2])
        self.assertIn("sha256=", content[2])

    def test_cloudflare_status_detection_does_not_match_incidental_numbers(self):
        for text in ("site UUID ends in 429", "local port 42900", "checksum 8c429a"):
            self.assertFalse(APP.is_cloudflare_rate_limit_signal(text), text)
        for text in (
            "HTTP status 429", "HTTP 429", "status_code=429",
            "Too Many Requests", "rate limit exceeded", "request rate limited",
        ):
            self.assertTrue(APP.is_cloudflare_rate_limit_signal(text), text)
        self.assertFalse(APP.is_http_status("Cloudflared process code 429", 429))
        self.assertTrue(APP.is_transient_public_route_failure("HTTP 530"))

    def test_diagnostic_mode_is_read_live_and_rate_limit_state_is_not_filtered(self):
        class FakeStore:
            def get(self, _site_id):
                return {"id": "site", "name": "demo", "status": "VERIFYING"}

            def update(self, _site_id, **_values):
                return None

        class FakeSettings:
            mode = "normal"

            def get(self, key, default=None):
                return self.mode if key == "logging_mode" else default

        class CapturingLogs:
            def __init__(self):
                self.records = []

            def add(self, level, _site, source, message):
                record = {"level": level, "source": source, "message": message}
                self.records.append(record)
                return record

        settings = FakeSettings()
        logs = CapturingLogs()
        session = APP.SiteSession("site", FakeStore(), settings, logs, lambda _event: None)
        session._provider_line("INFO", "2026-11-30 INF Starting tunnel connection protocol=quic")
        self.assertEqual(logs.records, [])
        settings.mode = "diagnostic"
        session._provider_line("INFO", "2026-11-30 INF registered diagnostic line")
        self.assertEqual(len(logs.records), 1)
        settings.mode = "normal"
        session._provider_line("ERROR", "Cloudflared returned HTTP status 429")
        self.assertTrue(session._provider_rate_limited)
        self.assertEqual(len(logs.records), 2)

    def test_monitor_uses_configured_interval_and_only_the_session_endpoint(self):
        class FakeClock:
            value = 0.0

        class MonitoringEvent:
            def __init__(self, clock):
                self.clock = clock
                self.calls = 0
                self.stopped = False
                self.delays = []

            def is_set(self):
                return self.stopped

            def clear(self):
                # The event doubles as both the monitor wakeup and cancellation signal.
                # Keep the cancellation state latched between monitor iterations.
                return None

            def wait(self, delay):
                self.calls += 1
                self.delays.append(delay)
                self.clock.value += delay
                if self.calls > 1:
                    self.stopped = True
                    return True
                return False

        class FakeStore:
            def get(self, _site_id):
                return {"id": "site", "name": "demo", "status": "ONLINE"}

            def update(self, _site_id, **_values):
                return None

        class FakeSettings:
            def get(self, key, default=None):
                return 120 if key == "public_health_interval" else default

        class FakeLogs:
            def add(self, *_args):
                return {}

        clock = FakeClock()
        event = MonitoringEvent(clock)
        refresh_index = mock.Mock()
        server = SimpleNamespace(
            health_session_id="session", health_body=b"health", probe_token="probe",
            index_sha256="", refresh_index_fingerprint=refresh_index, count=lambda: 0,
        )
        provider = SimpleNamespace(
            alive=lambda: True, get_limits=lambda: {}, get_health_probe_headers=lambda: {},
        )
        session = APP.SiteSession("site", FakeStore(), FakeSettings(), FakeLogs(), lambda _event: None)
        session.stop_event = event
        session._monitor_wakeup = event
        session.server = server
        session.provider = provider
        session.public_url = self.BASE_URL
        with mock.patch.object(APP.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(APP.random, "uniform", return_value=0.0), \
             mock.patch.object(APP.SiteSession, "_public_health_check", return_value=(True, 0.0, "ok")) as check:
            result = session._monitor()
        self.assertEqual(result[0], "OFFLINE")
        self.assertEqual(event.delays, [120, 120])
        self.assertFalse(check.call_args.kwargs["verify_index"])
        refresh_index.assert_not_called()

    def test_public_check_allows_transient_dns_until_recovery_at_delayed_intervals(self):
        class FakeClock:
            value = 0.0

        class AdvancingEvent:
            def __init__(self, clock):
                self.clock = clock

            def is_set(self):
                return False

            def wait(self, delay):
                self.clock.value += max(0.0, float(delay))
                return False

        class FakeStore:
            def get(self, _site_id):
                return {"id": "site", "name": "demo", "status": "VERIFYING"}

            def update(self, _site_id, **_values):
                return None

        class FakeSettings:
            def get(self, _key, default=None):
                return default

        class CapturingLogs:
            def __init__(self):
                self.records = []

            def add(self, level, _site, _source, message):
                self.records.append((level, message))
                return {}

        for recovery_at in (2, 15, 64):
            with self.subTest(recovery_at=recovery_at):
                clock = FakeClock()
                logs = CapturingLogs()
                session = APP.SiteSession("site", FakeStore(), FakeSettings(), logs, lambda _event: None)
                session.stop_event = AdvancingEvent(clock)
                session.is_current = lambda: True
                session.public_url = self.BASE_URL
                session.server = SimpleNamespace(
                    health_session_id=self.SESSION_ID, health_body=self.HEALTH_BODY,
                    probe_token="probe", index_sha256="",
                )

                def delayed_check(*_args, **_kwargs):
                    if clock.value >= recovery_at:
                        return True, 0.0, "Public session health check passed."
                    return False, 0.0, "Health endpoint DNS error during connection/TLS setup (gaierror): getaddrinfo failed."

                with mock.patch.object(APP.time, "monotonic", side_effect=lambda: clock.value), \
                     mock.patch.object(APP.SiteSession, "_public_health_check", side_effect=delayed_check):
                    ok, _detail, _retry = session._verify_public_until(90)
                self.assertTrue(ok)
                self.assertGreaterEqual(clock.value, recovery_at)
                self.assertFalse(any(level == "ERROR" for level, _message in logs.records))

    def test_index_fingerprint_accepts_large_file_without_reading_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "index.html"
            with path.open("wb") as handle:
                handle.truncate(16 * 1024 * 1024)
            server = APP.StaticWebServer("large-index", root, 8080, True)
            digest, size = server.refresh_index_fingerprint()
            self.assertEqual(digest, "")
            self.assertEqual(size, 16 * 1024 * 1024)

    def test_urllib_opener_retains_system_proxy_handler(self):
        with mock.patch.object(APP.urllib.request, "getproxies", return_value={"https": "http://proxy.invalid:8080"}), \
             mock.patch.object(APP.urllib.request, "proxy_bypass", return_value=False):
            opener = APP.urllib.request.build_opener(APP.NoRedirectHandler())
            summary = APP.urllib_proxy_summary(self.BASE_URL)
        proxy_handlers = [handler for handler in opener.handlers if isinstance(handler, APP.urllib.request.ProxyHandler)]
        self.assertTrue(proxy_handlers)
        self.assertEqual(summary, "system https proxy configured")

    def test_connectivity_settings_default_and_validate_transport_and_timeout(self):
        manager = APP.SettingsManager.__new__(APP.SettingsManager)
        manager.values = APP.DEFAULT_SETTINGS.copy()
        self.assertEqual(manager.values["connect_timeout"], 90)
        self.assertEqual(manager.values["public_check_timeout"], 120)
        self.assertEqual(manager.values["public_health_interval"], 60)
        self.assertEqual(manager.values["logging_mode"], "normal")
        manager.values.update({"public_check_timeout": 91, "cloudflare_protocol": "http2"})
        manager._validate()
        self.assertEqual(manager.values["public_check_timeout"], 91)
        self.assertEqual(manager.values["cloudflare_protocol"], "http2")
        manager.values.update({"public_check_timeout": 999, "cloudflare_protocol": "unsupported"})
        manager._validate()
        self.assertEqual(manager.values["public_check_timeout"], 300)
        self.assertEqual(manager.values["cloudflare_protocol"], "auto")
        manager.values["connect_timeout"] = 999
        manager._validate()
        self.assertEqual(manager.values["connect_timeout"], 120)
        manager.values["public_health_interval"] = 91
        manager._validate()
        self.assertEqual(manager.values["public_health_interval"], 60)

    def test_ssh_address_timeout_retains_provider_specific_error(self):
        detail = "Pinggy did not provide a public HTTPS address within 90 seconds."
        self.assertEqual(APP.SiteSession._friendly_error(TimeoutError(detail)), detail)

    def test_provider_registration_event_is_parsed_with_protocol_and_preserved(self):
        records = []
        manager = APP.CloudflareTunnelManager(Path(sys.executable), "test", lambda level, line: records.append((level, line)))
        event = "2026-11-29T00:00:00Z INF Registered tunnel connection connIndex=0 location=fra protocol=quic"
        manager._output.put_nowait(event)
        manager._reader_done.set()
        manager._consume_output()
        self.assertTrue(manager._edge_connected.is_set())
        self.assertEqual(manager.connection_protocol, "quic")
        self.assertIn(("INFO", event), records)

    def test_edge_registration_state_survives_a_full_diagnostic_queue(self):
        manager = APP.CloudflareTunnelManager(Path(sys.executable), "test", lambda *_args: None)
        for index in range(APP.MAX_PROVIDER_DIAGNOSTICS):
            manager._output.put_nowait(f"queued diagnostic {index}")
        event = "INF Registered tunnel connection connIndex=0 protocol=http2"
        manager._read_output(SimpleNamespace(stdout=io.StringIO(event + "\n"), poll=lambda: None))
        self.assertTrue(manager._edge_connected.is_set())
        self.assertEqual(manager.connection_protocol, "http2")
        self.assertEqual(manager._output.qsize(), APP.MAX_PROVIDER_DIAGNOSTICS)
        self.assertEqual(manager._diagnostic_drops, 1)

    def test_public_health_waits_for_edge_registration_and_uses_full_timeout(self):
        class FakeStore:
            def get(self, _site_id):
                return {"id": "site", "name": "demo", "status": "VERIFYING"}

        class FakeSettings:
            def get(self, _key, default=None):
                return default

        class FakeLogs:
            def add(self, *_args):
                return {}

        class FakeProvider:
            connection_protocol = "quic"

            def __init__(self):
                self.timeout = None

            def wait_for_connection(self, timeout, _cancelled):
                self.timeout = timeout
                return False, "No 'Registered tunnel connection' event arrived within the timeout."

        session = APP.SiteSession("site", FakeStore(), FakeSettings(), FakeLogs(), lambda _event: None)
        session.server = SimpleNamespace(refresh_index_fingerprint=lambda: None)
        provider = FakeProvider()
        session.provider = provider
        with mock.patch.object(APP.SiteSession, "_public_health_check") as public_check:
            verified, detail, _retry = session._verify_public_until(45)
        self.assertFalse(verified)
        self.assertIn("Registered tunnel connection", detail)
        self.assertGreater(provider.timeout, 40)
        public_check.assert_not_called()

    def test_only_https_quick_tunnel_hosts_are_accepted(self):
        for url in (
            "http://blue-forest.trycloudflare.com",
            "https://api.trycloudflare.com",
            "https://blue-forest.trycloudflare.com.evil.example",
            "https://user@blue-forest.trycloudflare.com",
            "https://blue-forest.trycloudflare.com:8443",
            "https://blue-forest.trycloudflare.com/other-page",
        ):
            with self.subTest(url=url):
                with mock.patch.object(site_session_module, "bounded_https_get") as fetch:
                    result = APP.SiteSession._public_health_check(
                        url, self.SESSION_ID, self.HEALTH_BODY, self.INDEX_HASH,
                    )
                self.assertFalse(result[0])
                fetch.assert_not_called()

    def test_redirect_handler_does_not_follow_redirects(self):
        handler = APP.NoRedirectHandler()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example"))

    def test_cloudflare_api_endpoint_is_never_accepted_as_quick_tunnel_url(self):
        line = "WRN failed to request quick Tunnel: Post https://api.trycloudflare.com/tunnel"
        self.assertIsNone(APP.CloudflareTunnelManager.URL_PATTERN.search(line))
        self.assertIsNotNone(APP.CloudflareTunnelManager.URL_PATTERN.search(
            "INF Quick Tunnel available at https://blue-forest.trycloudflare.com"
        ))

    def test_health_user_agent_is_latin1_safe_with_marketing_version(self):
        class EmptyResponse(io.BytesIO):
            status = 200
            headers = {}

        captured = {}
        def open_request(request, **_kwargs):
            captured["user_agent"] = request.get_header("User-agent")
            return EmptyResponse(b"ok")

        with mock.patch.object(APP.urllib.request, "build_opener") as build_opener:
            build_opener.return_value.open.side_effect = open_request
            APP.bounded_https_get(self.BASE_URL, 1, 20)
        captured["user_agent"].encode("latin-1")
        self.assertIn(APP.APP_USER_AGENT_VERSION, captured["user_agent"])

    def test_https_reader_caps_response_bytes(self):
        class FakeResponse(io.BytesIO):
            status = 200
            headers = {"Content-Length": "20"}

        response = FakeResponse(b"x" * 20)
        fake_opener = SimpleNamespace(open=lambda *_args, **_kwargs: response)
        with mock.patch.object(APP.urllib.request, "build_opener", return_value=fake_opener):
            status, _headers, body = APP.bounded_https_get(self.BASE_URL, 1, 4)
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 5)

    def test_head_check_does_not_read_the_index_response_body(self):
        class HeadResponse:
            status = 200
            headers = {"Content-Length": str(64 * 1024 * 1024)}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, _amount):
                raise AssertionError("HEAD health validation must not read an index body.")

        fake_opener = SimpleNamespace(open=lambda *_args, **_kwargs: HeadResponse())
        with mock.patch.object(APP.urllib.request, "build_opener", return_value=fake_opener):
            status, headers, body = APP.bounded_https_get(
                self.BASE_URL + "/", 2, 0, method="HEAD",
            )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Length"), str(64 * 1024 * 1024))
        self.assertEqual(body, b"")

    def test_https_reader_applies_the_byte_limit_without_content_length(self):
        class FakeResponse(io.BytesIO):
            status = 200
            headers = {}

        response = FakeResponse(b"0123456789")
        fake_opener = SimpleNamespace(open=lambda *_args, **_kwargs: response)
        with mock.patch.object(APP.urllib.request, "build_opener", return_value=fake_opener):
            status, _headers, body = APP.bounded_https_get(self.BASE_URL, 1, 4)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"01234")


class BoundedStateAndLogsTests(unittest.TestCase):
    def test_ui_event_queue_stays_bounded_and_prefers_state_over_metrics(self):
        event_queue = APP.BoundedEventQueue(3)
        for index in range(3):
            event_queue.put({"kind": "metrics", "site_id": str(index)})
        event_queue.put({"kind": "site", "site_id": "important", "site": {"status": "ONLINE"}})
        self.assertLessEqual(event_queue.qsize(), 3)
        retained = [event_queue.get_nowait() for _ in range(event_queue.qsize())]
        self.assertTrue(any(item.get("site_id") == "important" for item in retained))
        self.assertGreater(event_queue.dropped, 0)

    def test_session_rejects_invalid_state_transitions_and_late_online(self):
        class FakeStore:
            def __init__(self):
                self.site = {"id": "site", "name": "demo", "status": "OFFLINE"}

            def get(self, site_id):
                return self.site.copy() if site_id == "site" else None

            def update(self, site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeLogs:
            def add(self, level, site, source, message):
                return {"level": level, "site": site, "source": source, "message": message}

        store = FakeStore()
        session = APP.SiteSession("site", store, None, FakeLogs(), lambda _event: None)
        session.emit("INFO", "test", "invalid", status="ONLINE", public_url="https://bad")
        self.assertEqual(store.site["status"], "OFFLINE")
        session.emit("INFO", "test", "start", status="STARTING")
        session.emit("INFO", "test", "server", status="CONNECTING")
        session.emit("INFO", "test", "verify", status="VERIFYING")
        session.stop_event.set()
        session.emit("INFO", "test", "late success", status="ONLINE", public_url="https://late")
        self.assertEqual(store.site["status"], "VERIFYING")
        self.assertNotIn("public_url", store.site)

    def test_reconnection_uses_reconnecting_verifying_online_transitions(self):
        class FakeStore:
            def __init__(self):
                self.site = {"id": "site", "name": "demo", "status": "OFFLINE"}

            def get(self, site_id):
                return self.site.copy() if site_id == "site" else None

            def update(self, site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeLogs:
            def add(self, level, site, source, message):
                return {"level": level, "site": site, "source": source, "message": message}

        store = FakeStore()
        session = APP.SiteSession("site", store, None, FakeLogs(), lambda _event: None)
        for status in ("STARTING", "CONNECTING", "VERIFYING", "ONLINE", "RECONNECTING"):
            session.emit("INFO", "test", status, status=status)
        session.emit("INFO", "test", "invalid direct recovery", status="ONLINE")
        self.assertEqual(store.site["status"], "RECONNECTING")
        session.emit("INFO", "test", "verifying recovered route", status="VERIFYING")
        session.emit("OK", "test", "recovered", status="ONLINE")
        self.assertEqual(store.site["status"], "ONLINE")


class RetryWaitTests(unittest.TestCase):
    def test_wait_uses_full_provider_delay_and_remains_cancellable(self):
        class FakeStore:
            def __init__(self):
                self.site = {"id": "site", "name": "demo", "status": "VERIFYING", "retry_after_until": ""}

            def get(self, _site_id):
                return self.site.copy()

            def update(self, _site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeSettings:
            def get(self, _key, default=None):
                return default

        class FakeLogs:
            def add(self, level, site, source, message):
                return {"level": level, "site": site, "source": source, "message": message}

        class RecordingEvent:
            def __init__(self):
                self.waits = []

            def is_set(self):
                return False

            def wait(self, delay):
                self.waits.append(delay)
                return False

        store = FakeStore()
        session = APP.SiteSession("site", store, FakeSettings(), FakeLogs(), lambda _event: None)
        recording_event = RecordingEvent()
        session.stop_event = recording_event
        session.server = SimpleNamespace(
            health_session_id="test-session", health_body=b"health", probe_token="test-probe",
            index_sha256="test-index", refresh_index_fingerprint=lambda: None,
        )
        session.public_url = "https://blue-forest.trycloudflare.com"
        with mock.patch.object(APP.SiteSession, "_public_health_check", side_effect=[
            (False, 300.0, "HTTP 429"), (True, 0.0, "ok"),
        ]) as probe:
            result = session._verify_public_until(1)
        self.assertTrue(result[0])
        self.assertGreaterEqual(recording_event.waits[0], 299.0)
        self.assertLess(recording_event.waits[0], 301.0)
        self.assertEqual(probe.call_count, 2)

    def test_rate_limit_without_retry_after_does_not_repeat_public_probe(self):
        class FakeStore:
            def __init__(self):
                self.site = {"id": "site", "name": "demo", "status": "VERIFYING", "retry_after_until": ""}

            def get(self, _site_id):
                return self.site.copy()

            def update(self, _site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeSettings:
            def get(self, _key, default=None):
                return default

        class FakeLogs:
            def add(self, level, site, source, message):
                return {"level": level, "site": site, "source": source, "message": message}

        store = FakeStore()
        session = APP.SiteSession("site", store, FakeSettings(), FakeLogs(), lambda _event: None)
        session.server = SimpleNamespace(
            health_session_id="test-session", health_body=b"health", probe_token="test-probe",
            index_sha256="test-index", refresh_index_fingerprint=lambda: None,
        )
        session.public_url = "https://blue-forest.trycloudflare.com"
        with mock.patch.object(APP.SiteSession, "_public_health_check", return_value=(
            False, 0.0, "The public endpoint returned HTTP 429.",
        )) as probe:
            result = session._verify_public_until(10)
        self.assertFalse(result[0])
        self.assertTrue(session._provider_rate_limited)
        self.assertEqual(probe.call_count, 1)


class SessionLifecycleRegressionTests(unittest.TestCase):
    def test_shutdown_guard_rejects_new_starts_and_restarts(self):
        class FakeStore:
            site = {"id": "site", "name": "demo", "status": "OFFLINE"}

            def get(self, site_id):
                return self.site.copy() if site_id == "site" else None

            def snapshot(self):
                return [self.site.copy()]

            def update(self, _site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeLogs:
            def add(self, *_args):
                return {}

        manager = APP.SiteManager(FakeStore(), None, FakeLogs(), lambda _event: None)
        manager.begin_shutdown()
        self.assertFalse(manager.start_site("site"))
        self.assertFalse(manager.restart_site("site"))
        manager.start_all(["site"])
        manager.stop_all()
        manager.shutdown(timeout=0.1)
        self.assertTrue(manager._shutdown_complete.is_set())
        self.assertFalse(manager.start_site("site"))

    def test_stop_during_local_server_start_closes_gate_before_offline(self):
        class FakeStore:
            def __init__(self, path):
                self.site = {"id": "race-site", "name": "race", "path": str(path), "status": "STARTING"}

            def get(self, site_id):
                return self.site.copy() if site_id == "race-site" else None

            def update(self, site_id, **values):
                self.site.update(values)
                return self.site.copy()

        class FakeSettings:
            def get(self, key, default=None):
                return {"preferred_port": 8080, "auto_port": True, "connect_timeout": 60}.get(key, default)

            def update(self, _values):
                return None

        class FakeLogs:
            def add(self, level, site, source, message):
                return {"level": level, "site": site, "source": source, "message": message}

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.html").write_text("<h1>stop race</h1>", encoding="utf-8")
            store = FakeStore(root)
            session = APP.SiteSession("race-site", store, FakeSettings(), FakeLogs(), lambda _event: None)
            server_started = threading.Event()
            allow_start_to_return = threading.Event()
            original_start = APP.StaticWebServer.start

            def delayed_return(server, *args, **kwargs):
                port = original_start(server, *args, **kwargs)
                server_started.set()
                if not allow_start_to_return.wait(8):
                    raise TimeoutError("test release event timed out")
                return port

            with mock.patch.object(APP.CloudflaredInstaller, "ensure", return_value=(Path("cloudflared.exe"), "test")), \
                 mock.patch.object(APP.StaticWebServer, "start", delayed_return):
                worker = threading.Thread(target=session.run, name="test-session-owner")
                worker.start()
                self.assertTrue(server_started.wait(6), "The test server did not reach its delayed return point.")
                server = session.server
                self.assertIsNotNone(server)
                port = server.port

                session.request_stop()
                store.update("race-site", status="STOPPING")
                with self.assertRaises(urllib.error.HTTPError) as blocked:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2)
                self.assertEqual(blocked.exception.code, 503)
                self.assertEqual(server.stats()["visitor_requests"], 0)
                self.assertEqual(server.stats()["blocked_requests"], 1)

                allow_start_to_return.set()
                worker.join(timeout=12)
                self.assertFalse(worker.is_alive(), "The session owner did not finish cleanup.")
                self.assertTrue(session.finished_event.is_set())
                self.assertTrue(session.resources_released)
                self.assertIsNone(session.server)
                self.assertEqual(store.site["status"], "OFFLINE")
                with self.assertRaises((urllib.error.URLError, TimeoutError, OSError)):
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            allow_start_to_return.set()

    def test_cancelled_generation_rejects_a_late_resource_registration(self):
        class FakeStore:
            def get(self, _site_id):
                return {"id": "site", "name": "demo", "status": "STARTING"}

            def update(self, _site_id, **_values):
                return None

        class FakeLogs:
            def add(self, *_args):
                return {}

        created = threading.Event()
        continue_registration = threading.Event()
        result = []
        session = APP.SiteSession("site", FakeStore(), None, FakeLogs(), lambda _event: None)
        resource = object()

        def late_register():
            created.set()
            continue_registration.wait(3)
            result.append(session._register_resource("provider", resource))

        worker = threading.Thread(target=late_register)
        worker.start()
        self.assertTrue(created.wait(2))
        session.request_stop()
        continue_registration.set()
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, [False])
        self.assertIsNone(session.provider)

    def test_log_memory_and_rotating_files_have_fixed_caps(self):
        with tempfile.TemporaryDirectory() as temp:
            old_log_dir = log_manager_module.LOG_DIR
            log_manager_module.LOG_DIR = Path(temp)
            settings = SimpleNamespace(get=lambda key, default=None: {
                "write_logs_file": True, "log_max_mb": 1, "log_level": "INFO",
            }.get(key, default))
            logs = APP.LogManager(settings)
            try:
                for number in range(5200):
                    logs.add("INFO", "test", "stress", f"{number} " + "x" * 950)
                self.assertEqual(len(logs.snapshot()), APP.LogManager.MAX_MEMORY_RECORDS)
                log_files = list(Path(temp).glob("1clickhost.log*"))
                self.assertLessEqual(len(log_files), 4)
                self.assertLessEqual(sum(path.stat().st_size for path in log_files), 4 * 1024 * 1024)
            finally:
                logs.close()
                log_manager_module.LOG_DIR = old_log_dir

    def test_log_manager_closes_its_file_handler_idempotently(self):
        with tempfile.TemporaryDirectory() as temp:
            old_log_dir = log_manager_module.LOG_DIR
            log_manager_module.LOG_DIR = Path(temp)
            settings = SimpleNamespace(get=lambda key, default=None: {
                "write_logs_file": True, "log_max_mb": 1, "log_level": "INFO",
            }.get(key, default))
            logs = APP.LogManager(settings)
            handler = logs._file_handler
            stream = handler.stream if handler else None
            try:
                self.assertIsNotNone(handler)
                self.assertIsNotNone(stream)
                logs.close()
                logs.close()
                self.assertIsNone(logs._file_handler)
                self.assertNotIn(handler, logs._logger.handlers)
                self.assertTrue(stream.closed)
            finally:
                logs.close()
                log_manager_module.LOG_DIR = old_log_dir


class DynamicPortStressTests(unittest.TestCase):
    def test_os_allocates_50_distinct_dynamic_ports(self):
        sockets = []
        try:
            for _ in range(50):
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                listener.bind(("127.0.0.1", 0))
                sockets.append(listener)
            ports = [listener.getsockname()[1] for listener in sockets]
            self.assertEqual(len(set(ports)), 50)
        finally:
            for listener in sockets:
                listener.close()

    def test_20_concurrent_static_servers_start_on_unique_ports(self):
        temp = tempfile.TemporaryDirectory()
        servers = []
        try:
            roots = []
            for index in range(20):
                root = Path(temp.name) / f"site-{index}"
                root.mkdir()
                (root / "index.html").write_text(f"<h1>{index}</h1>", encoding="utf-8")
                roots.append(root)
                servers.append(APP.StaticWebServer(f"stress-{index}", root, 8080, True))
            with ThreadPoolExecutor(max_workers=20) as pool:
                ports = list(pool.map(lambda server: server.start(timeout=10), servers))
            self.assertEqual(len(set(ports)), 20)
            self.assertTrue(all(port > 0 for port in ports))
        finally:
            for server in servers:
                server.stop()
            temp.cleanup()


@unittest.skipUnless(os.name == "nt", "Windows Job Object integration test.")
class WindowsJobObjectTests(unittest.TestCase):
    @staticmethod
    def process_is_running(pid):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x00100000, 0, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel32.CloseHandle(handle)

    def test_child_and_descendant_are_contained_and_killed(self):
        code = (
            "import subprocess,sys,time; "
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
            "print(child.pid,flush=True); time.sleep(60)"
        )
        process = APP.WindowsJobProcess.start(
            Path(sys.executable), ["-c", code], Path.cwd(), dict(os.environ),
        )
        child_pid = 0
        try:
            child_pid = int(process.stdout.readline().strip())
            self.assertGreater(child_pid, 0)
            self.assertIsNone(process.poll())
            process.terminate()
            process.wait(timeout=4)
            process.close_job()
            deadline = time.monotonic() + 5
            while self.process_is_running(child_pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(self.process_is_running(child_pid), "The child process escaped its Job Object.")
        finally:
            try:
                process.kill_tree()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                pass
            process.close()

    def test_provider_reader_drains_after_bounded_queue_fills(self):
        manager = APP.CloudflareTunnelManager(Path(sys.executable), "pipe-test", lambda *_args: None)
        output_script = (
            "import sys; print('https://pipe-test.trycloudflare.com',flush=True); "
            "[print('x'*1500) for _ in range(900)]"
        )
        process = APP.WindowsJobProcess.start(
            Path(sys.executable), ["-c", output_script], Path.cwd(), dict(os.environ),
        )
        manager.process = process
        manager._reader = threading.Thread(target=manager._read_output, args=(process,), daemon=True)
        manager._diagnostics = threading.Thread(target=manager._consume_output, daemon=True)
        manager._reader.start()
        manager._diagnostics.start()
        try:
            self.assertEqual(process.wait(timeout=15), 0)
            manager._reader.join(timeout=3)
            manager._diagnostics.join(timeout=3)
            self.assertTrue(manager._reader_done.is_set())
            self.assertLessEqual(manager._output.qsize(), APP.MAX_PROVIDER_DIAGNOSTICS)
            self.assertTrue(manager._url_ready.is_set())
            self.assertEqual(manager.url, "https://pipe-test.trycloudflare.com")
        finally:
            process.close()


if __name__ == "__main__":
    unittest.main()
