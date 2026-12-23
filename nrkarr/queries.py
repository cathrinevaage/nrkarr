"""Every series and film Sonarr and Radarr have asked for.

The list only decides what nrkarr looks for and puts in the feed; the
apps decide what to download. So an entry the app no longer wants is
harmless, and none is thrown away for being old - NRK may add the
title years later.

A query without an nrk_id is waiting, with one it is found, and a film
whose NZB was fetched is grabbed. Times are ISO strings in UTC.
"""

import json
import logging
import shutil
import threading
from copy import deepcopy
from pathlib import Path

log = logging.getLogger(__name__)


def key_for(kind, identifier):
    return f"{kind}:{identifier}"


def status(query):
    if query.get("grabbed_at"):
        return "grabbed"

    return "found" if query.get("nrk_id") else "waiting"


class Queries:
    """The list, on disk. Searches and the background checks write to
    it at once, so every change goes through the lock, and names only
    the fields it sets."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.entries = self._read()

    def _read(self):
        if not self.path.exists():
            return {}

        try:
            stored = json.loads(self.path.read_text())
        except ValueError:
            self._keep_copy(".corrupt")
            return {}

        if "queries" in stored:
            return stored["queries"]

        self._keep_copy(".bak")

        return _from_known_series(stored)

    def _keep_copy(self, suffix):
        copy = self.path.with_name(self.path.name + suffix)
        shutil.copy2(self.path, copy)
        log.warning("%s: kept the old file as %s", self.path, copy.name)

    def _write(self):
        """Through a temporary file, so a crash cannot leave half."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(
            json.dumps({"queries": self.entries}, ensure_ascii=False)
        )
        temporary.replace(self.path)

    def ensure(self, kind, identifier):
        """Store the query unless it is there already."""
        key = key_for(kind, identifier)

        with self.lock:
            if key not in self.entries:
                self.entries[key] = {"kind": kind, "id": identifier}
                self._write()

        return key

    def get(self, key):
        with self.lock:
            return deepcopy(self.entries.get(key))

    def update(self, key, **fields):
        """Set fields on a query that still exists."""
        with self.lock:
            if key not in self.entries:
                return

            self.entries[key].update(fields)
            self._write()

    def forget(self, key):
        with self.lock:
            if self.entries.pop(key, None) is not None:
                self._write()

    def all(self):
        """A snapshot of (key, query) pairs."""
        with self.lock:
            return list(deepcopy(self.entries).items())


def _from_known_series(stored):
    """The file used to be {tvdbid: {slug, title}}."""
    return {
        key_for("series", int(tvdb_id)): {
            "kind": "series",
            "id": int(tvdb_id),
            "nrk_id": entry["slug"],
            "title": entry["title"],
        }
        for tvdb_id, entry in stored.items()
    }
