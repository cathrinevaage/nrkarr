"""Newznab XML: the capabilities document and the search results."""

from email.utils import format_datetime, parsedate_to_datetime
from xml.sax.saxutils import escape, quoteattr

CATEGORY_TV = "5000"
CATEGORY_MOVIES = "2000"

CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<caps>
  <server title="nrkarr" />
  <limits max="100" default="100" />
  <searching>
    <search available="yes" supportedParams="q" />
    <tv-search available="yes" supportedParams="q,tvdbid,season,ep" />
    <movie-search available="yes" supportedParams="q,imdbid,tmdbid" />
    <audio-search available="no" supportedParams="q" />
    <book-search available="no" supportedParams="q" />
  </searching>
  <categories>
    <category id="2000" name="Movies">
      <subcat id="2040" name="Movies/HD" />
    </category>
    <category id="5000" name="TV">
      <subcat id="5040" name="TV/HD" />
    </category>
  </categories>
</caps>
"""

# Newznab attr name -> release key, for whichever the release carries.
ID_ATTRIBUTES = (
    ("tvdbid", "tvdb_id"),
    ("season", "season"),
    ("episode", "episode"),
    ("tmdbid", "tmdb_id"),
    ("imdb", "imdb"),
)


def attribute(name, value):
    return f'      <newznab:attr name="{name}" value={quoteattr(str(value))} />'


def item(release):
    """One release. Sonarr and Radarr read title, size and the
    enclosure URL; the attrs let them match without reparsing the
    name."""
    attributes = [
        attribute("category", release["category"]),
        attribute("size", release["size"]),
        *[
            attribute(name, release[key])
            for name, key in ID_ATTRIBUTES
            if key in release
        ],
    ]

    return "\n".join([
        "    <item>",
        f"      <title>{escape(release['title'])}</title>",
        f"      <guid isPermaLink=\"false\">{escape(release['guid'])}</guid>",
        f"      <link>{escape(release['link'])}</link>",
        f"      <pubDate>{release['published']}</pubDate>",
        (
            f"      <enclosure url={quoteattr(release['link'])} "
            f"length=\"{release['size']}\" "
            'type="application/x-nzb" />'
        ),
        *attributes,
        "    </item>",
    ])


def feed(releases):
    items = "\n".join(item(release) for release in releases)

    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" '
        'xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">',
        "  <channel>",
        "    <title>nrkarr</title>",
        "    <description>NRK TV as a Newznab indexer</description>",
        items,
        "  </channel>",
        "</rss>",
        "",
    ])


def published(release_date):
    """psapi gives an ISO timestamp; RSS wants RFC 822."""
    from datetime import datetime

    if not release_date:
        return ""

    return format_datetime(datetime.fromisoformat(release_date))


def published_at(release):
    """Seconds since the epoch, to sort on: the RFC 822 text itself
    sorts by weekday name. Undated releases come out oldest."""
    if not release["published"]:
        return 0

    return parsedate_to_datetime(release["published"]).timestamp()
