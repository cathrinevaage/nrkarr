import unittest

from nrkarr import hls

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud1",LANGUAGE="und",NAME="Undetermined",CHANNELS="2",AUTOSELECT=YES,DEFAULT=YES,URI="sc/A0_index.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub1",LANGUAGE="no",NAME="Norsk",AUTOSELECT=YES,DEFAULT=YES,CHARACTERISTICS="public.accessibility.transcribes-spoken-dialog",URI="sc/s0_index.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub1",LANGUAGE="no",NAME="Norsk – kun ved annet språk",URI="sc/s1_index.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub1",LANGUAGE="no",NAME="Norsk – med lydbeskrivelser",AUTOSELECT=YES,CHARACTERISTICS="public.accessibility.describes-music-and-sound",URI="sc/s2_index.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud2",LANGUAGE="und",NAME="Undetermined",CHANNELS="2",URI="sc/A1_index.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud3",LANGUAGE="und",NAME="Undetermined",CHANNELS="6",URI="sc/A2_index.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1300000,CODECS="avc1",RESOLUTION=640x360,AUDIO="aud1",SUBTITLES="sub1"
sc/V1_index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=9500000,CODECS="avc1",RESOLUTION=1920x1080,AUDIO="aud2",SUBTITLES="sub1"
sc/V5_index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=9600000,CODECS="hvc1",RESOLUTION=1920x1080,AUDIO="aud3",SUBTITLES="sub1"
sc/V6_index.m3u8
"""
URL = "https://cdn.example/open/ps/x/y.smil/cmaf.m3u8"


class MasterTest(unittest.TestCase):
    def test_master_sits_beside_the_muxed_asset(self):
        self.assertEqual(
            hls.master_url("https://cdn.example/open/ps/x/y.smil/muxed.m3u8?adap=small&s=0&aco=aac"),
            URL,
        )

    def test_subtitle_renditions_with_absolute_urls(self):
        renditions = hls.subtitle_renditions(MASTER, URL)

        self.assertEqual([r["name"] for r in renditions],
                         ["Norsk", "Norsk – kun ved annet språk", "Norsk – med lydbeskrivelser"])
        self.assertEqual(renditions[0]["url"], "https://cdn.example/open/ps/x/y.smil/sc/s0_index.m3u8")
        self.assertTrue(renditions[0]["default"])
        self.assertIn("describes-music-and-sound", renditions[2]["characteristics"])

    def test_entries_carry_the_flags_players_act_on(self):
        entries = hls.subtitle_entries(hls.subtitle_renditions(MASTER, URL), "kun ved annet språk")

        self.assertEqual([e["flags"] for e in entries], [["default"], ["forced"], ["hearing_impaired"]])
        self.assertEqual({e["language"] for e in entries}, {"nob"})
        self.assertEqual(entries[2]["title"], "Norsk – med lydbeskrivelser")

    def test_quoted_attributes_with_commas_survive(self):
        found = hls.attributes('#EXT-X-MEDIA:TYPE=SUBTITLES,NAME="A, B",URI="u"')

        self.assertEqual(found["NAME"], "A, B")

    def test_language_tags(self):
        self.assertEqual(hls.language_tag("nb"), "nob")
        self.assertEqual(hls.language_tag("sme"), "sme")
        self.assertEqual(hls.language_tag(""), "und")


class AudioGroupTest(unittest.TestCase):
    def test_groups_carry_channels_and_the_bandwidth_that_uses_them(self):
        groups = {g["group"]: g for g in hls.audio_groups(MASTER)}

        self.assertEqual(groups["aud3"]["channels"], 6)
        self.assertEqual(groups["aud1"]["bandwidth"], 1300000)
        self.assertEqual(groups["aud2"]["bandwidth"], 9500000)

    def test_the_high_bitrate_stereo_group_is_the_best(self):
        groups = hls.audio_groups(MASTER)

        self.assertEqual(hls.best_group(groups, 2)["group"], "aud2")
        self.assertEqual(hls.best_group(groups, 6)["group"], "aud3")
        self.assertIsNone(hls.best_group(groups, 8))

    def test_audio_description_in_the_group_is_kept_out(self):
        described = (
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud2",LANGUAGE="no",NAME="Synstolk",CHANNELS="2",'
            'CHARACTERISTICS="public.accessibility.describes-video",URI="u"\n'
        )
        group = hls.best_group(hls.audio_groups(MASTER + described), 2)

        self.assertEqual(group["name"], "Undetermined")
        self.assertEqual(
            hls.audio_selector(group),
            "bestaudio[format_id^=aud2][format_id!*='Synstolk']",
        )


def variant(height, codec="avc1.640028", dynamic_range="SDR", bitrate=1):
    return {"height": height, "codec": codec, "range": dynamic_range, "bitrate": bitrate}


class PickVideoTest(unittest.TestCase):
    def test_takes_the_tallest_within_the_cap(self):
        variants = [variant(360), variant(720), variant(1440)]

        self.assertEqual(hls.pick_video(variants, 1080, False)["height"], 720)

    def test_takes_the_codec_ytdlp_prefers(self):
        variants = [variant(1080, bitrate=9), variant(1080, "hvc1.2", bitrate=6)]

        self.assertEqual(hls.pick_video(variants, 1080, False)["codec"], "hvc1.2")

    def test_hdr_is_only_taken_when_asked_for_or_alone(self):
        hdr = variant(1080, "hvc1.2", "HLG")

        self.assertEqual(hls.pick_video([variant(1080), hdr], 1080, False)["range"], "SDR")
        self.assertEqual(hls.pick_video([variant(1080), hdr], 1080, True)["range"], "HLG")
        self.assertEqual(hls.pick_video([hdr], 1080, False)["range"], "HLG")

    def test_nothing_usable_is_none(self):
        self.assertIsNone(hls.pick_video([variant(0), variant(1440)], 1080, False))


class ForcedTest(unittest.TestCase):
    def flags(self, *names):
        renditions = [
            {"name": name, "language": "no", "url": "u",
             "default": place == 0, "characteristics": ""}
            for place, name in enumerate(names)
        ]

        return [entry["flags"] for entry in hls.subtitle_entries(renditions, "kun ved annet språk")]

    def test_a_plain_track_beside_one_of_all_speech_is_forced(self):
        self.assertEqual(self.flags("Norsk - på all tale", "Norsk"), [["default"], ["forced"]])

    def test_a_plain_track_on_its_own_is_not(self):
        self.assertEqual(self.flags("Norsk"), [["default"]])


if __name__ == "__main__":
    unittest.main()
