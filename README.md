# nrkarr

A Newznab indexer for [NRK TV](https://tv.nrk.no). Sonarr and Radarr
search it like any usenet indexer; what it hands back are releases
whose "NZB" carries a download spec for [ytdlparr](https://github.com/cathrinevaage/ytdlparr),
which fetches the episode or film with yt-dlp.

nrkarr knows nothing about downloading. ytdlparr knows nothing about NRK.

## How a search works

```
Sonarr   tvsearch?tvdbid=457520&season=1&ep=1
nrkarr   tvdbid  -> TMDB /find        -> original_name "LIS", original_language "no"
         "LIS"   -> psapi /search     -> serie/lis
         tvdbid  -> Skyhook           -> Sonarr's title "Still Breathing"
         lis, 1  -> psapi /seasons/1  -> episodes with sequenceNumber, prfId
         -> Still.Breathing.S01E01.Nattevakt.1080p.NRK.WEB-DL.DD5.1.H.264-Nrkarr
Sonarr   grabs -> GET /nzb/<token> -> faux NZB with the job spec -> ytdlparr
```

The TMDB hop exists because TVDB (and so Sonarr) holds the English
title - tvdb 457520 is "Still Breathing" - while NRK only knows the
series as "LIS". TMDB's `original_name` is the bridge.

Releases go out under Sonarr's own title. Sonarr refuses to import a
download whose name it cannot match to the series ("matched to series
by ID"), so NRK's title will not do. The title comes from Skyhook, the
public metadata service Sonarr itself uses; it needs no key. If Skyhook
does not answer within 3 seconds, nrkarr uses the title remembered from
an earlier search, and failing that NRK's.

Only NRK series whose title is exactly the original title, a Norwegian
alternative title or a Norwegian translation (ignoring case) count.
psapi's search is fuzzy, and a fuzzy hit for a series NRK does not
carry must never become a release. When several NRK series share the
title, the one whose production year matches TMDB's first-air year
wins; if that does not single one out, the search returns nothing
rather than guessing.

### Films

```
Radarr   movie?tmdbid=38323   (or imdbid=0076340)
nrkarr   tmdbid  -> TMDB /movie        -> "Мама", NO alt title "Med Grimm og gru",
                                          no translation "Med Grimm Og Gru"; "Mama", 1977
         each    -> psapi /search      -> program/FBUA61001682 "Med Grimm og Gru"
         -> Mama.1977.720p.NRK.WEB-DL.AAC2.0.H.264-Nrkarr   (attrs tmdbid, imdb)
```

NRK lists a foreign film under its Norwegian title, so a film matches
an NRK programme (psapi type `program`, not `serie`) whose title is
exactly its original title, a Norwegian alternative title or a
Norwegian translation, all from TMDB. The English title is left out:
a common English word would match programmes that are not the film.

An exact title is not enough: NRK's *Nordlys* is six minutes long, the
film of that name is not. So the length decides, even for a lone match:

- NRK's length must be 0.87-1.10 of TMDB's runtime, or within 2
  minutes of it.
- The closest wins. A copy sped up from 24 to 25 fps counts as exact.
- Within 3 percentage points of each other, the closest production year
  wins. Still a tie: nothing.
- With no runtime on TMDB, a lone match is taken if NRK's production
  year is within 3 of the release year.

NRK's year alone is not trusted (1981 against 1977 here).

The release is named with TMDB's title and release year, which is what
Radarr knows the film by, and carries `tmdbid` and `imdb` attrs. A
film without a TMDB release year is refused, since Radarr cannot match
a name with none. It is offered only inside NRK's rights window.

## RSS

Sonarr and Radarr search once, when something is added, and rely on RSS
after that. Those polls carry no id, so nrkarr remembers what it has been
asked for, in `server.state`, and keeps looking. A poll is answered
from that file, newest first, capped at 100, without asking anyone.

Every search is stored before anything is looked up, so a failure at
NRK or TMDB only delays it. From then on a query is:

- **waiting** - not on NRK. Every hour nrkarr fetches NRK's index of
  everything on NRK TV, one request, and looks for all waiting titles in
  it. A title starting with a letter the index leaves out (Á, Š) is
  searched for once a day instead. There is no age limit, and a waiting
  title costs nothing at NRK.
- **found** - in the feed while NRK has it. A series is checked once a
  day. Episodes NRK has announced come with the minute they are due, and
  the series is checked then too, and every hour if one is late. A film
  that leaves NRK goes back to waiting.
- **grabbed** - a film whose NZB was fetched. It is no longer checked,
  stays in the feed for 30 days in case the download is lost, and is then
  forgotten. Searching for it again starts it over.

Titles are read again from TMDB and Skyhook once a week, so a Norwegian
title added there later is picked up. Something removed from Sonarr or
Radarr stays on the list, which is harmless: the apps ignore feed items
they do not want.

Not covered: something added *without* a search is never asked for, so
nrkarr does not know of it. Search for it once.

A bare `t=movie` gets only films, a bare `t=tvsearch` only series; a
bare `t=search` goes by its `cat` (2xxx films, 5xxx series, none
both). `/health` counts the queries by state.

## Setup

### Config

Copy [`config.example.yml`](config.example.yml) to `/config/config.yml`.
Only `tmdb.api_key` is required - a free
[TMDB API key](https://www.themoviedb.org/settings/api) (either the v3
key or the v4 read access token). Everything else has defaults.

| key | what |
|---|---|
| `server.api_key` | what Sonarr and Radarr send as `apikey` |
| `server.url_base` | prefix when behind a reverse proxy |
| `server.state` | what has been asked for; keep it on the volume. A file from before films were supported is taken over, and kept as `.bak` |
| `spec.*` | what the job spec asks for - see [What gets downloaded](#what-gets-downloaded) |
| `release.*` | release-name parts. Resolution, codecs, HDR and size come from the streams NRK has; `resolution`, `video_codec`, `audio_codec` and `bitrate_mbps` are used when NRK's stream list cannot be read. `mono_audio_codec` and `surround_audio_codec` name one- and six-channel audio |
| `cache.ttl` | seconds before a new search checks the same series at NRK again |
| `schedule.*` | how often to check - see [RSS](#rss): `index_minutes` (60), `series_hours` (24), `titles_days` (7); and `grabbed_days` (30), how long a grabbed film stays listed |
| `notifications.*` | set in the [web UI](#web-ui): any number of connections, each to one tag on an Apprise server, with its own events: a waiting title turns up (or an announced film is out), NRK or TMDB has not answered for `outage_hours` (and when it does again), and TMDB rejects the key |

Sonarr acts on the advertised size. It is the length times the average
bitrate NRK lists for the stream that gets downloaded.

### Web UI

`http://<host>:9121` asks you to create an account on the first visit.
Do that right after installing: until then, whoever gets there first can.
It has:

- **Titles**: everything Sonarr and Radarr have searched for, whether it is
  waiting, found or grabbed, and why a waiting one is not found. Each can
  be checked now, or removed.
- **Settings**: the TMDB key, how often to check, and which resolution,
  audio and subtitles to download.
- **Notifications**.

What you save there goes in `settings.json` beside the config file, takes
effect at once, and wins over both the config file and the environment.
To choose a new username or password, set `login` to `null` in that file and restart.
Sonarr, Radarr and Prowlarr use the API key and not this login.

### Environment overrides

Any scalar or list setting can be set from the environment as
`NRKARR_<SECTION>_<KEY>`, which wins over the file:

```
NRKARR_TMDB_API_KEY=...
NRKARR_SERVER_API_KEY=...
NRKARR_SERVER_STATE=/config/known-series.json
NRKARR_SPEC_SUBS=nb-nor,nb-ttv
```

With those two keys in the environment no config file is needed at
all; the defaults cover the rest.

### Compose

```yaml
services:
  nrkarr:
    image: ghcr.io/cathrinevaage/nrkarr:latest
    container_name: nrkarr
    user: ${PUID}:${PGID}
    environment:
      - TZ=${TZ}
      - NRKARR_SERVER_API_KEY=${NRKARR_API_KEY}
      - NRKARR_TMDB_API_KEY=${TMDB_API_KEY}
      - NRKARR_SERVER_STATE=/config/known-series.json
    ports:
      - "9121:9121"
    volumes:
      - ./nrkarr:/config
    restart: unless-stopped
```

The image has no PUID/PGID handling of its own; `user:` is how it runs
as your media user, and the `/config` directory must be writable by
that uid. With the two keys in the environment no config file is
needed.

## Adding it to Sonarr and Radarr

Two routes. Either way, one setting in each app is mandatory and is
covered after both.

### Directly

In each app, Settings → Indexers → Add → Newznab:

| field | value |
|---|---|
| URL | `http://nrkarr:9121` |
| API Path | `/api` |
| API Key | `NRKARR_API_KEY` |
| Categories | 5000 in Sonarr, 2000 in Radarr |
| Download Client | **ytdlparr** |

### Through Prowlarr

Indexers → Add → **Generic Newznab**:

| field | value |
|---|---|
| Url | `http://nrkarr:9121` - with the port; without it Prowlarr tries port 80 |
| API Path | `/api` |
| API Key | `NRKARR_API_KEY` |
| **Sync Profile** | one with **RSS and Automatic Search enabled** |
| Download Client | ytdlparr - governs grabs made from Prowlarr's own UI only |

**Check the Sync Profile.** The form pre-selects one, and if that is
an interactive-only profile the indexer syncs into Sonarr and Radarr
with RSS and Automatic Search off: manual searches work, monitoring
does nothing, and nothing tells you why. What Sonarr ended up with:

```sh
curl -s -H "X-Api-Key: $SONARR_API_KEY" http://sonarr:8989/api/v3/indexer \
  | jq -c '.[] | select(.name | test("nrkarr")) | {enableRss, enableAutomaticSearch, enableInteractiveSearch, downloadClientId}'
```

All three should be `true`; the same call against Radarr
(`http://radarr:7878`, `$RADARR_API_KEY`) checks that side. Prowlarr
forwards `tvdbid`, `tmdbid` and `imdbid` to nrkarr, and
it preserves the Download Client pin (below) on every sync. Its own
search box sends free text with no id, so searching nrkarr from
Prowlarr returns nothing - search from Sonarr or Radarr. Prowlarr's
test search reports "no results" until the first search has populated the
[RSS](#rss) store; that is a warning, not a failure.

nrkarr advertises TV (5000) and Movies (2000) categories, so Prowlarr
syncs it to both Sonarr and Radarr.

### The Download Client pin

In Sonarr and in Radarr, on the nrkarr indexer entry - the one added
directly or the one Prowlarr synced - set **Download Client** to
ytdlparr. Radarr needs ytdlparr added as a download client first, with
a category of its own (e.g. `movies`); see ytdlparr's README. What nrkarr
serves as an "NZB" is a job spec only ytdlparr understands; left on
"Any", the app hands the grab to whichever usenet client it picks, and
a real SABnzbd fails it with no articles to fetch. The reverse -
keeping real NZBs out of ytdlparr - needs no per-indexer work: give
your real usenet client a higher Client Priority than ytdlparr. See
[ytdlparr's README](https://github.com/cathrinevaage/ytdlparr#routing-only-job-specs-must-reach-ytdlparr).

### Custom format and score

Releases carry the group `Nrkarr`. A custom format matching it, scored
in every quality profile of Sonarr and of Radarr, is what makes them
grab them - and the score must clear each profile's *minimum custom
format score*, or the release is rejected as below minimum however
good it is. Nothing else in the release name earns points.

Create the format and score it 1000 in every profile, from anywhere
that can reach Sonarr; for Radarr, run it again with
`S=http://radarr:7878/api/v3` and `$RADARR_API_KEY`:

```sh
S=http://sonarr:8989/api/v3; K="X-Api-Key: $SONARR_API_KEY"
if ! curl -s -H "$K" $S/customformat | jq -e '.[] | select(.name=="Nrkarr")' >/dev/null; then
  curl -s -H "$K" -H 'Content-Type: application/json' -X POST $S/customformat \
    -d '{"name":"Nrkarr","includeCustomFormatWhenRenaming":false,"specifications":[{"name":"Nrkarr","implementation":"ReleaseTitleSpecification","negate":false,"required":true,"fields":[{"name":"value","value":"-Nrkarr\\b"}]}]}' >/dev/null
fi
for id in $(curl -s -H "$K" $S/qualityprofile | jq '.[].id'); do
  curl -s -H "$K" $S/qualityprofile/$id \
    | jq '.formatItems |= map(if .name=="Nrkarr" then .score=1000 else . end)' \
    | curl -s -H "$K" -H 'Content-Type: application/json' -X PUT $S/qualityprofile/$id -d @- \
    | jq -c '{name, minFormatScore, nrkarr: [.formatItems[] | select(.name=="Nrkarr") | .score]}'
done
```

Both apps add a new format to every profile at score 0, which is why
the loop finds it everywhere. If recyclarr manages your profiles with
`reset_unmatched_scores` on, declare the score there instead, or it
is zeroed on the next sync.

### Checking it

Resolve a series or a film by hand, from inside the container - `127.0.0.1`,
not `localhost`, which resolves to IPv6 first on IPv6-enabled compose
networks while the app listens on IPv4:

```sh
docker compose exec nrkarr sh -c 'wget -qO- "http://127.0.0.1:9121/api?t=tvsearch&tvdbid=457520&season=1&ep=1&apikey=$NRKARR_SERVER_API_KEY"'
docker compose exec nrkarr sh -c 'wget -qO- "http://127.0.0.1:9121/api?t=movie&tmdbid=38323&apikey=$NRKARR_SERVER_API_KEY"'
```

One `<item>` back means the whole chain - TMDB, NRK, release naming -
works. The log says how each search resolved:

```
INFO nrkarr.library: series:457520 -> lis (Still Breathing)
INFO nrkarr.library: series:81189: nothing on NRK titled exactly ['Breaking Bad']
INFO nrkarr.library: movie:38323 -> FBUA61001682 (Mama)
INFO nrkarr.library: movie:603: nothing on NRK titled exactly ['The Matrix']
```

NRK is geo-blocked to Norway. nrkarr's own lookups work from anywhere;
the fetch ytdlparr does must originate in Norway.

## What gets downloaded

Per episode nrkarr builds a [tracks-mode spec](https://github.com/cathrinevaage/ytdlparr#tracks-mode)
from what NRK actually publishes for that programme:

- **Video** - `spec.video.format`, default `bestvideo[height<=1080]`.
  Some programmes have an HDR (HLG) stream beside the normal one, and
  yt-dlp takes it without seeing that it is HDR. nrkarr asks for the
  normal one unless `spec.hdr` is true; when NRK only has HDR, the
  release name says so.
- **Audio** - `spec.audio` names channel counts, not selectors, because
  yt-dlp exposes neither channels nor bitrate for NRK's audio groups.
  nrkarr reads the programme's HLS master, finds the group with that
  many channels (the high-bitrate one when several have it) and emits
  `bestaudio[format_id^=<group>]`. Defaults: 5.1 as default track
  (optional - dropped when the programme has none), stereo required.
  NRK's 6-channel group is AC-3, hence `DD5.1` in the release name.
  The audio is tagged Norwegian when TMDB says the original is. For a
  foreign original NRK's own tag is used, except that "Norwegian" only
  counts when the subtitles are all of type `ttv` (Norwegian speech, so
  a dub): NRK also puts it on foreign speech with translated subtitles.
  Those are left undetermined.
- **Synstolking** - NRK publishes audio description as a sibling
  programme, `<id>SYNS`, with the same cut. When it is playable its
  stereo track is added, titled per `spec.described_audio` and flagged
  `visual_impaired`.
- **Subtitles** - all renditions in the HLS master, which is where the
  plain "Norsk" track lives; yt-dlp never lists it because the NRK
  extractor fetches the master with subtitles stripped. Names come from
  NRK, `hearing_impaired` from the master's characteristics, `forced`
  from the name matching `spec.forced_title_pattern`, or for a plain
  track beside one named "på all tale". If the master
  cannot be read, psapi's two files are used (forced and SDH).

For episode 1 of LIS that is: 5.1, stereo, Synstolking; Norsk,
Norsk – kun ved annet språk (forced), Norsk – med lydbeskrivelser (SDH).
Episode 8 has no foreign dialogue and so no forced file; the list
follows the programme.

## The faux NZB

Newznab's download URL is opaque to Sonarr, so what nrkarr serves at
`/nzb/<token>` is NZB-shaped but carries a job spec:

```xml
<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
  <head>
    <meta type="name">Still Breathing - S01E01 - Nattevakt</meta>
    <meta type="ytdlpspec">{"url": "https://tv.nrk.no/se?v=MDRE23000124", ...}</meta>
  </head>
</nzb>
```

The token encodes only the programme id and the name; the rest of the
spec is assembled from `spec.*` when the NZB is rendered, so it is
stateless across restarts. The spec format is documented in
[ytdlparr](https://github.com/cathrinevaage/ytdlparr#the-job-spec).

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install flask pyyaml
.venv/bin/python -m unittest discover -s tests -t .
NRKARR_CONFIG=config.yml .venv/bin/python -m nrkarr
```

The tests do not touch the network. The NRK API (`psapi.nrk.no`) is
public and needs no key, so anything in `psapi.py` can be tried by
hand.
