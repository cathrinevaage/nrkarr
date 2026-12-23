"""nrkarr's own pages in the web UI: the titles it looks for, and the
settings."""

import re
from datetime import datetime, timedelta

from flask import abort, flash, redirect, render_template, request, url_for

from .config import DEFAULTS
from .http import FetchError
from .psapi import rights_start
from .queries import status
from .tmdb import Tmdb

MENU = [
    ("web.titles", "Titles"),
    ("web.options", "Settings"),
    ("web.notifications", "Notifications"),
]
HEIGHTS = (2160, 1080, 720, 540)
SUBTITLES = {
    "plain": "Ordinary",
    "hearing_impaired": "For the hard of hearing",
    "forced": "Only where another language is spoken",
}
INTERVALS = {
    "index_minutes": "Minutes between looking for waiting titles",
    "series_hours": "Hours between checking what is found",
    "titles_days": "Days between reading titles from TMDB again",
    "grabbed_days": "Days a grabbed film stays listed",
}
SURROUND, STEREO = DEFAULTS["spec"]["audio"]


def build(settings, library):
    config = settings.config

    def add_pages(pages):
        pages.add_app_template_filter(when)

        @pages.get("/titles")
        def titles():
            groups = {"waiting": [], "found": [], "grabbed": []}

            for key, query in library.queries.all():
                groups[status(query)].append(describe(key, query, library))

            return render_template(
                "titles.html", failure=library.index_failure, groups={
                    name: sorted(rows, key=lambda row: row["title"].casefold())
                    for name, rows in groups.items()
                },
            )

        @pages.post("/titles/<key>/check")
        def check(key):
            query = library.queries.get(key)

            if query is None:
                abort(404)

            try:
                library.check_now(key)
            except FetchError as error:
                flash(f"{title_of(query)} could not be checked: {error}", "bad")
            else:
                flash(f"{title_of(query)} is checked.", "good")

            return redirect(url_for("web.titles"))

        @pages.post("/titles/<key>/remove")
        def remove(key):
            library.queries.forget(key)

            return redirect(url_for("web.titles"))

        @pages.route("/settings", methods=["GET", "POST"])
        def options():
            values = current_options(config)
            problems, message, typed = [], None, ""

            if request.method == "POST":
                values, changes, problems = read_options(request.form, config)
                typed = request.form.get("tmdb_key", "").strip()

                if not problems and request.form.get("action") == "test":
                    error = Tmdb(typed or config["tmdb"]["api_key"]).problem()
                    problems = [error] if error else []
                    message = None if error else "TMDB accepts the key. Nothing is saved yet."
                elif not problems:
                    save(changes)
                    message, typed = "Saved.", ""

            return render_template(
                "options.html", values=values, typed_key=typed,
                has_key=bool(config["tmdb"]["api_key"]),
                heights=HEIGHTS, subtitles=SUBTITLES, intervals=INTERVALS,
                problems=problems, message=message,
            )

    def save(changes):
        picks_others = any(
            config["spec"][field] != value
            for field, value in changes["spec"].items()
        )

        for section, changed in changes.items():
            settings.save(section, changed)

        library.tmdb.api_key = config["tmdb"]["api_key"]
        library.psapi.timeout = config["nrk"]["timeout"]
        # The next look may be hours off by the old interval.
        library.index_due = None

        if picks_others:
            library.forget_streams()

    return add_pages


def title_of(query):
    if not query.get("title"):
        source = "TMDB" if query["kind"] == "movie" else "TheTVDB"

        return f"{source} {query['id']}"

    return query["title"]


def describe(key, query, library):
    is_movie = query["kind"] == "movie"
    state = status(query)
    row = {
        "key": key, "title": title_of(query), "year": query.get("year"),
        "kind": "Film" if is_movie else "Series", "state": state,
        "nrk_url": None, "checked": query.get("checked_at"),
        "next": query.get("check_due"), "leaves": None,
        "detail": query.get("reason"), "failure": query.get("failure"),
    }

    if state == "waiting":
        looks = [query.get("searched_at"), _iso(library.index_checked_at)]

        return {
            **row, "checked": max(filter(None, looks), default=None),
            "next": _iso(library.index_due),
            "detail": row["detail"] or "Not found on NRK yet.",
        }

    kind = "program" if is_movie else "serie"
    row["nrk_url"] = f"https://tv.nrk.no/{kind}/{query['nrk_id']}"
    row["detail"] = _film_detail(query) if is_movie else _series_detail(query)

    if state == "grabbed":
        grabbed_at = datetime.fromisoformat(query["grabbed_at"])

        return {
            **row, "next": None, "checked": None, "grabbed": query["grabbed_at"],
            "leaves": _iso(grabbed_at + library.grabbed_for),
        }

    return row


def _film_detail(query):
    program = query.get("program") or {}

    if program.get("available"):
        return "Out on NRK."

    start = rights_start(program)

    return f"Announced for {when(_iso(start))}." if start else "Not out yet."


def _series_detail(query):
    episodes = query.get("episodes", [])
    out = sum(1 for episode in episodes if episode["available"])
    coming = min(
        (
            start for episode in episodes
            if not episode["available"] and (start := rights_start(episode))
            and start > datetime.now(start.tzinfo)
        ),
        default=None,
    )
    text = f"{out} of {len(episodes)} episodes are out."

    return f"{text} The next is due {when(_iso(coming))}." if coming else text


def current_options(config):
    spec = config["spec"]
    height = re.search(r"height<=(\d+)", spec["video"].get("format", ""))

    return {
        "timeout": config["nrk"]["timeout"],
        "schedule": dict(config["schedule"]),
        "height": int(height.group(1)) if height else None,
        "hdr": spec["hdr"],
        "surround": any(track.get("channels") == 6 for track in spec["audio"]),
        "described": bool(spec.get("described_audio")),
        "subtitles": spec["subtitles"],
    }


def read_options(form, config):
    """What to show again, what to save by section, and what is wrong."""
    problems = []

    def number(field, label):
        text = form.get(field, "").strip()

        if text.isdecimal() and int(text) > 0:
            return int(text)

        problems.append(f"“{label}” must be a whole number above 0.")

        return text

    key = form.get("tmdb_key", "").strip()
    height = form.get("height", type=int)
    values = {
        "timeout": number("timeout", "Seconds to wait for NRK"),
        "schedule": {
            field: number(field, label) for field, label in INTERVALS.items()
        },
        "height": height if height in HEIGHTS else None,
        "hdr": "hdr" in form,
        "surround": "surround" in form,
        "described": "described" in form,
        "subtitles": [kind for kind in SUBTITLES if kind in form.getlist("subtitles")],
    }
    before = current_options(config)
    spec = {"hdr": values["hdr"], "subtitles": values["subtitles"]}

    # These can say more in the config file than the page shows, so they
    # are only written when changed here.
    if values["height"] != before["height"]:
        limit = f"[height<={values['height']}]" if values["height"] else ""
        spec["video"] = {"format": f"bestvideo{limit}"}

    if values["surround"] != before["surround"]:
        others = [
            track for track in config["spec"]["audio"] if track.get("channels") != 6
        ]
        spec["audio"] = [SURROUND, *others] if values["surround"] else others or [STEREO]

    if values["described"] != before["described"]:
        spec["described_audio"] = (
            DEFAULTS["spec"]["described_audio"] if values["described"] else None
        )

    return values, {
        # Left empty, the key stays where it is, which may be the environment.
        "tmdb": {"api_key": key} if key else {},
        "nrk": {"timeout": values["timeout"]},
        "schedule": values["schedule"],
        "spec": spec,
    }, problems


def _iso(moment):
    return moment.isoformat() if moment else None


def when(text):
    """An ISO time as local time."""
    moment = datetime.fromisoformat(text).astimezone()
    is_near = abs(moment - datetime.now(moment.tzinfo)) < timedelta(days=180)

    return f"{moment:%d %b %H:%M}" if is_near else f"{moment:%d %b %Y}"
