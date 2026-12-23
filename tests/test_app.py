"""The routes through create_app, with the network replaced: the
search must return a feed, and the NZB must carry the built spec."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

from nrkarr.app import _feeds, _imdb_id, create_app
from nrkarr.config import DEFAULTS, merge
from nrkarr.settings import Settings

EPISODE = {
    "prfId": "MDRE1", "titles": {"title": "1. Pilot"}, "sequenceNumber": 1,
    "durationInSeconds": 2400, "releaseDateOnDemand": "2026-04-11T06:01:00+02:00",
    "productionYear": 2026, "availability": {"status": "available"},
}


HIT = {"id": "show", "title": "Show", "url": "serie/show"}
SHOW = {"original_name": "Show", "first_air_date": "2026-04-11"}


class RouteTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = merge(DEFAULTS, {
            "server": {"api_key": "k", "state": str(Path(directory.name) / "state.json")},
        })
        self.app = create_app(
            config, Settings(Path(directory.name) / "settings.json", config)
        )
        self.client = self.app.test_client()

        for target, value in {
            "Tmdb.series": SHOW,
            "Skyhook.title": "Show",
            "Psapi.search": [HIT],
            "Psapi.seasons": [{"id": "1"}],
            "Psapi.episodes": [EPISODE],
            "SpecBuilder.streams": {
                "video_codec": "HEVC", "height": 720, "range": "SDR",
                "bitrate": 5_000_000, "channels": 6,
            },
        }.items():
            replaced = patch(f"nrkarr.app.{target}", return_value=value)
            replaced.start()
            self.addCleanup(replaced.stop)

    def test_tvsearch_returns_one_release_per_episode(self):
        response = self.client.get("/api?t=tvsearch&tvdbid=1&season=1&ep=1&apikey=k")

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        titles = [t.text for t in ElementTree.fromstring(response.data).iter("title")][1:]
        self.assertEqual(titles, ["Show.S01E01.Pilot.720p.NRK.WEB-DL.DD5.1.HEVC-Nrkarr"])

    def test_an_rss_poll_gets_the_kind_it_asks_for(self):
        self.client.get("/api?t=tvsearch&tvdbid=1&apikey=k")
        series = self.client.get("/api?t=tvsearch&apikey=k&cat=5000&offset=0&limit=100")
        movies = self.client.get("/api?t=movie&apikey=k&cat=2000&offset=0&limit=100")

        self.assertIn(b"<item>", series.data)
        self.assertEqual(movies.status_code, 200)
        self.assertNotIn(b"<item>", movies.data)

    def test_a_text_query_without_tvdbid_returns_nothing_not_the_feed(self):
        self.client.get("/api?t=tvsearch&tvdbid=1&apikey=k")          # populates the feed
        response = self.client.get("/api?t=tvsearch&q=Some+Title&season=18&ep=10&apikey=k")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"<item>", response.data)

    def test_an_imdbid_alone_finds_the_film_and_a_grab_retires_it(self):
        film = {
            "title": "Mama", "original_title": "Med Grimm og Gru",
            "release_date": "1977-10-17", "runtime": 88,
            "imdb_id": "tt0076340",
        }
        programme = {
            "duration": {"seconds": 4912},
            "usageRights": {"from": {"date": "2017-12-23T19:30:00+01:00"}},
        }

        with patch("nrkarr.app.Tmdb.find_movie_by_imdb_id", return_value=38323), \
             patch("nrkarr.app.Tmdb.movie", return_value=film), \
             patch("nrkarr.app.Psapi.programs", return_value=[{"id": "FBUA1", "title": "Med Grimm og Gru"}]), \
             patch("nrkarr.app.Psapi.program", return_value=programme), \
             patch("nrkarr.app.SpecBuilder.build", return_value={"url": "u", "name": "Mama (1977)"}):
            response = self.client.get("/api?t=movie&imdbid=0076340&apikey=k")
            link = ElementTree.fromstring(response.data).find(".//item/link").text
            before = self.client.get("/health").json["queries"]
            self.client.get(urlsplit(link).path)

        self.assertIn(b'name="tmdbid" value="38323"', response.data)
        self.assertEqual(before, {"movie_found": 1})
        self.assertEqual(self.client.get("/health").json["queries"], {"movie_grabbed": 1})

    def test_caps_advertise_movie_search(self):
        caps = ElementTree.fromstring(self.client.get("/api?t=caps").data)

        self.assertEqual(caps.find(".//movie-search").get("available"), "yes")
        self.assertIsNotNone(caps.find(".//category[@id='2000']"))

    def test_nzb_carries_the_spec_the_builder_made(self):
        from nrkarr.releases import encode_token

        with patch("nrkarr.app.SpecBuilder.build", return_value={"url": "u", "name": "Show - S01E01 - Pilot", "video": {"format": "bestvideo"}}):
            response = self.client.get(f"/nzb/{encode_token('MDRE1', 'Show - S01E01 - Pilot')}")

        self.assertEqual(response.status_code, 200)
        root = ElementTree.fromstring(response.data)
        spec = next(m.text for m in root.iter() if m.get("type") == "ytdlpspec")
        self.assertEqual(json.loads(spec)["video"], {"format": "bestvideo"})

    def test_wrong_key(self):
        self.assertEqual(self.client.get("/api?t=tvsearch&tvdbid=1&apikey=wrong").status_code, 401)


class ArgumentTest(unittest.TestCase):
    def test_a_plain_search_goes_by_its_categories(self):
        self.assertEqual(_feeds("search", "2000,2040"), {"movie"})
        self.assertEqual(_feeds("search", "5000"), {"series"})
        self.assertEqual(_feeds("search", ""), {"series", "movie"})

    def test_takes_an_imdbid_bare_or_prefixed(self):
        self.assertEqual(_imdb_id("0076340"), "tt0076340")
        self.assertEqual(_imdb_id("tt0076340"), "tt0076340")
        self.assertIsNone(_imdb_id(""))
