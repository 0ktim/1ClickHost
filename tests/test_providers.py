import base64
import hashlib
import importlib.util
import io
import json
import http.client
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import oneclickhost.core.site_manager as site_manager_module
import oneclickhost.core.site_session as site_session_module
import oneclickhost.providers.ssh_base as ssh_base_module
import oneclickhost.security.host_keys as host_keys_module
import oneclickhost.storage.site_store as site_store_module


from oneclickhost import compat as APP


class ProviderURLValidationTests(unittest.TestCase):
    VALID_URLS = {
        "cloudflare": "https://blue-forest.trycloudflare.com",
        "localhost_run": "https://random.lhr.life",
        "pinggy": "https://random.a.pinggy.link",
        "serveo": "https://random.serveo.net",
        "tunnl_gg": "https://random.tunnl.gg",
    }

    def test_documented_provider_url_shapes_are_accepted(self):
        for provider_id, url in self.VALID_URLS.items():
            with self.subTest(provider=provider_id):
                self.assertTrue(APP.validate_provider_public_url(provider_id, url))
        self.assertTrue(APP.validate_provider_public_url(
            "serveo", "https://random-203-0-113-4.serveousercontent.com",
        ))

    def test_wrong_suffix_and_url_components_are_rejected(self):
        invalid = (
            "http://random.lhr.life",
            "https://lhr.life",
            "https://random.lhr.life.attacker.example",
            "https://random-attackerlhr.life",
            "https://user:pass@random.lhr.life",
            "https://random.lhr.life:444",
            "https://random.lhr.life/private",
            "https://random.lhr.life/?x=1",
            "https://127.0.0.1",
            "https://192.168.1.1",
            "https://api.trycloudflare.com",
        )
        for url in invalid:
            with self.subTest(url=url):
                self.assertFalse(APP.validate_provider_public_url("localhost_run", url))

    def test_serveo_administrative_hosts_are_never_tunnel_destinations(self):
        for host in ("console.serveo.net", "status.serveo.net", "docs.serveo.net", "www.serveo.net"):
            with self.subTest(host=host):
                self.assertFalse(APP.validate_provider_public_url("serveo", "https://" + host))
        self.assertEqual(APP.parse_provider_public_url("serveo", "Login: https://console.serveo.net"), "")

    def test_provider_output_parser_ignores_untrusted_hosts_and_ansi(self):
        self.assertEqual(
            APP.parse_provider_public_url(
                "pinggy", "\x1b[32mAddress: https://random.a.pinggy.link\x1b[0m\nhttps://attacker.example"
            ),
            "https://random.a.pinggy.link",
        )
        self.assertEqual(APP.parse_provider_public_url("serveo", "https://serveo.net/docs"), "")

    def test_provider_url_after_long_json_prefix_is_still_discovered(self):
        event = '{"event":"tunnel","details":"' + ("x" * 2200) + '\", "url":"https://site.tunnl.gg"}'
        self.assertEqual(APP.parse_provider_public_url("tunnl_gg", event), "https://site.tunnl.gg")


class SSHCommandBuilderTests(unittest.TestCase):
    def test_each_provider_forwards_only_to_the_dynamic_loopback_port(self):
        expected_destinations = {
            "localhost_run": "nokey@localhost.run",
            "pinggy": "free.pinggy.io",
            "serveo": "serveo.net",
            "tunnl_gg": "proxy.tunnl.gg",
        }
        for provider_id, provider_class in APP.SSH_PROVIDER_CLASSES.items():
            with self.subTest(provider=provider_id):
                provider = provider_class("site-1", lambda *_args: None)
                args = provider._arguments(62938)
                self.assertTrue(any("127.0.0.1:62938" in arg for arg in args))
                self.assertIn(expected_destinations[provider_id], args)
                self.assertNotIn("0.0.0.0", args)
                self.assertIn("-T", args)
                self.assertIn("-R", args)
                self.assertNotIn("-N", args)

    def test_forward_target_validation_rejects_non_loopback_and_bad_ports(self):
        self.assertTrue(APP.validate_local_forward_target("http://127.0.0.1:62938"))
        for address in (
            "http://0.0.0.0:62938", "http://localhost:62938", "https://127.0.0.1:443",
            "http://127.0.0.1:0", "http://127.0.0.1:70000", "http://127.0.0.1:62938/x",
        ):
            with self.subTest(address=address):
                self.assertFalse(APP.validate_local_forward_target(address))

    def test_ssh_start_uses_the_shared_forward_validator_before_launch(self):
        provider = APP.LocalhostRunTunnel("site", lambda *_args: None)
        available = SimpleNamespace(available=True, reason="", executable="ssh.exe")
        with mock.patch.object(ssh_base_module.OpenSSHClientManager, "check", return_value=available):
            with self.assertRaisesRegex(ValueError, "restricted to this website"):
                provider.start("http://localhost:62938", 1, threading.Event())

    def test_pinggy_uses_documented_blank_password_mode_without_tokens(self):
        provider = APP.PinggyTunnel("site", lambda *_args: None)
        args = provider._arguments(62938)
        self.assertIn("free.pinggy.io", args)
        self.assertEqual(args[args.index("-p") + 1], "443")
        self.assertIn("0:127.0.0.1:62938", args)
        self.assertIn("BatchMode=no", args)
        self.assertIn("PasswordAuthentication=yes", args)
        self.assertIn("PreferredAuthentications=password", args)
        self.assertFalse(any("token" in item.casefold() for item in args))

    def test_serveo_exposes_only_its_documented_ports(self):
        provider = APP.ServeoTunnel("site", lambda *_args: None)
        for port in (22, 443):
            args = provider._arguments(62938, port)
            self.assertEqual(args[args.index("-p") + 1], str(port))
            self.assertIn("80:127.0.0.1:62938", args)
        args = provider._arguments(62938)
        self.assertIn("KbdInteractiveAuthentication=yes", args)
        self.assertIn("PreferredAuthentications=keyboard-interactive", args)
        self.assertIn("PasswordAuthentication=no", args)
        with self.assertRaisesRegex(RuntimeError, "not documented"):
            APP.SSHHostKeyStore.ensure_pinned_host("serveo", Path("C:/Windows/System32/OpenSSH/ssh.exe"), port=8443)

    def test_serveo_fallback_is_limited_to_transport_failures(self):
        is_transport = APP.SSHTunnelProvider._is_transport_failure
        self.assertTrue(is_transport("connect to host serveo.net port 22: Connection refused"))
        self.assertTrue(is_transport("ssh: connect to host serveo.net port 22: Connection timed out"))
        for detail in (
            "REMOTE HOST IDENTIFICATION HAS CHANGED",
            "Permission denied (publickey,password)",
            "administratively prohibited: open failed",
            "too many connections; rate limit exceeded",
        ):
            with self.subTest(detail=detail):
                self.assertFalse(is_transport(detail))

    def test_unknown_provider_never_falls_back_to_cloudflare(self):
        with self.assertRaisesRegex(RuntimeError, "Unsupported tunnel provider"):
            APP.create_tunnel_provider("unknown", "site", lambda *_args: None)


class SSHHostKeyPinTests(unittest.TestCase):
    def test_provider_diagnostics_redact_client_ipv4_address(self):
        self.assertNotIn("217.174.59.183", APP.redact_diagnostic_text(
            "your connection id is 217.174.59.183:65195"
        ))
        self.assertIn("[ip-redacted]:65195", APP.redact_diagnostic_text(
            "your connection id is 217.174.59.183:65195"
        ))

    def test_keyscan_errors_distinguish_dns_timeout_and_key_mismatch(self):
        self.assertIn(
            "DNS resolution failed",
            APP.SSHHostKeyStore._keyscan_error_detail("getaddrinfo localhost.run: No such host is known", "localhost.run", 22),
        )
        self.assertIn(
            "connection timeout",
            APP.SSHHostKeyStore._keyscan_error_detail("ssh-keyscan: connect timed out", "free.pinggy.io", 443),
        )
        other_key = "unrelated.example ssh-ed25519 AAAA"
        self.assertEqual(APP.SSHHostKeyStore._matching_lines("tunnl_gg", other_key), [])

    def test_tunnl_documented_ed25519_key_matches_published_pin(self):
        key_blob = "AAAAC3NzaC1lZDI1NTE5AAAAIN3HFkIcqgWI6Sa1E31KiUbcfcrX/5MZl4LnaQnUYL8K"
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(key_blob)).digest()).decode().rstrip("=")
        self.assertEqual(fingerprint, APP.PROVIDER_METADATA["tunnl_gg"]["fingerprints"][0])
        line = f"proxy.tunnl.gg ssh-ed25519 {key_blob}"
        self.assertEqual(
            APP.SSHHostKeyStore._matching_lines("tunnl_gg", line), [line],
        )
        self.assertEqual(APP.SSHHostKeyStore._matching_lines("tunnl_gg", "proxy.tunnl.gg ssh-ed25519 AAAA"), [])

    def test_all_embedded_provider_host_keys_match_published_fingerprints(self):
        for provider_id, metadata in APP.PROVIDER_METADATA.items():
            for port, keys in metadata.get("known_host_keys", {}).items():
                hostname = metadata["host"] if port == 22 else f"[{metadata['host']}]:{port}"
                supplied = "\n".join(f"{hostname} {key}" for key in keys)
                with self.subTest(provider=provider_id, port=port):
                    self.assertEqual(
                        len(APP.SSHHostKeyStore._matching_lines(provider_id, supplied, port)), len(keys),
                    )

    def test_nonstandard_serveo_port_has_a_distinct_pinned_host_token(self):
        metadata = APP.PROVIDER_METADATA["serveo"]
        key = metadata["known_host_keys"][443][0]
        accepted = APP.SSHHostKeyStore._matching_lines("serveo", f"[serveo.net]:443 {key}", 443)
        rejected = APP.SSHHostKeyStore._matching_lines("serveo", f"serveo.net {key}", 443)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(rejected, [])

    def test_isolated_ssh_config_disables_user_keys_and_pins_provider_host(self):
        key_blob = "AAAAC3NzaC1lZDI1NTE5AAAAIN3HFkIcqgWI6Sa1E31KiUbcfcrX/5MZl4LnaQnUYL8K"
        line = f"proxy.tunnl.gg ssh-ed25519 {key_blob}"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ssh_dir = root / ".ssh"
            with mock.patch.object(host_keys_module, "DATA_DIR", root), \
                 mock.patch.object(host_keys_module, "SSH_DATA_DIR", ssh_dir), \
                 mock.patch.object(host_keys_module, "SSH_CONFIG_PATH", ssh_dir / "config"), \
                 mock.patch.object(host_keys_module, "SSH_KNOWN_HOSTS_PATH", ssh_dir / "known_hosts"), \
                mock.patch.object(APP.subprocess, "run") as run:
                APP.SSHHostKeyStore.ensure_pinned_host("tunnl_gg", Path("C:/Windows/System32/OpenSSH/ssh.exe"))
            config = (ssh_dir / "config").read_text(encoding="utf-8")
            self.assertIn("StrictHostKeyChecking yes", config)
            self.assertIn("IdentityFile none", config)
            self.assertIn("IdentityAgent none", config)
            self.assertIn("GlobalKnownHostsFile none", config)
            self.assertNotIn("ClearAllForwardings", config)
            self.assertIn("-R", APP.SSH_PROVIDER_CLASSES["tunnl_gg"]("test", lambda *_: None)._arguments(62345))
            run.assert_not_called()
            self.assertEqual(
                (ssh_dir / "known_hosts").read_text(encoding="ascii").strip(), line,
            )

    def test_ensure_pins_serveo_on_port_443_only_after_matching_official_fingerprint(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ssh_dir = root / ".ssh"
            with mock.patch.object(host_keys_module, "DATA_DIR", root), \
                 mock.patch.object(host_keys_module, "SSH_DATA_DIR", ssh_dir), \
                 mock.patch.object(host_keys_module, "SSH_CONFIG_PATH", ssh_dir / "config"), \
                 mock.patch.object(host_keys_module, "SSH_KNOWN_HOSTS_PATH", ssh_dir / "known_hosts"), \
                 mock.patch.object(APP.subprocess, "run") as run:
                host = APP.SSHHostKeyStore.ensure_pinned_host(
                    "serveo", Path("C:/Windows/System32/OpenSSH/ssh.exe"), port=443,
                )
            run.assert_not_called()
            self.assertEqual(host, "[serveo.net]:443")
            self.assertIn("[serveo.net]:443 ssh-ed25519", (ssh_dir / "known_hosts").read_text())

    def test_anonymous_ssh_askpass_is_fixed_blank_answer_and_tamper_evident(self):
        with tempfile.TemporaryDirectory() as temporary:
            askpass_dir = Path(temporary) / ".ssh"
            askpass_dir.mkdir()
            with mock.patch.object(ssh_base_module, "SSH_DATA_DIR", askpass_dir):
                for provider_id in ("pinggy", "serveo"):
                    path = APP.SSHTunnelProvider._ensure_blank_askpass(provider_id)
                    self.assertEqual(path.read_bytes(), b"@echo off\r\necho.\r\n")
                    path.write_bytes(b"@echo off\r\necho attacker-controlled\r\n")
                    with self.assertRaisesRegex(RuntimeError, "was changed"):
                        APP.SSHTunnelProvider._ensure_blank_askpass(provider_id)
                with self.assertRaisesRegex(RuntimeError, "not enabled"):
                    APP.SSHTunnelProvider._ensure_blank_askpass("tunnl_gg")

    def test_ssh_output_parser_recognizes_url_without_a_newline(self):
        provider = APP.LocalhostRunTunnel("site", lambda *_args: None)
        provider._read_output(SimpleNamespace(
            stdout=io.BytesIO(b"Forwarding URL: https://random.lhr.life"),
            poll=lambda: 0,
        ))
        self.assertEqual(provider.get_public_url(), "https://random.lhr.life")
        self.assertTrue(provider._url_ready.is_set())

    def test_ssh_output_parser_handles_url_split_across_reads(self):
        class Chunks:
            def __init__(self):
                self._chunks = [b"Forwarding: https://random.lhr.", b"life"]

            def read(self, _size):
                return self._chunks.pop(0) if self._chunks else b""

            def close(self):
                return None

        provider = APP.LocalhostRunTunnel("site", lambda *_args: None)
        provider._read_output(SimpleNamespace(stdout=Chunks(), poll=lambda: 0))
        self.assertEqual(provider.get_public_url(), "https://random.lhr.life")
        self.assertTrue(provider._url_ready.is_set())

    def test_existing_untrusted_key_is_not_replaced(self):
        fake = "proxy.tunnl.gg ssh-ed25519 AAAA"
        self.assertEqual(APP.SSHHostKeyStore._matching_lines("tunnl_gg", fake), [])


class SiteProviderPersistenceTests(unittest.TestCase):
    class Settings:
        def __init__(self, default_provider="cloudflare"):
            self.values = {"remember_sites": True, "default_provider": default_provider}

        def get(self, key, default=None):
            return self.values.get(key, default)

    class Logs:
        def add(self, *_args, **_kwargs):
            return None

    def test_legacy_site_defaults_to_cloudflare_and_unknown_provider_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            sites_path = Path(temporary) / "sites.json"
            sites_path.write_text(json.dumps([
                {"id": "legacy", "path": temporary, "name": "legacy_site"},
                {"id": "unknown", "path": temporary + "\\other", "name": "unknown_site", "provider": "future_provider"},
            ]), encoding="utf-8")
            with mock.patch.object(site_store_module, "SITES_PATH", sites_path):
                store = APP.SiteStore(self.Settings(), self.Logs())
            sites = {site["id"]: site for site in store.snapshot()}
            self.assertEqual(sites["legacy"]["provider"], "cloudflare")
            self.assertEqual(sites["unknown"]["provider"], "future_provider")

    def test_new_site_uses_saved_default_provider_without_changing_existing_sites(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first"
            second = root / "second"
            first.mkdir()
            second.mkdir()
            settings = self.Settings("cloudflare")
            sites_path = root / "sites.json"
            with mock.patch.object(site_store_module, "SITES_PATH", sites_path):
                store = APP.SiteStore(settings, self.Logs())
                old_site, _ = store.add(first)
                settings.values["default_provider"] = "serveo"
                new_site, _ = store.add(second)
                self.assertEqual(store.get(old_site["id"])["provider"], "cloudflare")
                self.assertEqual(store.get(new_site["id"])["provider"], "serveo")

    def test_each_provider_factory_call_returns_an_independent_tunnel(self):
        one = APP.create_tunnel_provider("serveo", "site-one", lambda *_args: None)
        two = APP.create_tunnel_provider("serveo", "site-two", lambda *_args: None)
        self.assertIsNot(one, two)
        self.assertIsNone(one.process)
        self.assertIsNone(two.process)

    def test_only_live_verified_providers_are_enabled(self):
        self.assertEqual(set(APP.PROVIDER_IDS), APP.LIVE_VERIFIED_PROVIDER_IDS)
        self.assertEqual(APP.PROVIDER_IDS[0], "cloudflare")
        self.assertEqual(APP.DEFAULT_PROVIDER_ID, "cloudflare")


class MultiSiteProviderIsolationTests(unittest.TestCase):
    def test_five_simulated_providers_run_and_stop_independently(self):
        provider_ids = tuple(APP.PROVIDER_IDS)
        host_suffixes = {
            "cloudflare": "trycloudflare.com",
            "localhost_run": "lhr.life",
            "pinggy": "a.pinggy.link",
            "serveo": "serveo.net",
            "tunnl_gg": "tunnl.gg",
        }

        class FakeStore:
            def __init__(self, sites):
                self._lock = threading.RLock()
                self.sites = {site["id"]: dict(site) for site in sites}

            def get(self, site_id):
                with self._lock:
                    site = self.sites.get(site_id)
                    return dict(site) if site else None

            def snapshot(self):
                with self._lock:
                    return [dict(site) for site in self.sites.values()]

            def update(self, site_id, **values):
                with self._lock:
                    site = self.sites.get(site_id)
                    if site is None:
                        return None
                    site.update(values)
                    return dict(site)

        class FakeSettings:
            values = {
                "language": "en", "preferred_port": 8080, "auto_port": True,
                "connect_timeout": 10, "public_check_timeout": 5,
                "cloudflare_protocol": "auto", "public_health_interval": 30,
                "auto_reconnect": False, "reconnect_attempts": 1,
            }

            def get(self, key, default=None):
                return self.values.get(key, default)

            def update(self, values):
                self.values.update(values)

        class FakeLogs:
            def __init__(self):
                self.records = []
                self._lock = threading.Lock()

            def add(self, level, site, source, message):
                record = {"level": level, "site": site, "source": source, "message": message}
                with self._lock:
                    self.records.append(record)
                return record

        class SimulatedTunnel(APP.TunnelProvider):
            def __init__(self, provider_id, site_id, *_args, **_kwargs):
                self.provider_id = provider_id
                self.site_id = site_id
                self.process = None
                self._alive = False
                self.stop_calls = 0
                self.local_url = ""
                self.url = ""

            def start(self, local_url, _timeout, _cancelled):
                self.local_url = local_url
                self.url = f"https://site-{self.site_id}.{host_suffixes[self.provider_id]}"
                self._alive = True
                return self.url

            def stop(self):
                self.stop_calls += 1
                self._alive = False

            def alive(self):
                return self._alive

            def get_transport_name(self):
                return "SIMULATED"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sites = []
            for index, provider_id in enumerate(provider_ids):
                site_id = f"site-{index}-{provider_id}"
                site_root = root / site_id
                site_root.mkdir()
                (site_root / "index.html").write_text(f"<h1>{provider_id}</h1>", encoding="utf-8")
                sites.append({
                    "id": site_id, "name": site_id, "path": str(site_root),
                    "provider": provider_id, "status": "OFFLINE",
                })

            store = FakeStore(sites)
            logs = FakeLogs()
            simulated = {}

            def make_provider(provider_id, site_id, *args, **kwargs):
                provider = SimulatedTunnel(provider_id, site_id, *args, **kwargs)
                simulated[site_id] = provider
                return provider

            manager = APP.SiteManager(store, FakeSettings(), logs, lambda _event: None)
            patches = (
                mock.patch.object(site_manager_module, "LIVE_VERIFIED_PROVIDER_IDS", set(provider_ids)),
                mock.patch.object(APP.CloudflaredInstaller, "ensure", return_value=(Path("cloudflared.exe"), "simulated")),
                mock.patch.object(APP.OpenSSHClientManager, "check", return_value=SimpleNamespace(
                    available=True, version="OpenSSH simulated", reason="",
                )),
                mock.patch.object(site_session_module, "create_tunnel_provider", side_effect=make_provider),
                mock.patch.object(APP.SiteSession, "_verify_public_until", return_value=(True, "simulated public check passed", 0.0)),
            )
            entered = []
            try:
                for patcher in patches:
                    patcher.start()
                    entered.append(patcher)

                for site in sites:
                    self.assertTrue(manager.start_site(site["id"]))

                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if all(store.get(site["id"])["status"] == "ONLINE" for site in sites):
                        break
                    time.sleep(0.05)
                self.assertEqual(
                    [store.get(site["id"])["status"] for site in sites],
                    ["ONLINE"] * 5,
                    logs.records,
                )

                sessions = [manager.sessions[site["id"]] for site in sites]
                ports = [session.port for session in sessions]
                urls = [session.public_url for session in sessions]
                health_ids = [session.server.health_session_id for session in sessions]
                self.assertEqual(len(set(ports)), 5)
                self.assertTrue(all(1 <= port <= 65535 for port in ports))
                self.assertEqual(len(set(urls)), 5)
                self.assertEqual(len(set(health_ids)), 5)
                self.assertEqual(len({id(session.stop_event) for session in sessions}), 5)
                self.assertEqual({session.provider_id for session in sessions}, set(provider_ids))
                self.assertEqual(len({id(session.provider) for session in sessions}), 5)
                for session, site in zip(sessions, sites):
                    self.assertEqual(session.provider.local_url, session.local_url)
                    self.assertIn(site["id"], session.public_url)
                    connection = http.client.HTTPConnection("127.0.0.1", session.port, timeout=3)
                    try:
                        connection.request("GET", "/")
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertIn(site["provider"].encode(), response.read())
                    finally:
                        connection.close()

                stopped_id = sites[1]["id"]
                self.assertTrue(manager.stop_site(stopped_id))
                self.assertTrue(manager.sessions[stopped_id].finished_event.wait(10))
                self.assertEqual(store.get(stopped_id)["status"], "OFFLINE")
                self.assertTrue(manager.sessions[stopped_id].resources_released)
                self.assertEqual(simulated[stopped_id].stop_calls, 1)
                for site in (item for item in sites if item["id"] != stopped_id):
                    self.assertEqual(store.get(site["id"])["status"], "ONLINE")
                    self.assertTrue(simulated[site["id"]].alive())
                    connection = http.client.HTTPConnection(
                        "127.0.0.1", manager.sessions[site["id"]].port, timeout=3,
                    )
                    try:
                        connection.request("GET", "/")
                        self.assertEqual(connection.getresponse().status, 200)
                    finally:
                        connection.close()
            finally:
                manager.shutdown(timeout=12)
                for patcher in reversed(entered):
                    patcher.stop()

            for site in sites:
                session = manager.sessions[site["id"]]
                self.assertTrue(session.finished_event.is_set())
                self.assertTrue(session.resources_released)
                self.assertEqual(store.get(site["id"])["status"], "OFFLINE")
                self.assertFalse(simulated[site["id"]].alive())
            for record in logs.records:
                if record["site"] in {site["name"] for site in sites} and record.get("provider"):
                    site = next(site for site in sites if site["name"] == record["site"])
                    self.assertEqual(record["provider"], site["provider"])


if __name__ == "__main__":
    unittest.main()
