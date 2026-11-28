import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from builder import tomtom_matrix as tm


def reply(summary):
    return json.dumps({"routes": [{"summary": summary}]}).encode()


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ParseTests(unittest.TestCase):
    def test_uses_no_traffic_field(self):
        data = {"routes": [{"summary": {"lengthInMeters": 1000, "travelTimeInSeconds": 900, "noTrafficTravelTimeInSeconds": 600}}]}
        self.assertEqual(tm.parse_estimate(data), (1000, 600))

    def test_rejects_missing_no_traffic_field(self):
        data = {"routes": [{"summary": {"lengthInMeters": 1000, "travelTimeInSeconds": 900}}]}
        with self.assertRaises(tm.RoutingUnavailable):
            tm.parse_estimate(data)

    def test_rejects_provider_error_and_zero_time_for_positive_distance(self):
        for data in ({"error": {}}, {"routes": []},
                     {"routes": [{"summary": {"lengthInMeters": 5, "noTrafficTravelTimeInSeconds": 0}}]}):
            with self.assertRaises(tm.RoutingUnavailable):
                tm.parse_estimate(data)


class RequestTests(unittest.TestCase):
    def test_url_is_traffic_free_and_429_retries(self):
        calls = []

        def opener(url, timeout):
            calls.append(url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(url, 429, "slow", {"Retry-After": "0"}, None)
            return Response(reply({"lengthInMeters": 10, "noTrafficTravelTimeInSeconds": 61}))
        waits = []
        result = tm.request_route((3.1, 101.6), (3.2, 101.7), "K", opener=opener, sleep=waits.append)
        self.assertEqual(result, (10, 61))
        self.assertEqual(len(calls), 2)
        self.assertIn("traffic=false", calls[0])
        self.assertIn("3.1,101.6:3.2,101.7", calls[0])
        self.assertEqual(waits, [1.0])

    def test_other_http_errors_do_not_leak_key(self):
        def opener(url, timeout):
            raise urllib.error.HTTPError(url, 403, "no", {}, None)
        with self.assertRaises(tm.RoutingUnavailable) as caught:
            tm.request_route((0, 0), (1, 1), "SECRET", opener=opener, sleep=lambda s: None)
        self.assertEqual(caught.exception.reason_code, "provider_http_403")
        self.assertNotIn("SECRET", str(caught.exception))


class BuildTests(unittest.TestCase):
    vendors = [{"vendor_id": f"V{i}", "lat": 3.0 + i / 100, "lon": 101.0} for i in range(3)]

    def test_builds_all_directed_pairs_and_resumes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "m.json"
            fetched = []

            def fetch(origin, destination, key):
                fetched.append((origin, destination))
                return 1000.0, 125.0
            data = tm.build(self.vendors, "snap", "K", path, fetch, lambda s: None, lambda m: None)
            self.assertEqual(len(data["pairs"]), 6)
            self.assertEqual(data["pairs"]["V0>V1"]["minutes"], 3)
            first = len(fetched)
            tm.build(self.vendors, "snap", "K", path, fetch, lambda s: None, lambda m: None)
            self.assertEqual(len(fetched), first)

    def test_stop_keeps_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "m.json"
            count = []

            def fetch(origin, destination, key):
                count.append(1)
                if len(count) == 3:
                    raise tm.RoutingUnavailable("provider_http_429")
                return 100.0, 60.0
            with self.assertRaises(SystemExit):
                tm.build(self.vendors, "snap", "K", path, fetch, lambda s: None, lambda m: None)
            self.assertEqual(len(json.loads(path.read_text())["pairs"]), 2)


if __name__ == "__main__":
    unittest.main()
