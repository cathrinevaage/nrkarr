"""The routes through create_app, with the network replaced: the
search must return a feed, and the NZB must carry the built spec."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from nrkarr.app import create_app
from nrkarr.config import DEFAULTS, merge
from nrkarr.resolve import ResolvedSeries

EPISODE = {
    "prfId": "MDRE1", "titles": {"title": "1. Pilot"}, "sequenceNumber": 1,
    "durationInSeconds": 2400, "releaseDateOnDemand": "2026-04-11T06:01:00+02:00",
    "productionYear": 2026, "availability": {"status": "available"},
}


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        config = merge(DEFAULTS, {
            "server": {"api_key": "k", "state": str(Path(self.directory.name) / "known.json")},
        })
        self.client = create_app(config).test_client()

    def tearDown(self):
        self.directory.cleanup()

    def test_tvsearch_returns_one_release_per_episode(self):
        with patch("nrkarr.app.Resolver.resolve", return_value=ResolvedSeries(1, "show", "Show")), \
             patch("nrkarr.app.Psapi.seasons", return_value=[{"id": "1", "type": "season", "status": "playable"}]), \
             patch("nrkarr.app.Psapi.episodes", return_value=[EPISODE]), \
             patch("nrkarr.app.SpecBuilder.codec_label", return_value="HEVC"):
            response = self.client.get("/api?t=tvsearch&tvdbid=1&season=1&ep=1&apikey=k")

        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        titles = [t.text for t in ElementTree.fromstring(response.data).iter("title")][1:]
        self.assertEqual(titles, ["Show.S01E01.Pilot.1080p.NRK.WEB-DL.DD5.1.HEVC-Nrkarr"])

    def test_codec_falls_back_to_config_when_the_master_is_unreadable(self):
        with patch("nrkarr.app.Resolver.resolve", return_value=ResolvedSeries(1, "show", "Show")), \
             patch("nrkarr.app.Psapi.seasons", return_value=[{"id": "1", "type": "season", "status": "playable"}]), \
             patch("nrkarr.app.Psapi.episodes", return_value=[EPISODE]), \
             patch("nrkarr.app.SpecBuilder.codec_label", return_value=None):
            response = self.client.get("/api?t=tvsearch&tvdbid=1&season=1&ep=1&apikey=k")

        self.assertIn(b"DD5.1.H.264-Nrkarr", response.data)

    def test_rss_after_a_search_lists_the_remembered_series(self):
        with patch("nrkarr.app.Resolver.resolve", return_value=ResolvedSeries(1, "show", "Show")), \
             patch("nrkarr.app.Psapi.seasons", return_value=[{"id": "1", "type": "season", "status": "playable"}]), \
             patch("nrkarr.app.Psapi.episodes", return_value=[EPISODE]):
            self.client.get("/api?t=tvsearch&tvdbid=1&apikey=k")
            response = self.client.get("/api?t=tvsearch&apikey=k")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"<item>", response.data)

    def test_rss_is_newest_first_by_date_not_by_weekday(self):
        dates = {
            1: "2023-12-20T06:00:00+01:00",   # a Wednesday
            2: "2026-12-15T06:00:00+01:00",   # a Tuesday
            3: "2026-12-18T06:00:00+01:00",   # a Friday
            4: None,
        }
        episodes = [
            {**EPISODE, "prfId": f"MDRE{number}", "sequenceNumber": number,
             "releaseDateOnDemand": date}
            for number, date in dates.items()
        ]

        with patch("nrkarr.app.Resolver.resolve", return_value=ResolvedSeries(1, "show", "Show")), \
             patch("nrkarr.app.Psapi.seasons", return_value=[{"id": "1", "type": "season", "status": "playable"}]), \
             patch("nrkarr.app.Psapi.episodes", return_value=episodes), \
             patch("nrkarr.app.SpecBuilder.codec_label", return_value=None):
            self.client.get("/api?t=tvsearch&tvdbid=1&apikey=k")
            response = self.client.get("/api?t=tvsearch&apikey=k")

        guids = [guid.text for guid in ElementTree.fromstring(response.data).iter("guid")]
        self.assertEqual(guids, ["MDRE3", "MDRE2", "MDRE1", "MDRE4"])

    def test_a_text_query_without_tvdbid_returns_nothing_not_the_feed(self):
        with patch("nrkarr.app.Resolver.resolve", return_value=ResolvedSeries(1, "show", "Show")), \
             patch("nrkarr.app.Psapi.seasons", return_value=[{"id": "1", "type": "season", "status": "playable"}]), \
             patch("nrkarr.app.Psapi.episodes", return_value=[EPISODE]), \
             patch("nrkarr.app.SpecBuilder.codec_label", return_value=None):
            self.client.get("/api?t=tvsearch&tvdbid=1&apikey=k")          # populates the feed
            fallback = self.client.get("/api?t=tvsearch&q=Some+Title&season=18&ep=10&apikey=k")
            bare = self.client.get("/api?t=tvsearch&apikey=k&cat=5000&offset=0&limit=100")

        self.assertEqual(fallback.status_code, 200)
        self.assertNotIn(b"<item>", fallback.data)
        self.assertIn(b"<item>", bare.data)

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
