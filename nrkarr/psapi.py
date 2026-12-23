"""Client for NRK's public programme API. No key, no auth."""

from datetime import datetime

from .http import FetchError, get_json
from .notify import unwatched

# psapi ignores the category here: any gives everything on NRK TV.
INDEX_PATH = "/medium/tv/categories/film/indexelements"


class Psapi:
    def __init__(self, base_url, timeout=20, watch=unwatched):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.watch = watch

    def _get(self, path, params=None):
        return self.watch("NRK", lambda: get_json(
            f"{self.base_url}{path}",
            params=params,
            timeout=self.timeout,
        ))

    def index(self):
        """Every series and standalone programme on NRK TV now, as
        {id, title, type}. An empty answer is a failure, not an NRK
        with nothing on it."""
        entries = self._get(INDEX_PATH)

        if not isinstance(entries, list) or not entries:
            raise FetchError(f"{INDEX_PATH} returned no index")

        return entries

    def search(self, query):
        """Series hits for a free-text query, best match first."""
        return self._hits(query, "serie")

    def programs(self, query):
        """Standalone programme hits - films, single documentaries -
        for a free-text query, best match first."""
        return self._hits(query, "program")

    def _hits(self, query, kind):
        payload = self._get("/search", {"q": query})

        return [
            hit["hit"]
            for hit in payload.get("hits", [])
            if hit.get("type") == kind
        ]

    def program(self, prf_id):
        """A standalone programme's production year, duration and rights
        window, or None when psapi does not know the id."""
        try:
            payload = self._get(f"/tv/catalog/programs/{prf_id}")
        except FetchError as error:
            if error.status in (400, 404):
                return None

            raise

        return payload.get("moreInformation", {})

    def seasons(self, slug):
        """Numbered seasons that are out or announced. Extra material
        is type 'fixed'."""
        payload = self._get(f"/tv/catalog/series/{slug}")
        sections = payload.get("navigation", {}).get("sections", [])

        return [
            section
            for section in sections
            if section.get("type") == "season"
            and section.get("status") in ("playable", "upcoming")
            and section["id"].isdigit()
        ]

    def manifest(self, prf_id):
        """The playback manifest, or None when the id is unknown -
        psapi answers 400/404 for a programme that does not exist."""
        try:
            return self._get(f"/playback/manifest/program/{prf_id}")
        except FetchError as error:
            if error.status is not None and 400 <= error.status < 410:
                return None

            raise

    def episodes(self, slug, season_id):
        """Episodes in one season, in sequence order."""
        payload = self._get(
            f"/tv/catalog/series/{slug}/seasons/{season_id}"
        )

        return sorted(
            _collect_episodes(payload),
            key=lambda episode: episode.get("sequenceNumber", 0),
        )


def _collect_episodes(payload):
    """Walk the season payload for anything carrying a prfId."""
    if isinstance(payload, dict):
        if "prfId" in payload:
            yield payload
            return

        for value in payload.values():
            yield from _collect_episodes(value)

    if isinstance(payload, list):
        for value in payload:
            yield from _collect_episodes(value)


def is_available(episode):
    """Skip anything unaired or expired rather than offering a
    release that fails on fetch."""
    status = episode.get("availability", {}).get("status")

    return status == "available"


def is_coming(episode):
    return episode.get("availability", {}).get("status") == "coming"


def rights_start(item):
    """When NRK makes it available. releaseDateOnDemand is no use for
    this: a rerun keeps the date of its first release."""
    return _rights_date(item, "from")


def rights_end(item):
    return _rights_date(item, "to")


def _rights_date(item, edge):
    date = ((item.get("usageRights") or {}).get(edge) or {}).get("date")

    return datetime.fromisoformat(date) if date else None


def has_ended(item, now):
    """Gone from NRK, or pulled from it."""
    end = rights_end(item)

    if (item.get("usageRights") or {}).get("offline"):
        return True

    return end is not None and end <= now


def is_on_demand(program, now):
    """A programme carries a rights window rather than a status; it is
    offered only while now falls inside it."""
    start = rights_start(program)

    if start is None or start > now:
        return False

    return not has_ended(program, now)
