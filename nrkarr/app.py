"""The Newznab endpoint, plus the faux NZB the client fetches."""

import logging
from collections import Counter
from urllib.parse import quote

from flask import Flask, Response, request

from . import nzb, releases
from .http import FetchError
from .library import Library
from .naming import to_ascii
from .newznab import CAPS, feed
from .psapi import Psapi
from .queries import Queries, status
from .skyhook import Skyhook
from .spec import SpecBuilder
from .tmdb import Tmdb

log = logging.getLogger(__name__)

XML = "application/xml; charset=utf-8"
NZB = "application/x-nzb; charset=utf-8"


def create_app(config):
    app = Flask(__name__)

    psapi = Psapi(config["nrk"]["base_url"], config["nrk"]["timeout"])
    queries = Queries(config["server"]["state"])
    specs = SpecBuilder(psapi, config["spec"])
    library = Library(
        Tmdb(config["tmdb"]["api_key"]),
        psapi,
        Skyhook(),
        queries,
        specs,
        release_labels(config),
        config,
    )
    # For __main__, which runs the background checks.
    app.extensions["library"] = library

    def authorised():
        expected = config["server"]["api_key"]

        return not expected or request.args.get("apikey") == expected

    def download_url(token):
        base = config["server"]["url_base"].rstrip("/")

        return f"{request.host_url.rstrip('/')}{base}/nzb/{token}"

    def movie_search(tmdb_id, imdb_id):
        if tmdb_id is None:
            tmdb_id = library.tmdb_id_for(imdb_id)

        if tmdb_id is None:
            log.info("imdbid %s: unknown to TMDB", imdb_id)
            return []

        return library.search_movie(tmdb_id, download_url)

    @app.get("/api")
    def api():
        mode = request.args.get("t", "caps")

        if mode == "caps":
            return Response(CAPS, mimetype=XML)

        if not authorised():
            return Response("unauthorised", status=401)

        if mode not in ("tvsearch", "movie", "search"):
            return Response(f"unsupported mode {mode!r}", status=400)

        tvdb_id = request.args.get("tvdbid", type=int)
        tmdb_id = request.args.get("tmdbid", type=int)
        imdb_id = _imdb_id(request.args.get("imdbid", ""))
        movie_ids = tmdb_id is not None or imdb_id is not None

        try:
            if tvdb_id is not None and mode != "movie":
                found = library.search_series(
                    tvdb_id,
                    request.args.get("season", type=int),
                    request.args.get("ep", type=int),
                    download_url,
                )
            elif movie_ids and mode != "tvsearch":
                found = movie_search(tmdb_id, imdb_id)
            elif _is_bare(request.args):
                kinds = _feeds(mode, request.args.get("cat", ""))
                found = library.feed(kinds, download_url)
            else:
                # A text query carries a title nrkarr cannot match - the
                # title Sonarr or Radarr knows is not the one NRK knows -
                # so it is answered with nothing, never with the feed.
                log.info("text search %r without an id: nothing", request.args.get("q", ""))
                found = []
        except FetchError as error:
            log.error("search failed upstream: %s", error)
            found = []

        return Response(feed(found), mimetype=XML)

    @app.get("/nzb/<token>")
    def download(token):
        prf_id, name = releases.decode_token(token)
        spec = specs.build(prf_id, name)
        library.grabbed(prf_id)

        return Response(
            nzb.render(spec),
            mimetype=NZB,
            headers={"Content-Disposition": _disposition(name)},
        )

    @app.get("/health")
    def health():
        counts = Counter(
            f"{query['kind']}_{status(query)}" for _, query in queries.all()
        )

        return {"status": "ok", "queries": dict(counts)}

    return app


def release_labels(config):
    """The release name says what the first audio track asks for."""
    audio = config["spec"].get("audio") or []
    labels = dict(config["release"])

    if audio and audio[0].get("channels") == 6:
        labels["audio_codec"] = labels.get("surround_audio_codec", "DD5.1")

    return labels


def _disposition(name):
    """HTTP headers are latin-1, and NRK titles are not. RFC 6266's
    filename* carries the real name; the plain filename is an ASCII
    fallback for anything that ignores it."""
    return (
        f'attachment; filename="{to_ascii(name)}.nzb"; '
        f"filename*=UTF-8''{quote(name)}.nzb"
    )


def _is_bare(args):
    """An RSS poll: no title, no id, no episode - only the mode, the
    key and paging/category parameters."""
    return not any(
        args.get(key)
        for key in ("q", "season", "ep", "rid", "tvmazeid", "imdbid", "tmdbid")
    )


FEED_BY_CATEGORY = {"5": "series", "2": "movie"}


def _feeds(mode, categories):
    """Which kinds of query an RSS poll wants. Sonarr polls with
    tvsearch and Radarr with movie; a plain search says it through its
    categories, and with none it gets both."""
    if mode == "tvsearch":
        return {"series"}

    if mode == "movie":
        return {"movie"}

    wanted = [category for category in categories.split(",") if category]

    if not wanted:
        return {"series", "movie"}

    return {
        FEED_BY_CATEGORY[category[0]]
        for category in wanted
        if category[0] in FEED_BY_CATEGORY
    }


def _imdb_id(raw):
    """Newznab clients send the imdb id bare ("0076340") or prefixed;
    TMDB wants it prefixed. None when absent or malformed."""
    digits = raw.strip().removeprefix("tt")

    return f"tt{digits.zfill(7)}" if digits.isdigit() else None

