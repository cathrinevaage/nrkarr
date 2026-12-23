import unittest

from nrkarr.releases import decode_token, encode_token

class TokenTest(unittest.TestCase):
    def test_round_trips_the_programme_and_its_name(self):
        token = encode_token("MDRE23000124", "LIS - S01E01 - Nattevakt")

        self.assertEqual(
            decode_token(token),
            ("MDRE23000124", "LIS - S01E01 - Nattevakt"),
        )

    def test_survives_norwegian_characters(self):
        token = encode_token("X", "Blodsbånd - S01E01 - Værøy")

        self.assertEqual(decode_token(token)[1], "Blodsbånd - S01E01 - Værøy")

    def test_carries_no_padding_that_would_need_url_escaping(self):
        token = encode_token("MDRE23000124", "LIS - S01E01 - Nattevakt")

        self.assertNotIn("=", token)


class DispositionTest(unittest.TestCase):
    """HTTP headers are latin-1; NRK episode titles are not."""

    def test_carries_the_real_name_and_an_ascii_fallback(self):
        from nrkarr.app import _disposition

        header = _disposition("Blodsbånd - S01E01 - Værøy")

        self.assertIn('filename="Blodsband - S01E01 - Vaeroy.nzb"', header)
        self.assertIn("filename*=UTF-8''", header)

    def test_survives_characters_outside_latin_1(self):
        from nrkarr.app import _disposition

        header = _disposition("Still Breathing - S01E06 - – dash 「")

        header.encode("latin-1")


class FauxNzbTest(unittest.TestCase):
    """Sonarr's NzbValidationService runs on every grab before any
    download client sees the file: the root must be <nzb> and there
    must be at least one <file>. These replay those checks."""

    def render(self, name="LIS - S01E01 - Nattevakt"):
        from nrkarr.nzb import render

        return render({"url": "https://tv.nrk.no/se?v=X", "name": name, "container": "mkv",
                       "video": {"format": "bestvideo[height<=1080]"}, "audio": [], "subtitles": []})

    def test_passes_sonarrs_validation(self):
        from xml.etree import ElementTree

        root = ElementTree.fromstring(self.render().encode())
        namespace = root.tag[: root.tag.index("}") + 1]

        self.assertEqual(root.tag, f"{namespace}nzb")
        self.assertGreaterEqual(len(root.findall(f"{namespace}file")), 1)

    def test_spec_survives_intact(self):
        import json
        from xml.etree import ElementTree

        root = ElementTree.fromstring(self.render().encode())
        spec = next(m.text for m in root.iter() if m.get("type") == "ytdlpspec")

        self.assertEqual(json.loads(spec)["url"], "https://tv.nrk.no/se?v=X")

    def test_quotes_in_a_title_do_not_break_the_attribute(self):
        from xml.etree import ElementTree

        ElementTree.fromstring(self.render(name='Show - S01E01 - "Quoted" & <odd>').encode())
