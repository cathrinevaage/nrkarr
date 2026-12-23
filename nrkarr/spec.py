"""Builds the tracks-mode job spec for one programme: what to fetch,
from where, and what each stream is called. All the NRK knowledge the
download client must not have lives here."""

import logging
import re

from . import hls
from .http import FetchError
from .tmdb import NORWEGIAN_LANGUAGES

log = logging.getLogger(__name__)

WATCH_URL = "https://tv.nrk.no/se?v={prf_id}"
DESCRIBED_SUFFIX = "SYNS"


class SpecBuilder:
    def __init__(self, psapi, config):
        self.psapi = psapi
        self.config = config          # the "spec" section

    def build(self, prf_id, name, original_language=None):
        """original_language is TMDB's; NRK's own tag is not enough."""
        manifest, master_text, master = self.master(prf_id)
        groups = hls.audio_groups(master_text) if master_text else []
        is_norwegian = original_language in NORWEGIAN_LANGUAGES
        is_dubbed = _has_only_full_subtitles(manifest)

        spec = {
            "url": WATCH_URL.format(prf_id=prf_id),
            "name": name,
            "container": self.config["container"],
            "video": self.video(master_text),
            "audio": [
                {**entry, **_language(entry, group, is_norwegian, is_dubbed)}
                for entry, group in self.audio_tracks(
                    self.config["audio"], groups
                )
            ],
            "subtitles": [
                entry
                for entry in self.subtitles(manifest, master_text, master)
                if _subtitle_kind(entry) in self.config["subtitles"]
            ],
            "embed": list(self.config["embed"]),
            "sidecar": list(self.config["sidecar"]),
        }

        described = self.described_audio(prf_id)

        if described:
            spec["audio"].append(described)

        return spec

    def streams(self, prf_id):
        """What the release name and size say about the programme, from
        the streams build() asks for. None when the master cannot be
        read."""
        _, master_text, _ = self.master(prf_id)
        picked = self.picked_video(master_text)

        if picked is None:
            return None

        tracks = self.audio_tracks(
            self.config["audio"], hls.audio_groups(master_text)
        )
        group = tracks[0][1] if tracks else None

        return {
            "video_codec": hls.codec_label(picked["codec"]),
            "height": picked["height"],
            "range": picked["range"],
            "bitrate": picked["bitrate"],
            "channels": group["channels"] if group else None,
        }

    def picked_video(self, master_text):
        return hls.pick_video(
            hls.video_variants(master_text), self.max_height(), self.config["hdr"]
        )

    def video(self, master_text):
        """yt-dlp does not see that a stream of NRK's is HDR and takes
        it, so the codec of the SDR one is asked for by name."""
        video = dict(self.config["video"])
        picked = self.picked_video(master_text)
        ranges = {variant["range"] for variant in hls.video_variants(master_text)}
        # An alternative or a merge cannot be narrowed by appending.
        simple = not set("/+,") & set(video.get("format", "/"))

        if picked and picked["range"] == "SDR" and ranges != {"SDR"} and simple:
            video["format"] += f"[vcodec^={picked['codec'].split('.')[0]}]"

        return video

    def max_height(self):
        found = re.search(r"height<=(\d+)", self.config["video"].get("format", ""))

        return int(found.group(1)) if found else 10**6

    def master(self, prf_id):
        """The playback manifest and the full HLS master it points at.
        Either may be missing; callers fall back."""
        manifest = self.psapi.manifest(prf_id)

        if manifest is None:
            return None, "", ""

        # NRK answers for some programmes it cannot play, with playable null.
        if manifest.get("playable") is None:
            return manifest, "", ""

        try:
            master = hls.master_url(manifest["playable"]["assets"][0]["url"])
            return manifest, hls.fetch(master), master
        except (KeyError, IndexError, FetchError) as error:
            log.warning("%s: HLS master unreadable (%s)", prf_id, error)
            return manifest, "", ""

    def audio_tracks(self, templates, groups):
        """(spec entry, group) per track. Config names channel
        counts; the master says which group has them. A template with
        no matching group is dropped when optional. When required, and
        nothing else was found, it takes the best audio there is."""
        tracks = []

        for template in templates:
            group = hls.best_group(groups, template.get("channels"))

            if group is None:
                if template.get("optional") or tracks:
                    continue

                group = hls.best_group(groups)

            entry = {
                key: value for key, value in template.items() if key != "channels"
            }
            entry["format"] = hls.audio_selector(group) if group else "bestaudio"
            tracks.append((entry, group))

        return tracks

    def subtitles(self, manifest, master_text, master):
        """From the HLS master when it can be read; from psapi's own
        list otherwise, which lacks the plain track."""
        if manifest is None:
            return []

        renditions = hls.subtitle_renditions(master_text, master) if master_text else []

        if renditions:
            return hls.subtitle_entries(renditions, self.config["forced_title_pattern"])

        return self.psapi_subtitles(manifest)

    def psapi_subtitles(self, manifest):
        """psapi lists up to two files: type ttv is the SDH one, and
        type nor beside it the forced one. On its own, nor is an
        ordinary translation."""
        listed = (manifest.get("playable") or {}).get("subtitles") or []
        has_full = any(subtitle.get("type") == "ttv" for subtitle in listed)
        entries = []

        for subtitle in listed:
            flags = ["default"] if subtitle.get("defaultOn") else []

            if subtitle.get("type") == "nor" and has_full:
                flags.append("forced")
            elif subtitle.get("type") == "ttv":
                flags.append("hearing_impaired")

            entries.append({
                "url": subtitle["webVtt"],
                "title": subtitle.get("label", ""),
                "language": hls.language_tag(subtitle.get("language")),
                "flags": flags,
            })

        return entries

    def described_audio(self, prf_id):
        """NRK publishes synstolking as a sibling programme, <id>SYNS,
        with the same cut; its audio joins the main file as a track.
        The describer speaks Norwegian whatever the programme does, so
        the configured language stands."""
        template = self.config.get("described_audio")

        if not template:
            return None

        described_id = prf_id + DESCRIBED_SUFFIX
        manifest, master_text, _ = self.master(described_id)

        if manifest is None or manifest.get("playability") != "playable":
            return None

        groups = hls.audio_groups(master_text) if master_text else []
        tracks = self.audio_tracks([template], groups)

        if not tracks:
            return None

        return {**tracks[0][0], "url": WATCH_URL.format(prf_id=described_id)}


def _subtitle_kind(entry):
    return next(
        (kind for kind in ("forced", "hearing_impaired") if kind in entry["flags"]),
        "plain",
    )


def _has_only_full_subtitles(manifest):
    """NRK's ttv subtitles cover speech in Norwegian, and nor ones
    translate foreign speech."""
    playable = (manifest or {}).get("playable") or {}
    kinds = {
        subtitle.get("type") for subtitle in playable.get("subtitles") or []
    }

    return kinds == {"ttv"}


def _language(entry, group, is_norwegian, is_dubbed):
    """Language and title for a track. NRK tags some foreign speech as
    Norwegian, so its word for that only counts when the original is
    Norwegian or the subtitles say it is dubbed."""
    listed = group["language"] if group else "und"

    if is_norwegian or (listed == "nob" and is_dubbed):
        language = "nob"
    elif listed == "nob":
        language = "und"
    else:
        language = listed

    if language == entry.get("language"):
        return {}

    return {"language": language, "title": _track_title(language, group)}


def _track_title(language, group):
    surround = group is not None and group["channels"] == 6

    if language == "und":
        return "5.1" if surround else ""

    return group["name"] + (" 5.1" if surround else "")
