"""Looks up the title Sonarr knows a series by.

Skyhook is the public metadata service Sonarr gets its series from, so
the title it holds for a tvdbid is the one Sonarr matches releases
against. It needs no key.
"""

from .http import get_json

BASE_URL = "https://skyhook.sonarr.tv/v1/tvdb"


class Skyhook:
    def __init__(self, base_url=BASE_URL, timeout=3):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def title(self, tvdb_id):
        """Sonarr's title for the series, or None when it has none."""
        payload = get_json(
            f"{self.base_url}/shows/en/{tvdb_id}",
            timeout=self.timeout,
        )

        return payload.get("title")
