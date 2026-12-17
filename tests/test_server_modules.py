import threading
import unittest

from werkzeug.wrappers import Response

from oneclickhost.server.file_streaming import install_streaming_body
from oneclickhost.server.statistics import RequestStatistics


class RequestStatisticsTests(unittest.TestCase):
    def test_internal_checks_are_separate_and_snapshots_are_independent(self):
        stats = RequestStatistics()
        stats.record_request(internal=True)
        stats.record_request(internal=False)
        stats.increment("bytes_served", 17)
        stats.increment("unknown", 50)

        snapshot = stats.snapshot()
        self.assertEqual(snapshot["health_check_requests"], 1)
        self.assertEqual(snapshot["visitor_requests"], 1)
        self.assertEqual(snapshot["bytes_served"], 17)
        self.assertEqual(stats.visitor_count, 1)
        snapshot["visitor_requests"] = 999
        self.assertEqual(stats.visitor_count, 1)

    def test_concurrent_increments_are_not_lost(self):
        stats = RequestStatistics()
        workers = [threading.Thread(target=lambda: [stats.record_request(internal=False) for _ in range(500)])
                   for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=3)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(stats.visitor_count, 4000)


class FileStreamingTests(unittest.TestCase):
    def test_stream_counts_bytes_and_closes_owned_resources(self):
        class Handle:
            closed = False

            def close(self):
                self.closed = True

        handle = Handle()
        byte_counts = []
        response = Response([b"abc", b"de"])
        install_streaming_body(response, handle, count_bytes=byte_counts.append)

        self.assertEqual(b"".join(response.response), b"abcde")
        response.close()
        self.assertEqual(byte_counts, [3, 2])
        self.assertTrue(handle.closed)

    def test_head_or_internal_stream_can_skip_byte_accounting(self):
        handle = type("Handle", (), {"closed": False, "close": lambda self: setattr(self, "closed", True)})()
        counts = []
        response = Response([b"internal"])
        install_streaming_body(response, handle, count_bytes=counts.append, track_bytes=False)
        self.assertEqual(b"".join(response.response), b"internal")
        response.close()
        self.assertEqual(counts, [])
        self.assertTrue(handle.closed)


if __name__ == "__main__":
    unittest.main()
