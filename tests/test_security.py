import importlib.util
import socket
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


from oneclickhost import compat as APP


class SecurityManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "website"
        self.root.mkdir()
        (self.root / "index.html").write_text("<h1>hello</h1>", encoding="utf-8")
        (self.root / "style.css").write_text("body { color: blue; }", encoding="utf-8")
        (self.root / "страница с интервалом.html").write_text("ok", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_regular_site_files_are_resolved(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        self.assertEqual(APP.SecurityManager.resolve_public_file(root, "style.css").name, "style.css")
        self.assertEqual(
            APP.SecurityManager.resolve_public_file(root, "страница с интервалом.html").read_text(encoding="utf-8"),
            "ok",
        )

    def test_traversal_and_encoded_traversal_are_blocked(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        for path in ("../outside.txt", "%2e%2e/outside.txt", "%252e%252e%252foutside.txt", "a/../index.html"):
            with self.subTest(path=path):
                with self.assertRaises(PermissionError):
                    APP.SecurityManager.resolve_public_file(root, path)

    def test_windows_special_paths_are_blocked(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        for path in (
            "index.html:secret", "CON.txt", "NUL", "folder.", "folder ",
            "long~1.txt", "%2e%2e%5coutside.txt", "%25252e%25252e%25252fsecret.txt",
        ):
            with self.subTest(path=path):
                with self.assertRaises(PermissionError):
                    APP.SecurityManager.resolve_public_file(root, path)

    def test_multiple_hard_links_are_rejected(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        outside = Path(self.temp.name) / "external-secret.txt"
        outside.write_text("outside", encoding="utf-8")
        link = root / "linked.txt"
        try:
            link.hardlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("This filesystem does not permit hard links in the test directory.")
        with self.assertRaises(PermissionError):
            APP.SecurityManager.open_public_file(root, "linked.txt")

    def test_internal_symlink_is_rejected(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        link = root / "internal-link.html"
        try:
            link.symlink_to(root / "index.html")
        except (OSError, NotImplementedError):
            self.skipTest("This Windows account cannot create symbolic links.")
        with self.assertRaises(PermissionError):
            APP.SecurityManager.resolve_public_file(root, "internal-link.html")

    def test_open_handle_remains_bound_to_the_validated_file(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        path, handle = APP.SecurityManager.open_public_file(root, "index.html")
        try:
            moved = root / "previous-index.html"
            try:
                path.replace(moved)
                path.write_bytes(b"replacement")
            except PermissionError:
                # Windows may deny replacement while the validated file handle is open.
                pass
            handle.seek(0)
            self.assertEqual(handle.read(), b"<h1>hello</h1>")
        finally:
            handle.close()

    def test_sensitive_files_are_blocked(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        (root / ".env").write_text("TOKEN=example", encoding="utf-8")
        (root / "archive.zip").write_bytes(b"not a real archive")
        for path in (".env", "archive.zip", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises(PermissionError):
                    APP.SecurityManager.resolve_public_file(root, path)

    def test_external_symlink_is_blocked(self):
        root = APP.SecurityManager.validate_site_root(self.root)
        outside = Path(self.temp.name) / "secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = root / "public-link.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("This Windows account cannot create symbolic links.")
        with self.assertRaises(PermissionError):
            APP.SecurityManager.resolve_public_file(root, "public-link.txt")


class StaticServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "index.html").write_text("<h1>hello</h1>", encoding="utf-8")
        (self.root / "style.css").write_text("body { color: blue; }", encoding="utf-8")
        (self.root / "private").mkdir()

        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()

        self.server = APP.StaticWebServer("test-site", self.root, self.port, True)
        self.server.start(timeout=8)
        self.base_url = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.temp.cleanup()

    def test_get_and_head_serve_files(self):
        with urllib.request.urlopen(self.base_url + "/") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"<h1>hello</h1>", response.read())
            self.assertIn("text/html", response.headers.get("Content-Type", ""))
        request = urllib.request.Request(self.base_url + "/style.css", method="HEAD")
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"")

    def test_directory_listing_and_upload_are_disabled(self):
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(self.base_url + "/private/")
        self.assertEqual(missing.exception.code, 404)
        request = urllib.request.Request(
            self.base_url + "/", data=b"upload", method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        with self.assertRaises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(request)
        self.assertIn(denied.exception.code, (405, 413))

    def test_probe_is_private_and_no_directory_listing_is_returned(self):
        request = urllib.request.Request(
            self.base_url + "/.1clickhost-health/" + urllib.parse.quote(self.server.health_session_id, safe=""),
        )
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), self.server.health_body)
        with self.assertRaises(urllib.error.HTTPError) as wrong_session:
            urllib.request.urlopen(self.base_url + "/.1clickhost-health/not-this-session")
        self.assertEqual(wrong_session.exception.code, 404)
        with urllib.request.urlopen(self.base_url + "/") as response:
            body = response.read().decode("utf-8")
        self.assertNotIn("Directory listing", body)
        self.assertIn("<h1>hello</h1>", body)


if __name__ == "__main__":
    unittest.main()
