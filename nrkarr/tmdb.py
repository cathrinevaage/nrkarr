"""Looks up the titles NRK might list a series or film under.

Sonarr and Radarr hold the English title ("Still Breathing", "Mama");
NRK uses the original ("LIS") or a Norwegian one ("Med Grimm og Gru").
TMDB carries them all.
"""

from .http import FetchError, get_json
from .notify import unwatched

BASE_URL = "https://api.themoviedb.org/3"
NORWEGIAN_LANGUAGES = ("no", "nb", "nn")


class Tmdb:
    def __init__(self, api_key, base_url=BASE_URL, timeout=20, watch=unwatched):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.watch = watch

    def series(self, tvdb_id):
        """The series with every title it goes by, or None when TMDB
        does not know the tvdbid."""
        results = self._find(tvdb_id, "tvdb_id").get("tv_results", [])

        return self._details(f"/tv/{results[0]['id']}") if results else None

    def movie(self, tmdb_id):
        """The film with every title it goes by, or None when TMDB
        does not know the id."""
        return self._details(f"/movie/{tmdb_id}")

    def find_movie_by_imdb_id(self, imdb_id):
        """The TMDB id of the film behind an imdb id, or None."""
        results = self._find(imdb_id, "imdb_id").get("movie_results", [])

        return results[0]["id"] if results else None

    def problem(self):
        """Why TMDB cannot be used with this key, or None."""
        if not self.api_key:
            return "There is no API key."

        try:
            self._get("/configuration", {})
        except FetchError as error:
            if error.status == 401:
                return "TMDB rejects the key."

            return str(error)

        return None

    def _find(self, external_id, source):
        return self._get(f"/find/{external_id}", {"external_source": source})

    def _details(self, path):
        try:
            return self._get(
                path, {"append_to_response": "alternative_titles,translations"}
            )
        except FetchError as error:
            if error.status == 404:
                return None

            raise

    def _get(self, path, params):
        return self.watch("TMDB", lambda: get_json(
            f"{self.base_url}{path}",
            params={**params, **self._key_param()},
            headers=self._key_header(),
            timeout=self.timeout,
        ))

    def _is_v3_key(self):
        """TMDB issues two kinds of credential: a 32-hex v3 key sent as
        a query parameter, and a v4 read access token sent as Bearer."""
        return len(self.api_key) == 32 and all(
            character in "0123456789abcdef" for character in self.api_key
        )

    def _key_param(self):
        return {"api_key": self.api_key} if self._is_v3_key() else {}

    def _key_header(self):
        if self._is_v3_key():
            return {}

        return {"Authorization": f"Bearer {self.api_key}"}


def original_title(item):
    """Films have titles, series have names."""
    return item.get("original_title") or item.get("original_name")


def nrk_titles(item):
    """Every title NRK might use: the original, the Norwegian
    alternative titles and the Norwegian translations. The English
    title is left out: a common word would match other programmes."""
    alternative = item.get("alternative_titles") or {}
    alternatives = [
        title["title"]
        # Films keep them under "titles", series under "results".
        for title in alternative.get("titles") or alternative.get("results") or []
        if title.get("iso_3166_1") == "NO"
    ]
    translations = [
        (translation.get("data") or {}).get("title")
        or (translation.get("data") or {}).get("name")
        for translation in (item.get("translations") or {}).get("translations", [])
        if translation.get("iso_639_1") in NORWEGIAN_LANGUAGES
    ]
    titles = [original_title(item), *alternatives, *translations]

    return list({
        title.strip().casefold(): title.strip()
        for title in titles
        if title and title.strip()
    }.values())


def release_year(item):
    date = item.get("release_date") or item.get("first_air_date") or ""

    return int(date[:4]) if date[:4].isdigit() else None
