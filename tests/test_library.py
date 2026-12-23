"""What happens to a query over time, with NRK, TMDB and the clock
replaced: searches, the background checks and the feed."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nrkarr.config import DEFAULTS
from nrkarr.http import FetchError
from nrkarr.library import Library
from nrkarr.queries import Queries, status

START = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
FAR = "2036-01-01T00:00:00+01:00"
MOVIE = "movie:38323"
SERIES = "series:457520"

MAMA = {
    "imdb_id": "tt0076340", "title": "Mama", "original_title": "Мама",
    "release_date": "1977-10-17", "runtime": 88,
    "alternative_titles": {"titles": [
        {"iso_3166_1": "GB", "title": "Rock'n Roll Wolf"},
        {"iso_3166_1": "NO", "title": "Med Grimm og gru"},
    ]},
}
LIS = {"original_name": "LIS", "first_air_date": "2026-04-11"}


def program(seconds=4912, start="2017-12-23T19:30:00+01:00", end=FAR, year=1981):
    return {
        "productionYear": year, "duration": {"seconds": seconds},
        "releaseDateOnDemand": "2003-12-26T13:25:00+01:00",
        "usageRights": {"from": {"date": start}, "to": {"date": end}},
    }


def episode(number, start="2026-04-11T06:01:00+02:00", state="available"):
    return {
        "prfId": f"MDRE{number}", "titles": {"title": f"{number}. Del"},
        "sequenceNumber": number, "durationInSeconds": 2400,
        "releaseDateOnDemand": start, "productionYear": 2026,
        "usageRights": {"from": {"date": start}, "to": {"date": FAR}},
        "availability": {"status": state},
    }


class Nrk:
    """NRK as it is at the moment; tests change it as time passes."""

    def __init__(self):
        self.programmes = {}
        self.series = {}
        self.unlisted = set()
        self.failing = False
        self.calls = []

    def _call(self, name, *arguments):
        self.calls.append((name, *arguments))

        if self.failing:
            raise FetchError("psapi is down", 503)

    def index(self):
        self._call("index")
        return [
            {"id": nrk_id, "title": title, "type": kind}
            for kind, entries in (
                ("programme", self.programmes), ("series", self.series)
            )
            for nrk_id, (title, _) in entries.items()
            if nrk_id not in self.unlisted
        ]

    def programs(self, query):
        self._call("programs", query)
        return [
            {"id": nrk_id, "title": title}
            for nrk_id, (title, _) in self.programmes.items()
        ]

    def search(self, query):
        self._call("search", query)
        return [
            {"url": f"serie/{slug}", "title": title}
            for slug, (title, _) in self.series.items()
        ]

    def program(self, prf_id):
        self._call("program", prf_id)
        return self.programmes.get(prf_id, (None, None))[1]

    def seasons(self, slug):
        self._call("seasons", slug)

        if slug not in self.series:
            raise FetchError("not found", 404)

        return [{"id": "1"}]

    def episodes(self, slug, season_id):
        self._call("episodes", slug)
        return self.series[slug][1]


class Tmdb:
    def __init__(self):
        self.movies = {38323: MAMA}
        self.shows = {457520: LIS}
        self.failing = False

    def _get(self, items, identifier):
        if self.failing:
            raise FetchError("TMDB is down")

        return items.get(identifier)

    def movie(self, tmdb_id):
        return self._get(self.movies, tmdb_id)

    def series(self, tvdb_id):
        return self._get(self.shows, tvdb_id)


class Skyhook:
    failing = False

    def title(self, tvdb_id):
        if self.failing:
            raise FetchError("timed out")

        return "Still Breathing"


STREAMS = {
    "video_codec": "H.264", "height": 1080, "range": "SDR",
    "bitrate": 8_000_000, "channels": 6,
}


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, event, title, body, kind="info"):
        self.sent.append(title)


class Specs:
    def __init__(self):
        self.found = STREAMS
        self.read = []

    def streams(self, prf_id):
        self.read.append(prf_id)
        return self.found


class LibraryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state.json"
        self.now = START
        self.nrk, self.tmdb = Nrk(), Tmdb()
        self.skyhook, self.specs = Skyhook(), Specs()
        self.notifier = Notifier()
        self.start()

    def start(self):
        """Also a restart: everything but the file is lost."""
        self.queries = Queries(self.path)
        self.library = Library(
            self.tmdb, self.nrk, self.skyhook, self.queries, self.specs,
            DEFAULTS["release"], DEFAULTS, self.notifier,
            clock=lambda: self.now,
        )

    def later(self, **wait):
        self.now += timedelta(**wait)
        self.nrk.calls.clear()
        self.library.tick()

    def search_movie(self):
        return self.library.search_movie(38323, str)

    def search_series(self, season=None, number=None):
        return self.library.search_series(457520, season, number, str)

    def feed(self, *kinds):
        return [
            release["guid"]
            for release in self.library.feed(kinds or ("series", "movie"), str)
        ]

    def called(self, name):
        return [call for call in self.nrk.calls if call[0] == name]


class MovieTest(LibraryTest):
    def test_search_finds_a_film_by_its_norwegian_title(self):
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        [found] = self.search_movie()

        self.assertEqual(found["title"], "Mama.1977.1080p.NRK.WEB-DL.DD5.1.H.264-Nrkarr")
        self.assertEqual((found["tmdb_id"], found["imdb"]), (38323, "0076340"))
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(self.feed("movie"), ["FBUA1"])
        self.assertEqual(self.feed("series"), [])

    def test_a_film_nrk_adds_later_turns_up_in_the_feed(self):
        self.assertEqual(self.search_movie(), [])
        self.start()
        self.later(days=400)
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.later(hours=1)

        self.assertEqual(self.feed(), ["FBUA1"])
        self.assertEqual(self.notifier.sent, ["Mama (1977) is on NRK"])

    def test_waiting_films_share_one_request(self):
        self.tmdb.movies = {number: MAMA for number in range(50)}

        for number in range(50):
            self.library.search_movie(number, str)

        self.later(hours=1)

        self.assertEqual(self.nrk.calls, [("index",)])

    def test_checking_by_hand_finds_a_title_and_tells_nobody(self):
        self.search_movie()
        self.assertIn("Med Grimm og gru", self.queries.get(MOVIE)["reason"])
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.library.check_now(MOVIE)

        self.assertEqual(self.feed(), ["FBUA1"])
        self.assertEqual(self.notifier.sent, [])

    def test_a_search_is_kept_when_tmdb_is_down(self):
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.tmdb.failing = True

        with self.assertRaises(FetchError):
            self.search_movie()

        self.tmdb.failing = False
        self.later(hours=1)

        self.assertEqual(self.feed(), ["FBUA1"])

    def test_a_found_film_survives_an_outage_at_both(self):
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.search_movie()
        self.tmdb.failing = self.nrk.failing = True
        self.later(days=8)

        self.assertEqual(len(self.search_movie()), 1)
        self.assertEqual(self.feed(), ["FBUA1"])

    def test_a_title_tmdb_gets_later_is_picked_up(self):
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.tmdb.movies[38323] = {**MAMA, "alternative_titles": {}}
        self.search_movie()
        self.tmdb.movies[38323] = MAMA
        self.later(days=6)
        self.assertEqual(self.feed(), [])
        self.later(days=1)

        self.assertEqual(self.feed(), ["FBUA1"])

    def test_a_programme_of_another_length_is_looked_at_once(self):
        self.search_movie()
        self.nrk.programmes["SHORT"] = ("Med Grimm og Gru", program(seconds=360))
        self.later(hours=1)
        self.assertEqual(self.called("program"), [("program", "SHORT")])
        self.later(hours=1)

        self.assertEqual(self.called("program"), [])
        self.assertEqual(self.feed(), [])
        self.assertIn(
            "6 min and the film's is 88 min", self.queries.get(MOVIE)["reason"]
        )

    def test_an_announced_film_is_offered_when_it_is_out(self):
        coming = program(start="2026-12-24T06:00:00+01:00")
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", coming)
        self.nrk.unlisted.add("FBUA1")
        self.assertEqual(self.search_movie(), [])
        self.later(hours=1)
        self.assertEqual(self.called("program"), [])
        self.assertEqual(self.notifier.sent, [])

        self.now = datetime(2026, 12, 24, 5, 1, tzinfo=timezone.utc)
        self.library.tick()
        self.later(days=1)

        self.assertEqual(self.feed(), ["FBUA1"])
        self.assertEqual(self.notifier.sent, ["Mama (1977) is on NRK"])

    def test_a_film_that_leaves_nrk_waits_for_its_return(self):
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.search_movie()
        del self.nrk.programmes["FBUA1"]
        self.later(hours=1)
        self.assertEqual(self.feed(), [])
        self.assertEqual(status(self.queries.get(MOVIE)), "waiting")
        self.nrk.programmes["FBUA2"] = ("Med Grimm og Gru", program())
        self.later(hours=1)

        self.assertEqual(self.feed(), ["FBUA2"])

    def test_a_film_is_out_of_the_feed_the_moment_its_rights_end(self):
        ends = program(end="2026-12-20T13:30:00+01:00")
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", ends)
        self.search_movie()
        self.now += timedelta(minutes=31)

        self.assertEqual(self.feed(), [])


class GrabTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.nrk.programmes["FBUA1"] = ("Med Grimm og Gru", program())
        self.search_movie()
        self.library.grabbed("FBUA1")

    def test_a_grabbed_film_is_listed_30_days_without_being_checked(self):
        self.later(days=29)
        self.assertEqual(self.nrk.calls, [])
        self.assertEqual(self.feed(), ["FBUA1"])
        self.later(days=1)

        self.assertEqual(self.feed(), [])
        self.assertIsNone(self.queries.get(MOVIE))

    def test_a_new_search_starts_it_over(self):
        self.later(days=29)
        self.assertEqual(len(self.search_movie()), 1)
        self.later(days=5)

        self.assertEqual(self.feed(), ["FBUA1"])


class SeriesTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.nrk.series["lis"] = ("LIS", [episode(1), episode(2)])

    def test_search_is_named_for_sonarr_and_can_be_narrowed(self):
        self.assertEqual(len(self.search_series()), 2)
        [found] = self.search_series(1, 2)

        self.assertEqual(
            found["title"],
            "Still.Breathing.S01E02.Del.1080p.NRK.WEB-DL.DD5.1.H.264-Nrkarr",
        )

    def test_sonarrs_title_outlives_a_skyhook_outage(self):
        self.search_series()
        self.skyhook.failing = True
        self.later(days=7)

        self.assertEqual(self.queries.get(SERIES)["title"], "Still Breathing")

    def test_a_series_nrk_adds_later_turns_up_in_the_feed(self):
        lis = self.nrk.series.pop("lis")
        self.assertEqual(self.search_series(), [])
        self.nrk.series["lis"] = lis
        self.later(hours=1)

        self.assertEqual(sorted(self.feed()), ["MDRE1", "MDRE2"])

    def test_an_announced_episode_is_looked_for_when_it_is_due(self):
        due = "2026-12-20T18:00:00+01:00"
        self.nrk.series["lis"][1].append(episode(3, due, "coming"))
        self.search_series()
        self.later(hours=4)
        self.assertEqual(self.called("seasons"), [])

        self.nrk.series["lis"][1][2] = episode(3, due)
        self.later(hours=1, minutes=1)

        self.assertEqual(self.feed()[0], "MDRE3")

    def test_a_late_episode_is_looked_for_every_hour(self):
        due = "2026-12-20T14:00:00+01:00"
        self.nrk.series["lis"][1].append(episode(3, due, "coming"))
        self.search_series()

        for _ in range(3):
            self.later(hours=1, minutes=1)
            self.assertEqual(len(self.called("seasons")), 1)

    def test_an_unannounced_episode_is_found_within_a_day(self):
        self.search_series()
        self.nrk.series["lis"][1].append(episode(3, "2026-12-20T14:00:00+01:00"))
        self.later(hours=23)
        self.assertNotIn("MDRE3", self.feed())
        self.later(hours=1)

        self.assertIn("MDRE3", self.feed())

    def test_a_grab_does_not_retire_a_series(self):
        self.search_series()
        self.library.grabbed("MDRE1")
        self.later(days=31)

        self.assertEqual(len(self.feed()), 2)

    def test_a_missing_season_page_does_not_lose_the_series(self):
        self.search_series()

        def missing(slug, season_id):
            raise FetchError("not found", 404)

        self.nrk.episodes = missing
        self.later(days=1)

        self.assertEqual(len(self.feed()), 2)

    def test_a_title_nrks_index_leaves_out_is_searched_for_daily(self):
        self.tmdb.shows[457520] = {**LIS, "original_name": "Šoul"}
        self.search_series()
        self.nrk.series["soul"] = ("Šoul", [episode(9)])
        self.nrk.unlisted.add("soul")
        self.later(hours=2)
        self.assertEqual(self.called("search"), [])
        self.later(hours=22)

        self.assertEqual(self.feed(), ["MDRE9"])

    def test_old_episodes_of_a_series_found_late_are_dated_as_new(self):
        """Sonarr has never been told of them, and by NRK's date they
        could fall below the feed's limit."""
        lis = self.nrk.series.pop("lis")
        self.search_series()
        self.nrk.series["lis"] = lis
        self.later(hours=1)
        [first, _] = self.library.feed(["series"], str)

        self.assertIn("20 Dec 2026", first["published"])

    def test_the_feed_is_newest_first_by_date_not_by_weekday(self):
        self.nrk.series["lis"] = ("LIS", [
            episode(1, "2023-12-20T06:00:00+01:00"),   # a Wednesday
            episode(2, "2026-12-15T06:00:00+01:00"),   # a Tuesday
            episode(3, "2026-12-18T06:00:00+01:00"),   # a Friday
        ])
        self.search_series()

        self.assertEqual(self.feed(), ["MDRE3", "MDRE2", "MDRE1"])


class StreamsTest(LibraryTest):
    def setUp(self):
        super().setUp()
        self.nrk.series["lis"] = ("LIS", [episode(1)])

    def test_each_programme_is_read_once(self):
        self.specs.found = {**STREAMS, "video_codec": "HEVC", "channels": 2}
        self.search_series()
        self.later(days=3)

        self.assertEqual(self.specs.read, ["MDRE1"])
        self.assertIn(".AAC2.0.HEVC-", self.library.feed(["series"], str)[0]["title"])

    def test_an_unreadable_one_is_retried_hourly_not_every_minute(self):
        self.specs.found = None
        [found] = self.search_series()
        self.assertIn(".AAC2.0.H.264-", found["title"])

        for _ in range(59):
            self.later(minutes=1)

        self.assertEqual(len(self.specs.read), 1)
        self.later(minutes=1)
        self.assertEqual(len(self.specs.read), 2)

    def test_streams_an_older_version_stored_are_read_again(self):
        self.search_series()
        old = {
            **self.queries.get(SERIES)["episodes"][0],
            "streams": {"video_codec": "HEVC", "channels": 2},
        }
        self.queries.update(SERIES, episodes=[old])
        self.later(minutes=1)

        self.assertIn(".DD5.1.H.264-", self.library.feed(["series"], str)[0]["title"])

    def test_name_and_size_follow_the_streams(self):
        [large] = self.search_series()
        self.queries.update(SERIES, episodes=[{
            **self.queries.get(SERIES)["episodes"][0],
            "streams": {
                **STREAMS, "height": 720, "range": "HLG",
                "bitrate": 2_000_000, "channels": 1,
            },
        }])
        [small] = self.library.feed(["series"], str)

        self.assertIn(".720p.NRK.WEB-DL.AAC1.0.HLG.H.264-", small["title"])
        self.assertEqual(large["size"], 4 * small["size"])


if __name__ == "__main__":
    unittest.main()
