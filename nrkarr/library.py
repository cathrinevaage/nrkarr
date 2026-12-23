"""Finds what Sonarr and Radarr have asked for, and keeps looking.

A search stores the query before looking anything up, so a failure at
NRK or TMDB only delays it. tick() then does whatever is due:

- hourly, fetch NRK's index once and look for every waiting title;
- daily, and when an announced episode is due, check a found series;
- weekly, read the titles again from TMDB and Skyhook.

The feed is built from what is stored, and makes no requests.
"""

import logging
import unicodedata
from datetime import datetime, timedelta, timezone

from . import notify, releases, resolve
from .http import FetchError
from .newznab import published_at
from .psapi import (
    has_ended,
    is_available,
    is_coming,
    is_on_demand,
    rights_end,
    rights_start,
)
from .queries import status
from .tmdb import nrk_titles, original_title, release_year

log = logging.getLogger(__name__)

FEED_LIMIT = 100
RETRY = timedelta(hours=1)
# NRK gives the minute an episode is due; look just after it.
MARGIN = timedelta(minutes=1)
INDEX_TYPES = {"series": "series", "movie": "programme"}
KEPT_EPISODE_FIELDS = (
    "prfId", "titles", "sequenceNumber", "durationInSeconds",
    "releaseDateOnDemand", "usageRights",
)
KEPT_PROGRAM_FIELDS = (
    "productionYear", "duration", "releaseDateOnDemand", "usageRights",
)


def utc_now():
    return datetime.now(timezone.utc)


class Library:
    def __init__(
        self, tmdb, psapi, skyhook, queries, specs, labels, config, notifier,
        clock=utc_now,
    ):
        self.tmdb = tmdb
        self.psapi = psapi
        self.skyhook = skyhook
        self.queries = queries
        self.specs = specs
        self.labels = labels
        self.notifier = notifier
        self.clock = clock
        self.config = config
        self.index_due = None
        self.index_checked_at = None
        self.index_failure = None
        # prfId -> when to try again to read streams that failed.
        self.stream_retries = {}

    # Read each time, as they can be changed in the web UI.

    @property
    def reuse(self):
        return timedelta(seconds=self.config["cache"]["ttl"])

    @property
    def index_every(self):
        return timedelta(minutes=self.config["schedule"]["index_minutes"])

    @property
    def series_every(self):
        return timedelta(hours=self.config["schedule"]["series_hours"])

    @property
    def titles_every(self):
        return timedelta(days=self.config["schedule"]["titles_days"])

    @property
    def grabbed_for(self):
        return timedelta(days=self.config["schedule"]["grabbed_days"])

    # The web UI

    def check_now(self, key):
        """Look at NRK for one title, whatever is due. Raises FetchError."""
        if status(self.queries.get(key)) == "waiting":
            self._refresh_titles(key)
            self._search_nrk(key)
        else:
            self._check_found(key)

    def forget_streams(self):
        """Read them all again: other settings pick other streams."""
        self.stream_retries = {}

        with self.queries.lock:
            for key, query in self.queries.all():
                field = "program" if query["kind"] == "movie" else "episodes"
                items = [{**item, "streams": None} for item in _items(query)]

                if items:
                    self.queries.update(
                        key, **{field: items[0] if field == "program" else items}
                    )

    def _explain(self, key, reason):
        """Why a title is still waiting, for the web UI."""
        self._note(key, "reason", reason)

    def _note(self, key, field, text):
        """Writes the file only when there is something new to say."""
        query = self.queries.get(key)

        if query and query.get(field) != text:
            self.queries.update(key, **{field: text})

    # Searches

    def search_series(self, tvdb_id, season, episode, download_url):
        """Releases for a series Sonarr asks about. Raises FetchError
        when NRK or TMDB fails before the series has been found; after
        that, what was last seen is served instead."""
        key = self.queries.ensure("series", tvdb_id)
        self._prepare(key)

        if self.queries.get(key).get("nrk_id"):
            self._guarded(key, self._check_series_if_old)
        else:
            self._search_nrk(key)

        wanted = [
            stored
            for stored in self.queries.get(key).get("episodes", [])
            if season is None or stored["season"] == season
            if episode is None or stored["sequenceNumber"] == episode
        ]

        return self._named(key, wanted, download_url)

    def search_movie(self, tmdb_id, download_url):
        """The release for a film Radarr asks about. Asking again for a
        grabbed film starts it over."""
        key = self.queries.ensure("movie", tmdb_id)
        self.queries.update(key, grabbed_at=None)
        self._prepare(key)

        if self.queries.get(key).get("nrk_id"):
            self._guarded(key, self._check_movie)

        if not self.queries.get(key).get("nrk_id"):
            self._search_nrk(key)

        program = self.queries.get(key).get("program")

        return self._named(key, [program] if program else [], download_url)

    def tmdb_id_for(self, imdb_id):
        """The tmdbid behind an imdbid, or None when TMDB has none."""
        for _, query in self.queries.all():
            if query["kind"] == "movie" and query.get("imdb_id") == imdb_id:
                return query["id"]

        return self.tmdb.find_movie_by_imdb_id(imdb_id)

    def grabbed(self, prf_id):
        """An NZB was fetched. A film stays in the feed for a while,
        in case the download is lost on the way; a series goes on."""
        for key, query in self.queries.all():
            if query["kind"] == "movie" and query.get("nrk_id") == prf_id:
                self.queries.update(key, grabbed_at=self.clock().isoformat())

    def original_language(self, prf_id):
        """TMDB's language for what a programme belongs to."""
        return next(
            (
                query.get("original_language")
                for _, query in self.queries.all()
                if any(item["prfId"] == prf_id for item in _items(query))
            ),
            None,
        )

    def _prepare(self, key):
        query = self.queries.get(key)

        if query.get("titles") and not self._is_due(query, "titles_due"):
            return

        try:
            self._refresh_titles(key)
        except FetchError as error:
            # Old titles do until the next try; without any there is
            # nothing to look for.
            if not query.get("titles") and not query.get("nrk_id"):
                raise

            log.warning("%s: titles not refreshed: %s", key, error)

    def _named(self, key, items, download_url):
        """Releases for some of a query's episodes, or its film, once
        the codecs that go in their names are known."""
        now = self.clock()
        self._read_streams(key, [
            item["prfId"] for item in items if _is_offered(item, now)
        ])
        wanted = {item["prfId"] for item in items}

        return [
            release
            for release in self._releases(self.queries.get(key), download_url)
            if release["guid"] in wanted
        ]

    # The feed

    def feed(self, kinds, download_url):
        """What is on NRK now of everything asked for, newest first."""
        found = [
            release
            for _, query in self.queries.all()
            if query["kind"] in kinds
            for release in self._releases(query, download_url)
        ]

        return sorted(found, key=published_at, reverse=True)[:FEED_LIMIT]

    def _releases(self, query, download_url):
        now = self.clock()

        if not query.get("nrk_id") or not query.get("title"):
            return []

        if query["kind"] == "movie":
            program = query.get("program")

            if not program or not _is_offered(program, now):
                return []

            return [releases.build_movie(query, self._labels(program), download_url)]

        return [
            releases.build_episode(query, episode, self._labels(episode), download_url)
            for episode in query.get("episodes", [])
            if _is_offered(episode, now)
        ]

    def _labels(self, item):
        streams = item.get("streams")

        if not _is_current(streams):
            return self.labels

        audio = {1: "mono_audio_codec", 6: "surround_audio_codec"}

        return {
            **self.labels,
            "resolution": f"{streams['height']}p",
            "video_codec": streams["video_codec"],
            "audio_codec": self.labels[
                audio.get(streams["channels"], "audio_codec")
            ],
            "hdr": "" if streams["range"] == "SDR" else streams["range"],
            "bitrate_mbps": streams["bitrate"] / 1_000_000,
        }

    def _read_streams(self, key, prf_ids):
        """Read each programme's streams once, and store them."""
        query = self.queries.get(key)
        missing = {
            item["prfId"]
            for item in _items(query)
            if item["prfId"] in prf_ids and not _is_current(item.get("streams"))
        }
        streams = {prf_id: self._streams(prf_id) for prf_id in missing}

        if not any(streams.values()):
            return

        # Read again: a check may have replaced the items meanwhile.
        with self.queries.lock:
            query = self.queries.get(key)
            updated = [
                {
                    **item,
                    "streams": streams.get(item["prfId"]) or item.get("streams"),
                }
                for item in _items(query or {"kind": "series"})
            ]

            if not updated:
                return

            if query["kind"] == "movie":
                self.queries.update(key, program=updated[0])
            else:
                self.queries.update(key, episodes=updated)

    def _streams(self, prf_id):
        """The codecs, or None when they cannot be read. That is not
        tried again for an hour."""
        now = self.clock()
        self.stream_retries = {
            failed: retry_at
            for failed, retry_at in self.stream_retries.items()
            if retry_at > now
        }

        if prf_id in self.stream_retries:
            return None

        try:
            streams = self.specs.streams(prf_id)
        except FetchError as error:
            log.warning("%s: streams unknown: %s", prf_id, error)
            streams = None

        if streams is None:
            self.stream_retries[prf_id] = now + RETRY

        return streams

    # Background checks

    def run(self, stop):
        """Check for due work every minute until stop is set."""
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("background check failed")

            stop.wait(60)

    def tick(self):
        self._forget_grabbed()
        self._each_due("titles_due", self._refresh_titles)
        self._check_index()
        self._each_due("check_due", self._check_found)
        self._read_feed_streams()

    def _each_due(self, field, check):
        for key, query in self.queries.all():
            if status(query) == "grabbed" or not self._is_due(query, field):
                continue

            if field == "check_due" and status(query) != "found":
                continue

            self._guarded(key, check)

    def _is_due(self, query, field):
        """A time never set is due."""
        if field == "titles_due" and "original_language" not in query:
            return True

        due = query.get(field)

        return due is None or datetime.fromisoformat(due) <= self.clock()

    def _forget_grabbed(self):
        for key, query in self.queries.all():
            grabbed_at = query.get("grabbed_at")

            if grabbed_at is None:
                continue

            if datetime.fromisoformat(grabbed_at) + self.grabbed_for <= self.clock():
                log.info("%s: grabbed long ago, forgotten", key)
                self.queries.forget(key)

    def _read_feed_streams(self):
        for kind in INDEX_TYPES:
            listed = {
                release["guid"] for release in self.feed([kind], lambda token: token)
            }

            for key, query in self.queries.all():
                if query["kind"] == kind:
                    self._read_streams(key, listed)

    # Titles

    def _refresh_titles(self, key):
        # Set first, so that a failure is retried in an hour.
        query = self.queries.get(key)
        self.queries.update(
            key,
            titles_due=self._from_now(RETRY),
            original_language=query.get("original_language"),
        )
        is_movie = query["kind"] == "movie"
        details = (
            self.tmdb.movie(query["id"]) if is_movie
            else self.tmdb.series(query["id"])
        )
        self.queries.update(key, titles_due=self._from_now(self.titles_every))

        if details is None:
            log.info("%s: unknown to TMDB", key)
            self._explain(key, "TMDB does not know it.")
            return

        fields = {
            "titles": nrk_titles(details),
            "year": release_year(details),
            "original_language": details.get("original_language"),
            # What was rejected may fit what TMDB says now.
            "rejected": [],
        }

        if is_movie:
            fields["title"] = details.get("title") or original_title(details)
            fields["runtime"] = details.get("runtime") or None
            fields["imdb_id"] = details.get("imdb_id") or ""
        else:
            fields["title"] = (
                self._sonarr_title(key, query)
                or query.get("title")
                or original_title(details)
            )

        self.queries.update(key, **fields)

    def _sonarr_title(self, key, query):
        """Sonarr refuses to import a name it does not know, so
        releases carry its title and not NRK's."""
        try:
            return self.skyhook.title(query["id"])
        except FetchError as error:
            log.warning("%s: no title from Skyhook: %s", key, error)
            self.queries.update(key, titles_due=self._from_now(RETRY))
            return None

    # Waiting queries

    def _search_nrk(self, key, in_search=True):
        """Ask NRK's search for each title. Unlike the index, it also
        knows titles that are announced but not out."""
        query = self.queries.get(key)
        search = self.psapi.programs if query["kind"] == "movie" else self.psapi.search
        titles = query.get("titles") or []
        hits = [hit for title in titles for hit in search(title)]
        self.queries.update(key, searched_at=self.clock().isoformat())
        self._match(key, resolve.exact_matches(hits, titles), in_search=in_search)

    def _check_index(self):
        """One request, however many titles are waiting."""
        now = self.clock()

        if self.index_due is not None and now < self.index_due:
            return

        self.index_due = now + self.index_every
        waiting = [
            (key, query) for key, query in self.queries.all()
            if status(query) == "waiting" and query.get("titles")
        ]
        films = [
            (key, query) for key, query in self.queries.all()
            if status(query) == "found" and query["kind"] == "movie"
            # The index leaves out films that are announced but not out.
            and (query.get("program") or {}).get("available")
        ]

        if not waiting and not films:
            return

        try:
            index = self.psapi.index()
        except FetchError as error:
            log.warning("index check failed, trying again later: %s", error)
            self.index_failure = str(error)
            return

        self.index_checked_at = now
        self.index_failure = None

        by_title = {}

        for entry in index:
            title = (entry.get("type"), entry.get("title", "").strip().casefold())
            by_title.setdefault(title, []).append(entry["id"])

        ids = {entry["id"] for entry in index}

        for key, query in waiting:
            self._look_in_index(key, query, by_title)

        for key, query in films:
            if query["nrk_id"] not in ids:
                self._guarded(key, self._check_movie)

    def _look_in_index(self, key, query, by_title):
        kind = INDEX_TYPES[query["kind"]]
        matches = list(dict.fromkeys(
            nrk_id
            for title in query["titles"]
            for nrk_id in by_title.get((kind, title.casefold()), [])
            if nrk_id not in query.get("rejected", [])
        ))

        if matches:
            self._guarded(key, lambda key: self._match(key, matches, reject=True))
        elif self._needs_search(query):
            self._guarded(
                key, lambda key: self._search_nrk(key, in_search=False)
            )
        elif not query.get("rejected"):
            self._explain(key, _no_such_title(query["titles"]))

    def _needs_search(self, query):
        """NRK's index leaves out titles starting with letters like Á
        and Š, so those are searched for once a day."""
        if not any(_is_left_out(title) for title in query["titles"]):
            return False

        searched_at = query.get("searched_at")

        return (
            searched_at is None
            or datetime.fromisoformat(searched_at) + timedelta(days=1) <= self.clock()
        )

    def _guarded(self, key, check):
        try:
            check(key)
        except FetchError as error:
            log.warning("%s: %s", key, error)
            self._note(key, "failure", str(error))
        else:
            self._note(key, "failure", None)

    def _match(self, key, nrk_ids, reject=False, in_search=False):
        """Settle on one of the NRK titles, if one is right. With
        reject, those that are not are left alone until the titles are
        refreshed. in_search says the app is waiting for the answer."""
        query = self.queries.get(key)

        if not nrk_ids:
            log.info("%s: nothing on NRK titled exactly %s", key, query.get("titles"))

            if query.get("titles"):
                self._explain(key, _no_such_title(query["titles"]))

            return

        picked = (
            self._match_movie(key, query, nrk_ids) if query["kind"] == "movie"
            else self._match_series(key, query, nrk_ids)
        )

        if picked:
            self.queries.update(key, found_in_search=in_search, reason=None)
            log.info("%s -> %s (%s)", key, picked, query.get("title"))

            # In a search, the app that asked has the answer already.
            if not in_search:
                self._announce(key)
        else:
            log.info("%s: none of %s is it", key, ", ".join(nrk_ids))

            if reject:
                self.queries.update(
                    key, rejected=[*query.get("rejected", []), *nrk_ids]
                )

    def _announce(self, key):
        query = self.queries.get(key)
        is_out = any(item["available"] for item in _items(query))
        kind = "program" if query["kind"] == "movie" else "serie"
        year = f" ({query['year']})" if query.get("year") else ""
        self.notifier.send(
            notify.TITLE_FOUND,
            f"{query.get('title')}{year} is {'on' if is_out else 'announced on'} NRK",
            f"https://tv.nrk.no/{kind}/{query['nrk_id']}",
        )

    def _match_movie(self, key, query, prf_ids):
        # Radarr cannot match a release name without a year.
        if query.get("year") is None:
            self._explain(key, "TMDB has no release year for it.")
            return None

        now = self.clock()
        programs = {prf_id: self.psapi.program(prf_id) for prf_id in prf_ids}
        current = {
            prf_id: program for prf_id, program in programs.items()
            if program and rights_start(program) and not has_ended(program, now)
        }
        out_now = {
            prf_id: program for prf_id, program in current.items()
            if is_on_demand(program, now)
        }
        # One that is out goes before one that is only announced.
        picked = (
            resolve.pick_movie(out_now, query.get("runtime"), query["year"])
            or resolve.pick_movie(current, query.get("runtime"), query["year"])
        )

        if picked:
            self.queries.update(key, nrk_id=picked, found_at=self.clock().isoformat())
            self._store_program(key, picked, current[picked])
        else:
            self._explain(key, resolve.why_no_movie(
                current, query.get("runtime"), query["year"]
            ))

        return picked

    def _match_series(self, key, query, slugs):
        # psapi's search also returns series that have left NRK.
        current = [slug for slug in slugs if self._seasons(slug)]

        if not current:
            self._explain(key, "NRK had it, but it has no episodes there now.")
            return None

        picked = resolve.pick_series(
            current, query.get("year"), self._production_year
        )

        if picked:
            self.queries.update(key, nrk_id=picked, found_at=self.clock().isoformat())
            self._check_series(key)
        else:
            self._explain(key, (
                f"NRK has {len(current)} series with this title, and not exactly "
                f"one of them is from {query.get('year') or 'a known year'}."
            ))

        return picked

    def _seasons(self, slug):
        """None at all once the series has left NRK."""
        try:
            return self.psapi.seasons(slug)
        except FetchError as error:
            if error.status == 404:
                return []

            raise

    def _production_year(self, slug):
        """Neither the index nor a search hit has a year; episodes do."""
        first = min(self.psapi.seasons(slug), key=lambda season: int(season["id"]))
        episodes = self.psapi.episodes(slug, first["id"])

        return episodes[0].get("productionYear") if episodes else None

    # Found queries

    def _check_found(self, key):
        if self.queries.get(key)["kind"] == "movie":
            self._check_movie(key)
        else:
            self._check_series(key)

    def _wait_again(self, key):
        log.info("%s: gone from NRK, waiting again", key)
        self.queries.update(
            key, nrk_id=None, found_at=None, program=None, episodes=[],
            check_due=None, checked_at=None, found_in_search=None,
            reason="It has left NRK.",
        )

    def _check_movie(self, key):
        """Read the film's rights window again: NRK moves dates, and
        takes films down early."""
        self.queries.update(key, check_due=self._from_now(RETRY))
        prf_id = self.queries.get(key)["nrk_id"]
        program = self.psapi.program(prf_id)

        if program is None or has_ended(program, self.clock()):
            self._wait_again(key)
        else:
            self._store_program(key, prf_id, program)

    def _store_program(self, key, prf_id, program):
        old = self.queries.get(key).get("program") or {}
        kept = {field: program.get(field) for field in KEPT_PROGRAM_FIELDS}
        streams = old.get("streams") if old.get("prfId") == prf_id else None
        now = self.clock()
        start = rights_start(program)
        coming = start is not None and start > now
        available = is_on_demand(program, now)
        self.queries.update(
            key,
            program={
                **kept, "prfId": prf_id, "streams": streams,
                "available": available,
            },
            checked_at=now.isoformat(),
            check_due=(
                start + MARGIN if coming else now + self.series_every
            ).astimezone(timezone.utc).isoformat(),
        )

        if available and old.get("prfId") == prf_id and not old["available"]:
            self._announce(key)

    def _check_series_if_old(self, key):
        """Sonarr can ask for every episode of a season in a row."""
        checked_at = self.queries.get(key).get("checked_at")

        if (
            checked_at is None
            or datetime.fromisoformat(checked_at) + self.reuse <= self.clock()
        ):
            self._check_series(key)

    def _check_series(self, key):
        self.queries.update(key, check_due=self._from_now(RETRY))
        slug = self.queries.get(key)["nrk_id"]
        seasons = self._seasons(slug)

        if not seasons:
            self._wait_again(key)
            return

        fetched = [
            {**episode, "season": int(season["id"])}
            for season in seasons
            for episode in self.psapi.episodes(slug, season["id"])
            if episode.get("sequenceNumber") is not None
        ]
        now = self.clock()

        with self.queries.lock:
            streams = {
                episode["prfId"]: episode.get("streams")
                for episode in (self.queries.get(key) or {}).get("episodes", [])
            }
            self.queries.update(
                key,
                episodes=[
                    {
                        **{field: episode.get(field) for field in KEPT_EPISODE_FIELDS},
                        "season": episode["season"],
                        "streams": streams.get(episode["prfId"]),
                        "available": is_available(episode),
                    }
                    for episode in fetched
                ],
                checked_at=now.isoformat(),
                check_due=self._next_series_check(fetched, now),
            )

    def _next_series_check(self, episodes, now):
        """Just after the next announced episode, or in a day. One that
        should be out but is not is looked for every hour."""
        starts = [
            rights_start(episode) for episode in episodes if is_coming(episode)
        ]
        times = [now + self.series_every] + [
            start + MARGIN if start > now else now + RETRY
            for start in starts
            if start is not None
        ]

        return min(times).astimezone(timezone.utc).isoformat()

    def _from_now(self, wait):
        return (self.clock() + wait).isoformat()


def _no_such_title(titles):
    return "Nothing on NRK is titled " + " or ".join(
        f"“{title}”" for title in titles
    ) + "."


def _items(query):
    if query["kind"] == "movie":
        return [query["program"]] if query.get("program") else []

    return query.get("episodes", [])


def _is_current(streams):
    """Streams stored by an older version say less."""
    return bool(streams) and "height" in streams


def _is_offered(item, now):
    """Out when last checked, and not ended since."""
    end = rights_end(item)

    return item["available"] and (end is None or end > now)


def _is_left_out(title):
    first = title[:1].upper()

    return (
        first.isalpha()
        and first not in "ABCDEFGHIJKLMNOPQRSTUVWXYZÆØÅ"
        and unicodedata.name(first, "").startswith("LATIN")
    )
