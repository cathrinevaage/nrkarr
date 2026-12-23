import json
import tempfile
import unittest
from pathlib import Path

from nrkarr.queries import Queries


class QueriesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "queries.json"

    def write(self, text):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(text)

    def test_remembers_across_restarts(self):
        store = Queries(self.path)
        store.update(store.ensure("movie", 38323), title="Mama")

        self.assertEqual(
            Queries(self.path).all(),
            [("movie:38323", {"kind": "movie", "id": 38323, "title": "Mama"})],
        )

    def test_asking_again_keeps_what_is_known(self):
        store = Queries(self.path)
        store.update(store.ensure("movie", 38323), title="Mama")
        store.ensure("movie", 38323)

        self.assertEqual(store.get("movie:38323")["title"], "Mama")

    def test_a_late_update_does_not_bring_back_a_forgotten_query(self):
        store = Queries(self.path)
        key = store.ensure("movie", 38323)
        store.forget(key)
        store.update(key, title="Mama")

        self.assertEqual(store.all(), [])

    def test_takes_over_the_known_series_file(self):
        old = json.dumps({"457520": {"slug": "lis", "title": "Still Breathing"}})
        self.write(old)
        store = Queries(self.path)

        self.assertEqual(store.get("series:457520"), {
            "kind": "series", "id": 457520, "nrk_id": "lis",
            "title": "Still Breathing",
        })
        self.assertEqual(
            self.path.with_name("queries.json.bak").read_text(), old
        )

    def test_starts_empty_on_a_corrupt_file_and_keeps_it(self):
        self.write("{ not json")

        self.assertEqual(Queries(self.path).all(), [])
        self.assertTrue(self.path.with_name("queries.json.corrupt").exists())


if __name__ == "__main__":
    unittest.main()
