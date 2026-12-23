"""TMDB issues two credential forms and accepts each in a different
place; sending one where the other belongs is a silent 401."""

import unittest

from nrkarr.tmdb import Tmdb, nrk_titles

V3_KEY = "e" * 32
V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9.payload.signature"


class CredentialPlacementTest(unittest.TestCase):
    def test_v3_key_goes_in_the_query_string(self):
        client = Tmdb(V3_KEY)

        self.assertEqual(client._key_param(), {"api_key": V3_KEY})
        self.assertEqual(client._key_header(), {})

    def test_v4_token_goes_in_the_bearer_header(self):
        client = Tmdb(V4_TOKEN)

        self.assertEqual(client._key_param(), {})
        self.assertEqual(
            client._key_header(), {"Authorization": f"Bearer {V4_TOKEN}"}
        )


class NrkTitlesTest(unittest.TestCase):
    NORWEGIAN = {"iso_3166_1": "NO", "title": "Med Grimm og gru"}
    BRITISH = {"iso_3166_1": "GB", "title": "Rock'n Roll Wolf"}

    def test_takes_the_original_and_the_norwegian_titles_only(self):
        """The English title is left out: a common English word
        ("Mama") would match NRK programmes that are not the film."""
        film = {
            "title": "Mama", "original_title": "Мама",
            "alternative_titles": {"titles": [self.BRITISH, self.NORWEGIAN]},
            "translations": {"translations": [
                {"iso_639_1": "en", "data": {"title": "Mama"}},
                {"iso_639_1": "no", "data": {"title": "Med Grimm Og Gru"}},
            ]},
        }

        self.assertEqual(nrk_titles(film), ["Мама", "Med Grimm Og Gru"])

    def test_reads_a_series_where_tmdb_names_the_fields_differently(self):
        series = {
            "name": "Mama", "original_name": "Мама",
            "alternative_titles": {"results": [self.NORWEGIAN]},
            "translations": {"translations": [
                {"iso_639_1": "nn", "data": {"name": "Med Grimm og Gru 2"}},
            ]},
        }

        self.assertEqual(
            nrk_titles(series),
            ["Мама", "Med Grimm og gru", "Med Grimm og Gru 2"],
        )
