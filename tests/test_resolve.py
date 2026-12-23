import unittest

from nrkarr.resolve import exact_matches, pick_movie, pick_series


def programme(minutes=None, year=None):
    return {
        "duration": {"seconds": minutes * 60} if minutes else None,
        "productionYear": year,
    }


class ExactMatchesTest(unittest.TestCase):
    def test_never_takes_a_fuzzy_hit(self):
        hits = [{"id": "bad", "title": "Bad"}]

        self.assertEqual(exact_matches(hits, ["Breaking Bad"]), [])

    def test_ignores_case_and_lists_a_programme_once(self):
        hits = [{"url": "serie/lis", "title": "LIS"}] * 2

        self.assertEqual(exact_matches(hits, ["Lis", "lis"]), ["lis"])


class PickSeriesTest(unittest.TestCase):
    YEARS = {"hjem-1990": 1990, "hjem-2026": 2026, "hjem-2": 2026}

    def pick(self, slugs, year):
        return pick_series(slugs, year, self.YEARS.get)

    def test_a_lone_match_needs_no_year(self):
        self.assertEqual(self.pick(["hjem-1990"], None), "hjem-1990")

    def test_several_are_split_on_year(self):
        self.assertEqual(self.pick(["hjem-1990", "hjem-2026"], 2026), "hjem-2026")

    def test_nothing_when_the_year_does_not_single_one_out(self):
        self.assertIsNone(self.pick(["hjem-1990", "hjem-2026"], None))
        self.assertIsNone(self.pick(["hjem-1990", "hjem-2026"], 2001))
        self.assertIsNone(self.pick(["hjem-2026", "hjem-2"], 2026))


class PickMovieTest(unittest.TestCase):
    def test_takes_med_grimm_og_gru_whatever_year_nrk_says(self):
        """TMDB: 88 minutes, 1977. NRK: 81.9 minutes, 1981."""
        self.assertEqual(pick_movie({"A": programme(81.9, 1981)}, 88, 1977), "A")

    def test_refuses_a_lone_programme_of_another_length(self):
        self.assertIsNone(pick_movie({"A": programme(6, 2025)}, 107, 2025))

    def test_takes_the_closest_length(self):
        programs = {"A": programme(91), "B": programme(101), "C": programme(30)}

        self.assertEqual(pick_movie(programs, 102, 2000), "B")

    def test_counts_a_sped_up_copy_as_exact(self):
        """100 minutes at 24 fps is 96 at 25."""
        programs = {"A": programme(96), "B": programme(106)}

        self.assertEqual(pick_movie(programs, 100, 2000), "A")

    def test_allows_a_short_film_two_minutes(self):
        self.assertEqual(pick_movie({"A": programme(8.5)}, 7, 2000), "A")

    def test_splits_the_same_length_on_year(self):
        programs = {"A": programme(100, 1990), "B": programme(101, 2004)}

        self.assertEqual(pick_movie(programs, 100, 2005), "B")

    def test_nothing_when_neither_length_nor_year_tells(self):
        programs = {"A": programme(100, 2004), "B": programme(101, 2004)}

        self.assertIsNone(pick_movie(programs, 100, 2005))

    def test_without_a_runtime_a_lone_programme_needs_a_close_year(self):
        self.assertEqual(pick_movie({"A": programme(90, 2003)}, None, 2000), "A")
        self.assertIsNone(pick_movie({"A": programme(90, 2004)}, None, 2000))


if __name__ == "__main__":
    unittest.main()
