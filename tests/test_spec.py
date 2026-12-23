import unittest
from copy import deepcopy
from unittest.mock import patch

from nrkarr.config import DEFAULTS
from nrkarr.http import FetchError
from nrkarr.spec import SpecBuilder
from tests.test_hls import MASTER

MANIFEST = {
    "playability": "playable",
    "playable": {
        "assets": [{"url": "https://cdn.example/open/ps/x/y.smil/muxed.m3u8?adap=small&s=0"}],
        "subtitles": [
            {"type": "nor", "language": "nb", "label": "Norsk", "defaultOn": False, "webVtt": "https://u/nor.vtt"},
            {"type": "ttv", "language": "nb", "label": "Norsk – på all tale", "defaultOn": True, "webVtt": "https://u/ttv.vtt"},
        ],
    },
}


TAGGED_NORWEGIAN = MASTER.replace(
    'LANGUAGE="und",NAME="Undetermined"', 'LANGUAGE="no",NAME="Norsk"'
)


class FakePsapi:
    def __init__(self, manifests):
        self.manifests = manifests

    def manifest(self, prf_id):
        return self.manifests.get(prf_id)


def builder(manifests):
    return SpecBuilder(FakePsapi(manifests), deepcopy(DEFAULTS["spec"]))


class SpecTest(unittest.TestCase):
    def test_full_spec_with_hls_subtitles_and_described_audio(self):
        subject = builder({"MDRE1": MANIFEST, "MDRE1SYNS": {**MANIFEST}})

        with patch("nrkarr.hls.fetch", return_value=MASTER):
            spec = subject.build("MDRE1", "Show - S01E01 - Pilot")

        self.assertEqual(spec["url"], "https://tv.nrk.no/se?v=MDRE1")
        self.assertEqual(spec["video"], {"format": "bestvideo[height<=1080]"})
        self.assertEqual([a["title"] for a in spec["audio"]], ["5.1", "", "Synstolking"])
        self.assertEqual([a["format"] for a in spec["audio"]],
                         ["bestaudio[format_id^=aud3]", "bestaudio[format_id^=aud2]", "bestaudio[format_id^=aud2]"])
        self.assertNotIn("channels", spec["audio"][0])
        self.assertEqual(spec["audio"][2]["url"], "https://tv.nrk.no/se?v=MDRE1SYNS")
        self.assertEqual(spec["audio"][2]["flags"], ["visual_impaired"])
        self.assertEqual([s["title"] for s in spec["subtitles"]],
                         ["Norsk", "Norsk – kun ved annet språk", "Norsk – med lydbeskrivelser"])
        self.assertEqual(spec["subtitles"][1]["flags"], ["forced"])

    def test_no_described_version_means_no_described_track(self):
        subject = builder({"MDRE1": MANIFEST})

        with patch("nrkarr.hls.fetch", return_value=MASTER):
            spec = subject.build("MDRE1", "x")

        self.assertEqual([a["title"] for a in spec["audio"]], ["5.1", ""])

    def test_unplayable_described_version_means_no_described_track(self):
        unplayable = {"playability": "nonPlayable", "playable": None}
        subject = builder({"MDRE1": MANIFEST, "MDRE1SYNS": unplayable})

        with patch("nrkarr.hls.fetch", return_value=MASTER):
            spec = subject.build("MDRE1", "x")

        self.assertEqual([a["title"] for a in spec["audio"]], ["5.1", ""])

    def test_falls_back_to_psapi_subtitles_when_the_master_is_unreadable(self):
        subject = builder({"MDRE1": MANIFEST})

        with patch("nrkarr.hls.fetch", side_effect=FetchError("geo")):
            spec = subject.build("MDRE1", "x")

        self.assertEqual([(s["url"], s["flags"]) for s in spec["subtitles"]],
                         [("https://u/nor.vtt", ["forced"]), ("https://u/ttv.vtt", ["default", "hearing_impaired"])])

    def test_without_a_master_the_optional_surround_track_is_dropped_and_stereo_is_bestaudio(self):
        subject = builder({"MDRE1": MANIFEST})

        with patch("nrkarr.hls.fetch", side_effect=FetchError("geo")):
            spec = subject.build("MDRE1", "x")

        self.assertEqual([(a["title"], a["format"]) for a in spec["audio"]], [("", "bestaudio")])

    def test_unknown_programme_yields_no_subtitles_but_a_valid_spec(self):
        spec = builder({}).build("NOPE", "x")

        self.assertEqual(spec["subtitles"], [])
        self.assertEqual([a["format"] for a in spec["audio"]], ["bestaudio"])

    def test_the_name_gets_the_channels_of_the_first_track_asked_for(self):
        subject = builder({"MDRE1": MANIFEST})
        stereo = "\n".join(
            line for line in MASTER.splitlines() if 'CHANNELS="6"' not in line
        )

        with patch("nrkarr.hls.fetch", return_value=MASTER):
            self.assertEqual(subject.streams("MDRE1")["channels"], 6)

        with patch("nrkarr.hls.fetch", return_value=stereo):
            self.assertEqual(subject.streams("MDRE1")["channels"], 2)

    def audio(self, master, original_language=None, manifest=MANIFEST):
        with patch("nrkarr.hls.fetch", return_value=master):
            spec = builder({"MDRE1": manifest}).build("MDRE1", "x", original_language)

        return [(track["title"], track["language"]) for track in spec["audio"]]

    def test_audio_gets_the_language_nrk_gives(self):
        english = MASTER.replace('LANGUAGE="und",NAME="Undetermined"', 'LANGUAGE="en",NAME="English"')

        self.assertEqual(self.audio(english), [("English 5.1", "eng"), ("English", "eng")])

    def test_audio_of_a_norwegian_original_is_norwegian(self):
        self.assertEqual(self.audio(MASTER, "no"), [("Norsk 5.1", "nob"), ("Norsk", "nob")])

    def test_undetermined_audio_of_a_foreign_original_stays_so(self):
        self.assertEqual(self.audio(MASTER, "ru"), [("5.1", "und"), ("", "und")])

    def test_foreign_speech_nrk_calls_norwegian_is_undetermined(self):
        self.assertEqual(self.audio(TAGGED_NORWEGIAN, "ru"), [("5.1", "und"), ("", "und")])

    def test_a_foreign_original_with_only_full_subtitles_is_dubbed(self):
        dubbed = deepcopy(MANIFEST)
        del dubbed["playable"]["subtitles"][0]

        self.assertEqual(
            self.audio(TAGGED_NORWEGIAN, "en", dubbed),
            [("Norsk 5.1", "nob"), ("Norsk", "nob")],
        )

    def test_mono_audio_is_taken_when_there_is_no_stereo(self):
        mono = MASTER.replace('CHANNELS="2"', 'CHANNELS="1"').replace('CHANNELS="6"', 'CHANNELS="1"')
        subject = builder({"MDRE1": MANIFEST})

        with patch("nrkarr.hls.fetch", return_value=mono):
            self.assertEqual(subject.streams("MDRE1")["channels"], 1)
            self.assertEqual(
                [a["format"] for a in subject.build("MDRE1", "x")["audio"]],
                ["bestaudio[format_id^=aud3]"],
            )

    def test_the_sdr_stream_is_asked_for_by_codec_when_there_is_an_hdr_one(self):
        subject = builder({"MDRE1": MANIFEST})
        mixed = MASTER.replace('CODECS="hvc1",', 'CODECS="hvc1",VIDEO-RANGE=HLG,')

        with patch("nrkarr.hls.fetch", return_value=mixed):
            spec = subject.build("MDRE1", "x")
            streams = subject.streams("MDRE1")

        self.assertEqual(spec["video"]["format"], "bestvideo[height<=1080][vcodec^=avc1]")
        self.assertEqual((streams["video_codec"], streams["range"]), ("H.264", "SDR"))

    def test_a_translation_on_its_own_is_not_forced(self):
        alone = deepcopy(MANIFEST)
        del alone["playable"]["subtitles"][1]

        with patch("nrkarr.hls.fetch", side_effect=FetchError("geo")):
            spec = builder({"MDRE1": alone}).build("MDRE1", "x")

        self.assertEqual(spec["subtitles"][0]["flags"], [])

    def test_a_programme_that_expired_after_the_search_still_gets_a_spec(self):
        expired = {"playability": "nonPlayable", "playable": None}

        self.assertEqual(builder({"MDRE1": expired}).build("MDRE1", "x")["subtitles"], [])


if __name__ == "__main__":
    unittest.main()
