"""The titles and settings pages: that every kind of title can be shown,
and what saving the settings does."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from nrkarr.app import create_app
from nrkarr.config import DEFAULTS, merge
from nrkarr.http import FetchError
from nrkarr.settings import Settings

ACCOUNT = {"username": "me", "new-password": "p", "confirm-password": "p"}
FORM = {
    "tmdb_key": "", "timeout": "20", "index_minutes": "60", "series_hours": "24",
    "titles_days": "7", "grabbed_days": "30", "height": "1080",
    "surround": "1", "described": "1", "action": "save",
    "subtitles": ["plain", "hearing_impaired", "forced"],
}
STREAMS = {"height": 1080}
EPISODE = {"prfId": "E1", "available": True, "streams": STREAMS}
FILM = {"prfId": "F1", "available": True, "streams": STREAMS}
DAY = "2026-12-20T12:00:00+00:00"


class PagesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = merge(DEFAULTS, {
            "server": {"state": str(Path(directory.name) / "state.json")},
            "tmdb": {"api_key": "saved-key"},
        })
        self.path = Path(directory.name) / "settings.json"
        settings = Settings(self.path, self.config)
        app = create_app(self.config, settings)
        self.library = app.extensions["library"]
        self.client = app.test_client()
        self.client.post("/register", data=ACCOUNT)

    def add(self, kind, identifier, **fields):
        key = self.library.queries.ensure(kind, identifier)
        self.library.queries.update(key, **fields)

        return key

    def test_every_kind_of_title_can_be_shown(self):
        self.add("movie", 1)
        self.add("series", 2, title="Waiting", year=2020, searched_at=DAY, reason="Because")
        self.add("series", 3, title="Series", nrk_id="s", episodes=[EPISODE], check_due=DAY)
        self.add("movie", 4, title="Film", nrk_id="F1", program=FILM, checked_at=DAY)
        self.add("movie", 5, title="Got", nrk_id="F2", program=FILM, grabbed_at=DAY)
        page = self.client.get("/titles").text

        for text in ("TMDB 1", "Because", "1 of 1 episodes", "Out on NRK", "leaves the list"):
            self.assertIn(text, page)

    def test_a_failed_look_at_nrk_is_shown(self):
        self.add("movie", 1, titles=["Film"])

        with patch.object(
            self.library.psapi, "index", side_effect=FetchError("NRK is down")
        ):
            self.library._check_index()

        self.assertIn("NRK is down", self.client.get("/titles").text)

    def test_removing_a_title_forgets_it(self):
        key = self.add("movie", 1)
        self.client.post(f"/titles/{key}/remove")

        self.assertEqual(self.library.queries.all(), [])

    def test_saving_without_changes_leaves_what_the_page_does_not_show(self):
        self.config["spec"]["audio"][1]["title"] = "Mine"
        before = deepcopy(self.config)
        self.client.post("/settings", data=FORM)

        self.assertEqual(self.config, before)
        self.assertNotIn("saved-key", self.path.read_text())

    def test_a_later_save_keeps_an_earlier_choice_after_a_restart(self):
        self.client.post("/settings", data={**FORM, "height": "720"})
        self.client.post("/settings", data={**FORM, "height": "720", "hdr": "1"})
        config = deepcopy(DEFAULTS)
        Settings(self.path, config)

        self.assertTrue(config["spec"]["hdr"])
        self.assertIn("720", config["spec"]["video"]["format"])

    def test_a_new_choice_of_streams_reads_them_again(self):
        key = self.add("series", 3, nrk_id="s", episodes=[EPISODE])
        self.client.post("/settings", data=FORM)
        self.assertEqual(self.library.queries.get(key)["episodes"], [EPISODE])
        self.client.post("/settings", data={
            **FORM, "height": "720", "surround": [], "tmdb_key": "new-key",
        })

        self.assertIsNone(self.library.queries.get(key)["episodes"][0]["streams"])
        self.assertEqual(self.library.specs.max_height(), 720)
        self.assertEqual(
            [track["channels"] for track in self.config["spec"]["audio"]], [2]
        )
        self.assertEqual(self.library.tmdb.api_key, "new-key")
        self.assertNotIn("new-key", self.client.get("/settings").text)


if __name__ == "__main__":
    unittest.main()
