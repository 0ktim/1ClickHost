import importlib.util
import socket
import sys
import tempfile
import tracemalloc
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock


from oneclickhost import compat as APP


class RangeResponseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "index.html").write_bytes(b"<h1>range fixture</h1>")
        self.payload = bytes(range(256)) * 8
        (self.root / "media.bin").write_bytes(self.payload)
        (self.root / "empty.bin").write_bytes(b"")
        (self.root / "archive.zip").write_bytes(b"blocked")
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        preferred_port = probe.getsockname()[1]
        probe.close()
        self.server = APP.StaticWebServer("range-test", self.root, preferred_port, True)
        self.server.start(timeout=8)
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.temp.cleanup()

    def fetch(self, path="/media.bin", headers=None, method="GET"):
        req = urllib.request.Request(self.base + path, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as response:
            return response.code, response.headers, response.read()

    def test_full_response_and_single_byte_ranges(self):
        status, headers, body = self.fetch()
        self.assertEqual(status, 200)
        self.assertEqual(body, self.payload)
        self.assertEqual(headers.get("Accept-Ranges"), "bytes")
        self.assertEqual(int(headers["Content-Length"]), len(self.payload))

        cases = (
            ("bytes=0-99", 0, 99),
            ("bytes=100-199", 100, 199),
            ("bytes=100-", 100, len(self.payload) - 1),
            ("bytes=-100", len(self.payload) - 100, len(self.payload) - 1),
            ("bytes=0-999999", 0, len(self.payload) - 1),
        )
        for range_value, start, end in cases:
            with self.subTest(range=range_value):
                status, headers, body = self.fetch(headers={"Range": range_value})
                expected = self.payload[start:end + 1]
                self.assertEqual(status, 206)
                self.assertEqual(body, expected)
                self.assertEqual(headers.get("Content-Range"), f"bytes {start}-{end}/{len(self.payload)}")
                self.assertEqual(int(headers["Content-Length"]), len(expected))

        before = self.server.stats()
        status, _headers, body = self.fetch(headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(len(body), 10)
        after_get = self.server.stats()
        self.assertEqual(after_get["visitor_requests"] - before["visitor_requests"], 1)
        self.assertEqual(after_get["bytes_served"] - before["bytes_served"], 10)
        self.fetch(headers={"Range": "bytes=0-9"}, method="HEAD")
        after_head = self.server.stats()
        self.assertEqual(after_head["bytes_served"], after_get["bytes_served"])

    def test_unsatisfiable_and_malformed_ranges_return_416(self):
        for range_value in ("bytes=2048-", "bytes=10-9", "bytes=-0", "bytes=not-a-range"):
            with self.subTest(range=range_value):
                status, headers, body = self.fetch(headers={"Range": range_value})
                self.assertEqual(status, 416)
                self.assertEqual(headers.get("Content-Range"), f"bytes */{len(self.payload)}")
                self.assertEqual(headers.get("Accept-Ranges"), "bytes")
                self.assertEqual(body, b"")

    def test_multiple_and_unknown_range_units_are_ignored(self):
        for range_value in ("bytes=0-9,20-29", "items=0-9"):
            with self.subTest(range=range_value):
                status, _headers, body = self.fetch(headers={"Range": range_value})
                self.assertEqual(status, 200)
                self.assertEqual(body, self.payload)

    def test_empty_file_range_is_unsatisfiable(self):
        status, headers, body = self.fetch("/empty.bin", {"Range": "bytes=0-0"})
        self.assertEqual(status, 416)
        self.assertEqual(headers.get("Content-Range"), "bytes */0")
        self.assertEqual(body, b"")
        status, headers, body = self.fetch("/empty.bin")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Length"), "0")
        self.assertEqual(body, b"")

    def test_head_ignores_range_and_sends_no_body(self):
        status, headers, body = self.fetch(headers={"Range": "bytes=0-9"}, method="HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Length"), str(len(self.payload)))
        self.assertEqual(body, b"")

    def test_conditional_requests_and_if_range(self):
        _status, headers, _body = self.fetch()
        etag = headers["ETag"]
        modified = headers["Last-Modified"]
        status, _range_headers, body = self.fetch(headers={"Range": "bytes=10-19", "If-Range": etag})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.payload[10:20])
        status, _range_headers, body = self.fetch(headers={"Range": "bytes=10-19", "If-Range": modified})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.payload[10:20])
        status, _full_headers, body = self.fetch(headers={"Range": "bytes=10-19", "If-Range": '"stale-version"'})
        self.assertEqual(status, 200)
        self.assertEqual(body, self.payload)
        status, _not_modified, body = self.fetch(headers={"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")
        status, _not_modified, body = self.fetch(headers={"If-Modified-Since": modified})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")

    def test_validated_file_handle_closes_after_a_range_response(self):
        opened = []
        original_open = APP.SecurityManager.open_public_file

        def capture_handle(root, relative_path):
            target, handle = original_open(root, relative_path)
            opened.append(handle)
            return target, handle

        with mock.patch.object(APP.SecurityManager, "open_public_file", side_effect=capture_handle):
            status, _headers, body = self.fetch(headers={"Range": "bytes=0-49"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.payload[:50])
        self.assertTrue(opened)
        self.assertTrue(opened[-1].closed)

    def test_parallel_ranges_use_independent_validated_handles(self):
        cases = [(start, start + 63) for start in range(0, len(self.payload), 64)]
        before = self.server.stats()

        def fetch_range(bounds):
            start, end = bounds
            return self.fetch(headers={"Range": f"bytes={start}-{end}"})

        with ThreadPoolExecutor(max_workers=12) as pool:
            responses = list(pool.map(fetch_range, cases))
        for (start, end), (status, headers, body) in zip(cases, responses):
            self.assertEqual(status, 206)
            self.assertEqual(headers.get("Content-Range"), f"bytes {start}-{end}/{len(self.payload)}")
            self.assertEqual(body, self.payload[start:end + 1])
        after = self.server.stats()
        self.assertEqual(after["visitor_requests"] - before["visitor_requests"], len(cases))
        self.assertEqual(after["bytes_served"] - before["bytes_served"], len(self.payload))

    def test_ranges_do_not_bypass_filesystem_security(self):
        status, _headers, _body = self.fetch("/archive.zip", {"Range": "bytes=0-2"})
        self.assertEqual(status, 404)

        outside = self.root.parent / "outside-secret.txt"
        outside.write_text("not published", encoding="utf-8")
        link = self.root / "linked.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("This Windows account cannot create symbolic links.")
        status, _headers, _body = self.fetch("/linked.txt", {"Range": "bytes=0-2"})
        self.assertEqual(status, 404)

    def test_one_gibibyte_file_range_streams_without_loading_the_whole_file(self):
        large_file = self.root / "large.bin"
        try:
            with large_file.open("wb") as handle:
                handle.truncate(1024 * 1024 * 1024)
        except OSError as exc:
            self.skipTest(f"The temporary filesystem cannot create a sparse test file: {exc}")

        tracemalloc.start()
        try:
            status, headers, body = self.fetch("/large.bin", {"Range": "bytes=12345-12844"})
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(status, 206)
        self.assertEqual(headers.get("Content-Range"), "bytes 12345-12844/1073741824")
        self.assertEqual(headers.get("Content-Length"), "500")
        self.assertEqual(body, b"\0" * 500)
        self.assertLess(peak, 8 * 1024 * 1024)

    def test_health_probes_are_not_visitors_and_are_not_cached(self):
        initial = self.server.stats()
        for _ in range(100):
            status, headers, body = self.fetch(
                f"/.1clickhost-health/{self.server.health_session_id}?nonce={_}",
            )
            self.assertEqual(status, 200)
            self.assertEqual(body, self.server.health_body)
            self.assertEqual(headers.get("Cache-Control"), "no-store, no-cache, must-revalidate, max-age=0")
            self.assertEqual(headers.get("Pragma"), "no-cache")
            self.assertEqual(headers.get("Expires"), "0")
        after_health = self.server.stats()
        self.assertEqual(after_health["visitor_requests"], initial["visitor_requests"])
        self.assertEqual(after_health["health_check_requests"] - initial["health_check_requests"], 100)

        # The current random token marks an internal index probe. A stale or
        # incorrect token is a normal request and cannot suppress accounting.
        self.fetch("/", headers={APP.PROBE_HEADER: self.server.probe_token})
        self.assertEqual(self.server.count(), initial["visitor_requests"])
        self.fetch("/", headers={APP.PROBE_HEADER: "old-session-token"})
        self.assertEqual(self.server.count(), initial["visitor_requests"] + 1)

    def test_stop_releases_flask_app_and_server_can_restart(self):
        self.server.stop()
        self.assertIsNone(self.server.app)

        self.server.start(timeout=8)
        self.assertIsNotNone(self.server.app)
        self.base = f"http://127.0.0.1:{self.server.port}"
        status, _headers, body = self.fetch("/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<h1>range fixture</h1>")


if __name__ == "__main__":
    unittest.main()
