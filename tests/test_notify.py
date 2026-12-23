"""When an outage is worth a message."""

import unittest
from datetime import datetime, timedelta, timezone

from nrkarr.http import FetchError
from nrkarr.notify import Watch


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        self.sent = []
        self.watch = Watch(self, {"outage_hours": 3}, clock=lambda: self.now)

    def send(self, event, title, body, kind="info"):
        self.sent.append((event, title))

    def request(self, status=None, service="NRK", **later):
        """One request, after a wait: answered, or failed with status."""
        self.now += timedelta(**later)

        def run():
            if status:
                raise FetchError("failed", status)

        try:
            self.watch(service, run)
        except FetchError:
            pass

    def test_a_long_outage_is_reported_once_and_so_is_its_end(self):
        self.request(503)
        self.request(503, hours=2)
        self.assertEqual(self.sent, [])
        self.request(503, hours=1)
        self.request(503, hours=1)
        self.request(hours=1)
        self.request(hours=1)

        self.assertEqual(self.sent, [
            ("outage", "NRK is not answering"), ("outage", "NRK answers again"),
        ])

    def test_an_answer_in_between_starts_the_wait_over(self):
        self.request(503)
        self.request(404, hours=2)
        self.request(503, hours=2)

        self.assertEqual(self.sent, [])

    def test_a_rejected_key_is_reported_at_once(self):
        self.request(401, "TMDB")
        self.request(401, "TMDB", hours=9)

        self.assertEqual(self.sent, [("key_rejected", "TMDB rejects the API key")])


if __name__ == "__main__":
    unittest.main()
