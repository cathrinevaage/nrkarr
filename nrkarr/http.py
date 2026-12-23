"""Minimal JSON-over-HTTP helper, stdlib only."""

import gzip
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class FetchError(Exception):
    """A request failed, or returned something that is not JSON.
    status is the HTTP status, or None when there was no answer."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def get_json(url, params=None, headers=None, timeout=20):
    """GET a URL and parse the response as JSON. Errors name the URL
    without its query, which can hold an API key."""
    query = urlencode(params or {})
    target = f"{url}?{query}" if query else url

    request = Request(
        target, headers={"Accept-Encoding": "gzip", **(headers or {})}
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()

            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)

            return json.loads(body)
    except HTTPError as error:
        raise FetchError(f"{url} returned {error.code}", error.code) from error
    except (OSError, ValueError, EOFError) as error:
        raise FetchError(f"{url} failed: {error}") from error
