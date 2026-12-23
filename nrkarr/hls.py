"""NRK's HLS master carries subtitle renditions yt-dlp never lists,
because the NRK extractor asks for the master with ?s=0 - subtitles
stripped - and takes subtitles from psapi's shorter list instead.
Reading the full master is how the plain "Norsk" track is found."""

import re
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from .http import FetchError

ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("(?:[^"\\]|\\.)*"|[^,]*)')

# HLS/ISO 639-1 codes NRK uses -> the 639-2 tag written into the file.
# NRK tags subtitles "no"; they are Bokmål, and the audio is tagged nob.
LANGUAGE_TAGS = {
    "no": "nob", "nb": "nob", "nn": "nno", "se": "sme", "en": "eng",
    "sv": "swe", "da": "dan", "fi": "fin", "de": "ger", "fr": "fre",
    "es": "spa", "it": "ita",
}

SOUND_DESCRIPTIONS = "public.accessibility.describes-music-and-sound"
VIDEO_DESCRIPTIONS = "public.accessibility.describes-video"
# NRK's name for subtitles of everything said. The plain track beside
# one covers other languages only, whatever it is called.
ALL_SPEECH = re.compile("på all tale", re.I)


def master_url(asset_url):
    """psapi hands out .../<x>.smil/muxed.m3u8?adap=small&s=0; the
    full master the player uses sits beside it as cmaf.m3u8."""
    parts = urlsplit(asset_url)
    path = parts.path.rsplit("/", 1)[0] + "/cmaf.m3u8"

    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def fetch(url, timeout=20):
    try:
        with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except OSError as error:
        raise FetchError(f"{url} failed: {error}") from error


def attributes(line):
    return {
        key: value[1:-1] if value.startswith('"') else value
        for key, value in ATTRIBUTE.findall(line.split(":", 1)[1])
    }


def subtitle_renditions(master_text, master_url):
    """Every #EXT-X-MEDIA:TYPE=SUBTITLES line, with its URI absolute."""
    renditions = []

    for line in master_text.splitlines():
        if not line.startswith("#EXT-X-MEDIA:"):
            continue

        found = attributes(line)

        if found.get("TYPE") != "SUBTITLES" or "URI" not in found:
            continue

        renditions.append({
            "url": urljoin(master_url, found["URI"]),
            "name": found.get("NAME", ""),
            "language": found.get("LANGUAGE", ""),
            "default": found.get("DEFAULT") == "YES",
            "characteristics": found.get("CHARACTERISTICS", ""),
        })

    return renditions


def language_tag(code):
    code = (code or "").lower()

    return LANGUAGE_TAGS.get(code, code if len(code) == 3 else "und")


def subtitle_entries(renditions, forced_pattern):
    """Spec subtitle tracks from renditions. Flags come from what the
    master says; only "forced" needs NRK's naming, since HLS has no
    attribute for it and NRK sets none."""
    forced = re.compile(forced_pattern, re.I) if forced_pattern else None
    has_all_speech = any(ALL_SPEECH.search(r["name"]) for r in renditions)
    entries = []

    for rendition in renditions:
        flags = []

        if rendition["default"]:
            flags.append("default")

        if SOUND_DESCRIPTIONS in rendition["characteristics"]:
            flags.append("hearing_impaired")

        plain = not rendition["default"] and not rendition["characteristics"]

        if (forced and forced.search(rendition["name"])) or (
            has_all_speech and plain
        ):
            flags.append("forced")

        entries.append({
            "url": rendition["url"],
            "title": rendition["name"],
            "language": language_tag(rendition["language"]),
            "flags": flags,
        })

    return entries


def audio_groups(master_text):
    """The programme's own audio by GROUP-ID, with channels, language
    and name, plus the highest variant bandwidth that references each
    group - which is how the high-bitrate stereo group is told from the
    low one, since EXT-X-MEDIA carries no bitrate of its own.

    A group can also hold the audio description; its name is kept in
    described, so that a selector can avoid it."""
    media = [
        found
        for found in map(attributes, _lines(master_text, "#EXT-X-MEDIA:"))
        if found.get("TYPE") == "AUDIO" and found.get("GROUP-ID")
    ]
    variants = [
        (found.get("AUDIO"), int(found.get("BANDWIDTH") or 0))
        for found in map(attributes, _lines(master_text, "#EXT-X-STREAM-INF:"))
    ]
    own = {
        found["GROUP-ID"]: found for found in media if not _is_described(found)
    }

    return [
        {
            "group": group,
            "channels": int(found.get("CHANNELS") or 2),
            "language": language_tag(found.get("LANGUAGE")),
            "name": found.get("NAME", ""),
            "bandwidth": max(
                (width for name, width in variants if name == group), default=0
            ),
            "described": [
                other.get("NAME", "") for other in media
                if other["GROUP-ID"] == group and _is_described(other)
            ],
        }
        for group, found in own.items()
    ]


def _lines(master_text, tag):
    return [line for line in master_text.splitlines() if line.startswith(tag)]


def _is_described(rendition):
    return VIDEO_DESCRIPTIONS in rendition.get("CHARACTERISTICS", "")


def best_group(groups, channels=None):
    """The group with the highest bitrate, of those with this many
    channels when given, or None."""
    return max(
        (g for g in groups if channels in (None, g["channels"])),
        key=lambda group: group["bandwidth"],
        default=None,
    )


def audio_selector(group):
    """A yt-dlp selector for the group's own audio. yt-dlp names NRK's
    audio formats <group id>-<name>, and picks the audio description
    over the plain track when a group has both."""
    avoided = "".join(f"[format_id!*='{name}']" for name in group["described"])

    return f"bestaudio[format_id^={group['group']}]{avoided}"


# yt-dlp's own codec preference, best first; the release name says
# what it will pick.
CODEC_PREFERENCE = (
    ("av01", "AV1"), ("hvc1", "HEVC"), ("hev1", "HEVC"),
    ("avc1", "H.264"), ("avc3", "H.264"),
)


def video_variants(master_text):
    """Codec, height, dynamic range and bitrate of every variant."""
    return [
        {
            "codec": _video_codec(found.get("CODECS", "")),
            "height": _height(found.get("RESOLUTION", "")),
            "range": found.get("VIDEO-RANGE", "SDR"),
            "bitrate": int(
                found.get("AVERAGE-BANDWIDTH") or found.get("BANDWIDTH") or 0
            ),
        }
        for found in map(attributes, _lines(master_text, "#EXT-X-STREAM-INF:"))
    ]


def _video_codec(codecs):
    video = [
        codec for codec in codecs.split(",")
        if not codec.startswith(("mp4a", "ac-3", "ec-3"))
    ]

    return video[0] if video else ""


def _height(resolution):
    height = resolution.split("x")[-1]

    return int(height) if height.isdigit() else 0


def pick_video(variants, max_height, hdr):
    """The variant that will be downloaded: the tallest within
    max_height, then the codec yt-dlp prefers, then the bitrate. HDR is
    passed over unless hdr is set or there is nothing else. None when
    the master says nothing usable."""
    eligible = [
        variant for variant in variants
        if 0 < variant["height"] <= max_height and codec_label(variant["codec"])
    ]
    standard = [variant for variant in eligible if variant["range"] == "SDR"]

    return max(
        standard if standard and not hdr else eligible,
        key=lambda variant: (
            variant["height"], -_preference(variant["codec"]), variant["bitrate"]
        ),
        default=None,
    )


def _preference(codec):
    return next(
        (
            place for place, (prefix, _) in enumerate(CODEC_PREFERENCE)
            if codec.startswith(prefix)
        ),
        len(CODEC_PREFERENCE),
    )


def codec_label(codec):
    return next(
        (label for prefix, label in CODEC_PREFERENCE if codec.startswith(prefix)),
        None,
    )
