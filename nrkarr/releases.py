"""Turning an NRK series into releases Sonarr can grab, and an NRK
film into one Radarr can."""

import base64
import json
from datetime import datetime

from .naming import (
    estimated_size,
    movie_release_name,
    release_name,
    strip_episode_number,
)
from .newznab import CATEGORY_MOVIES, CATEGORY_TV, published
from .nzb import movie_spec_name, spec_name
from .psapi import rights_start

WATCH_URL = "https://tv.nrk.no/se?v={prf_id}"


def encode_token(prf_id, name):
    """The download URL points back at nrkarr and carries only what
    the spec cannot be rebuilt from: the programme and its name.
    Everything else comes from config when the NZB is rendered."""
    payload = json.dumps({"p": prf_id, "n": name}, ensure_ascii=False)

    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_token(token):
    padding = "=" * (-len(token) % 4)
    payload = base64.urlsafe_b64decode(token + padding).decode()
    decoded = json.loads(payload)

    return decoded["p"], decoded["n"]


def build_episode(series, episode, release, download_url):
    """One stored episode. series is the stored query, release the
    label dict."""
    number = episode["sequenceNumber"]
    title = episode["titles"]["title"]
    token = encode_token(
        episode["prfId"],
        spec_name(
            series["title"], episode["season"], number,
            strip_episode_number(title),
        ),
    )

    return {
        "title": release_name(
            series["title"], episode["season"], number, title, release
        ),
        "guid": episode["prfId"],
        "link": download_url(token),
        "published": published(_episode_date(series, episode)),
        "size": estimated_size(
            episode.get("durationInSeconds") or 0, release["bitrate_mbps"]
        ),
        "category": CATEGORY_TV,
        "tvdb_id": series["id"],
        "season": episode["season"],
        "episode": number,
    }


def build_movie(movie, release, download_url):
    """The film behind a stored query."""
    program = movie["program"]
    token = encode_token(
        program["prfId"], movie_spec_name(movie["title"], movie["year"])
    )
    built = {
        "title": movie_release_name(movie["title"], movie["year"], release),
        "guid": program["prfId"],
        "link": download_url(token),
        "published": published(_latest(movie.get("found_at"), _start(program))),
        "size": estimated_size(
            (program.get("duration") or {}).get("seconds") or 0,
            release["bitrate_mbps"],
        ),
        "category": CATEGORY_MOVIES,
        "tmdb_id": movie["id"],
    }

    # Newznab's imdb attr is the bare number.
    if movie.get("imdb_id"):
        built["imdb"] = movie["imdb_id"].removeprefix("tt")

    return built


def _episode_date(series, episode):
    """When NRK put it out. A series found by a background check is
    dated from then instead: Sonarr has not been told of its old
    episodes, and they would sort below the feed's limit."""
    start = _start(episode) or episode.get("releaseDateOnDemand")

    if series.get("found_at") and not series.get("found_in_search"):
        return _latest(series["found_at"], start)

    return start


def _start(item):
    start = rights_start(item)

    return start.isoformat() if start else None


def _latest(*dates):
    return max(filter(None, dates), key=datetime.fromisoformat, default=None)


def watch_url(prf_id):
    """tv.nrk.no/se?v=<prfId> redirects to the canonical episode URL,
    and yt-dlp's NRKTV extractor takes over from there."""
    return WATCH_URL.format(prf_id=prf_id)
