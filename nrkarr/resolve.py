"""Deciding which NRK title a query means.

Titles must match exactly, ignoring case: psapi's search is fuzzy, and
a fuzzy hit must never become a release. What is left is telling apart
titles that several programmes share.
"""

# NRK's length over TMDB's, measured on NRK's film page (December
# 2026): real matches ran from 0.88 to 1.08.
SHORTEST = 0.87
LONGEST = 1.10
# TMDB counts whole minutes, which is a large share of a short film.
SLACK_MINUTES = 2
# Television often runs 24 fps films at 25.
PAL_SPEEDUP = 25 / 24
# Closer than this, length does not say which programme is the film.
TOO_CLOSE = 0.03
YEARS_APART = 3


def exact_matches(hits, titles):
    """Ids of the hits titled exactly one of the titles, each once."""
    wanted = {title.casefold() for title in titles}

    return list(dict.fromkeys(
        hit_id(hit)
        for hit in hits
        if hit.get("title", "").strip().casefold() in wanted
    ))


def hit_id(hit):
    """psapi returns "serie/lis"; the catalogue wants "lis"."""
    return hit.get("url", "").split("/")[-1] or hit.get("id", "")


def pick_series(slugs, year, production_year):
    """One match is taken as read. Several are split on production
    year, or left alone when that does not single one out."""
    if len(slugs) == 1:
        return slugs[0]

    matching = [
        slug
        for slug in slugs
        if year is not None and production_year(slug) == year
    ]

    return matching[0] if len(matching) == 1 else None


def pick_movie(programs, runtime, year):
    """The programme that is the film, or None. programs maps prfId to
    psapi's details; runtime is TMDB's, in minutes.

    Length is checked even for a lone match: NRK's six-minute Nordlys
    is not the film of that name."""
    timed = {
        prf_id: _minutes(program)
        for prf_id, program in programs.items()
        if _minutes(program)
    }

    if not runtime or not timed:
        return _lone_by_year(programs, year)

    errors = {
        prf_id: _length_error(minutes, runtime)
        for prf_id, minutes in timed.items()
        if _fits(minutes, runtime)
    }

    if not errors:
        return None

    best = min(errors.values())
    close = [
        prf_id for prf_id, error in errors.items()
        if error - best <= TOO_CLOSE
    ]

    return close[0] if len(close) == 1 else _closest_year(close, programs, year)


def _minutes(program):
    return ((program.get("duration") or {}).get("seconds") or 0) / 60


def _fits(minutes, runtime):
    if abs(minutes - runtime) <= SLACK_MINUTES:
        return True

    return SHORTEST <= minutes / runtime <= LONGEST


def _length_error(minutes, runtime):
    """How far off the length is, taking a sped-up copy as exact."""
    ratio = minutes / runtime

    return min(abs(ratio - 1), abs(ratio * PAL_SPEEDUP - 1))


def _years_off(program, year):
    produced = program.get("productionYear")

    if produced is None or year is None:
        return None

    return abs(produced - year)


def _lone_by_year(programs, year):
    if len(programs) != 1:
        return None

    [(prf_id, program)] = programs.items()
    off = _years_off(program, year)

    return prf_id if off is not None and off <= YEARS_APART else None


def _closest_year(prf_ids, programs, year):
    off = {prf_id: _years_off(programs[prf_id], year) for prf_id in prf_ids}
    known = [years for years in off.values() if years is not None]

    if not known:
        return None

    closest = [prf_id for prf_id in prf_ids if off[prf_id] == min(known)]

    return closest[0] if len(closest) == 1 else None


def why_no_movie(programs, runtime, year):
    """What the web UI says when pick_movie() finds none."""
    if not programs:
        return "NRK had a programme with this title, but it is not there now."

    lengths = sorted({
        round(_minutes(program)) for program in programs.values()
        if _minutes(program)
    })

    if runtime and lengths:
        listed = ", ".join(str(minutes) for minutes in lengths)

        if not any(_fits(_minutes(program), runtime) for program in programs.values()):
            return (
                f"NRK has the title, but its length is {listed} min "
                f"and the film's is {runtime} min."
            )

        return "NRK has several programmes that could be this film."

    return f"NRK has the title, but nothing shows that it is the film from {year}."
