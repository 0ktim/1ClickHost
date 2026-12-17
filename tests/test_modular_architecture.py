import ast
import hashlib
import importlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oneclickhost.security.checksum import ChecksumError, normalize_sha256, verify_sha256
from oneclickhost.security.url_validation import parse_provider_public_url, validate_provider_public_url
from oneclickhost.system import cloudflared_installer as installer_module
from oneclickhost.core.events import BoundedEventQueue
from oneclickhost.ui.tray import TrayMixin
from oneclickhost.version import (
    APP_AUTHOR, APP_DISPLAY_VERSION, APP_GITHUB, APP_NAME, APP_VERSION,
    APP_COPYRIGHT, APP_SLOGAN, HTTP_USER_AGENT,
)


ROOT = Path(__file__).resolve().parents[1]


class StrictProviderOutputTests(unittest.TestCase):
    def test_parser_rejects_a_valid_prefix_followed_by_url_credentials(self):
        value = "https://site.tunnl.gg@attacker.example"
        self.assertFalse(validate_provider_public_url("tunnl_gg", value))
        self.assertEqual(parse_provider_public_url("tunnl_gg", value), "")

    def test_parser_keeps_the_complete_domain_and_rejects_ambiguous_components(self):
        invalid = (
            "https://site.tunnl.gg.attacker.example",
            "https://site.tunnl.gg:bad",
            "https://site.tunnl.gg\\@attacker.example",
            "https://sіte.tunnl.gg",  # Cyrillic small i
            "https://site.tunnl.gg\x01.attacker.example",
            "https://127.0.0.1",
            "https://[::1]",
        )
        for value in invalid:
            with self.subTest(value=value):
                self.assertEqual(parse_provider_public_url("tunnl_gg", value), "")

    def test_parser_accepts_only_the_full_valid_token(self):
        self.assertEqual(
            parse_provider_public_url("tunnl_gg", 'address="https://site.tunnl.gg"'),
            "https://site.tunnl.gg",
        )

    def test_incremental_ssh_reader_waits_for_a_token_boundary(self):
        from oneclickhost.providers.localhost_run import LocalhostRunTunnel

        class Chunks:
            def __init__(self):
                self.chunks = [b"Forwarding URL: https://site.lhr.life", b"@attacker.example\n"]

            def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

            def close(self):
                pass

        provider = LocalhostRunTunnel("site", lambda *_args: None)
        provider._read_output(type("Process", (), {"stdout": Chunks(), "poll": lambda _self: 0})())
        self.assertEqual(provider.get_public_url(), "")


class CloudflaredChecksumTests(unittest.TestCase):
    def test_streaming_sha256_verifier_distinguishes_expected_checksum_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            artifact = Path(temporary) / "cloudflared.exe"
            data = b"verified cloudflared test artifact"
            artifact.write_bytes(data)
            checksum = hashlib.sha256(data).hexdigest()
            self.assertEqual(verify_sha256(artifact, checksum), checksum)
            with self.assertRaisesRegex(ChecksumError, "did not provide"):
                verify_sha256(artifact, "")
            with self.assertRaisesRegex(ChecksumError, "invalid format"):
                normalize_sha256("sha256:1234")
            with self.assertRaisesRegex(ChecksumError, "did not match"):
                verify_sha256(artifact, "0" * 64)

    def test_release_metadata_reads_published_filename_then_sha256_format(self):
        digest = "ab" * 32
        payload = {
            "tag_name": "2026.11.2",
            "body": f"cloudflared-windows-amd64.exe: {digest}",
            "assets": [{
                "name": "cloudflared-windows-amd64.exe",
                "state": "uploaded",
                "browser_download_url": "https://github.com/cloudflare/cloudflared/releases/download/2026.11.2/cloudflared-windows-amd64.exe",
            }],
        }

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return json.dumps(payload).encode("utf-8")

        with mock.patch.object(installer_module.CloudflaredInstaller, "architecture", return_value="amd64"), \
             mock.patch.object(installer_module.urllib.request, "urlopen", return_value=Response()):
            info = installer_module.CloudflaredInstaller.get_latest_info()
        self.assertEqual(info["checksum"], digest)
        self.assertEqual(info["asset"], "cloudflared-windows-amd64.exe")
        self.assertEqual(info["version"], "2026.11.2")

    def test_missing_or_unexpected_release_checksum_fails_closed(self):
        payload = {
            "tag_name": "2026.11.2", "body": "",
            "assets": [{
                "name": "cloudflared-windows-amd64.exe", "state": "uploaded",
                "browser_download_url": "https://github.com/cloudflare/cloudflared/releases/download/2026.11.2/cloudflared-windows-amd64.exe",
            }],
        }

        class Response:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self, _limit): return json.dumps(payload).encode("utf-8")

        with mock.patch.object(installer_module.CloudflaredInstaller, "architecture", return_value="amd64"), \
             mock.patch.object(installer_module.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaisesRegex(ChecksumError, "did not publish"):
                installer_module.CloudflaredInstaller.get_latest_info()

        payload["assets"][0]["browser_download_url"] = "https://github.com.attacker.example/cloudflared/releases/download/2026.11.2/cloudflared-windows-amd64.exe"
        with mock.patch.object(installer_module.CloudflaredInstaller, "architecture", return_value="amd64"), \
             mock.patch.object(installer_module.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaisesRegex(RuntimeError, "unexpected executable URL"):
                installer_module.CloudflaredInstaller.get_latest_info()

    def test_metadata_failure_does_not_download_or_replace_existing_executable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "cloudflared.exe"
            executable.write_bytes(b"previous verified executable")
            with mock.patch.object(installer_module, "BIN_DIR", root), \
                 mock.patch.object(installer_module, "CLOUDFLARED_PATH", executable), \
                 mock.patch.object(installer_module.CloudflaredInstaller, "architecture", return_value="amd64"), \
                 mock.patch.object(installer_module.CloudflaredInstaller, "get_latest_info", side_effect=OSError("metadata unavailable")), \
                 mock.patch.object(installer_module.urllib.request, "urlopen") as urlopen:
                with self.assertRaisesRegex(OSError, "metadata unavailable"):
                    installer_module.CloudflaredInstaller.ensure(force=True)
            urlopen.assert_not_called()
            self.assertEqual(executable.read_bytes(), b"previous verified executable")


class ModularArchitectureTests(unittest.TestCase):
    def test_ui_pages_do_not_reference_the_pre_modular_site_manager_symbol(self):
        for module in ("home.py", "sites.py"):
            source = (ROOT / "oneclickhost" / "ui" / "pages" / module).read_text(encoding="utf-8")
            names = {node.id for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Name)}
            self.assertNotIn("SiteManager", names, module)

    def test_settings_page_imports_platform_for_about_panel(self):
        source = (ROOT / "oneclickhost" / "ui" / "pages" / "settings.py").read_text(encoding="utf-8")
        imported = {
            alias.name.split(".", 1)[0]
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertIn("platform", imported)

    def test_ui_event_pump_handles_an_empty_bounded_queue(self):
        class StubApp:
            closing = False
            current_page = "none"
            event_queue = BoundedEventQueue()

            def after(self, delay, callback):
                self.scheduled = (delay, callback)

            def _process_events(self):
                return TrayMixin._process_events(self)

        app = StubApp()
        TrayMixin._process_events(app)
        self.assertEqual(app.scheduled[0], 100)

    def test_version_is_central_ascii_for_http_and_application_metadata(self):
        self.assertEqual(APP_NAME, "1ClickHost")
        self.assertEqual(APP_VERSION, "0.2.2")
        self.assertEqual(APP_AUTHOR, "0ktim")
        self.assertEqual(APP_GITHUB, "https://github.com/0ktim")
        self.assertEqual(APP_COPYRIGHT, "Copyright © 2026 0ktim")
        self.assertEqual(APP_SLOGAN, "Your PC. Your Website. Your Freedom.")
        self.assertIn("Modular Architecture & Startup Update", APP_DISPLAY_VERSION)
        self.assertTrue(HTTP_USER_AGENT.isascii())
        self.assertEqual(HTTP_USER_AGENT, "1ClickHost/0.2.2")

    def test_paths_do_not_depend_on_the_current_working_directory(self):
        paths = importlib.import_module("oneclickhost.paths")
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as temporary:
            try:
                os.chdir(temporary)
                self.assertEqual(paths.PROJECT_ROOT, ROOT)
                self.assertEqual(paths.DATA_DIR, ROOT / "data")
            finally:
                os.chdir(previous)

    def test_main_and_legacy_launcher_are_small_and_package_owns_logic(self):
        self.assertLessEqual(len((ROOT / "main.py").read_text(encoding="utf-8").splitlines()), 10)
        self.assertLessEqual(len((ROOT / "1ClickHost.py").read_text(encoding="utf-8").splitlines()), 15)
        self.assertTrue((ROOT / "oneclickhost" / "app.py").is_file())
        self.assertTrue((ROOT / "oneclickhost" / "core" / "site_session.py").is_file())
        self.assertTrue((ROOT / "oneclickhost" / "providers" / "ssh_base.py").is_file())
        self.assertTrue((ROOT / "oneclickhost" / "server" / "static_server.py").is_file())
        for module in ("file_streaming.py", "http_range.py", "statistics.py"):
            self.assertTrue((ROOT / "oneclickhost" / "server" / module).is_file())
        legacy = runpy.run_path(str(ROOT / "1ClickHost.py"))
        self.assertIs(legacy["OneClickHostApp"], importlib.import_module("oneclickhost.ui.main_window").OneClickHostApp)

    def test_application_packages_use_explicit_imports(self):
        package = ROOT / "oneclickhost"
        for path in package.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            wildcard_imports = [
                node for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                and any(alias.name == "*" for alias in node.names)
            ]
            with self.subTest(module=path.relative_to(ROOT)):
                self.assertEqual(wildcard_imports, [])

    def test_importing_core_does_not_import_customtkinter(self):
        code = (
            "import sys; import oneclickhost.core.site_session; "
            "assert 'customtkinter' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
