"""Notifications through an Apprise server, filtered to the configured
events, and the watch that notices when NRK or TMDB stops answering."""

import base64
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .http import FetchError

log = logging.getLogger(__name__)

TITLE_FOUND = "title_found"
OUTAGE = "outage"
KEY_REJECTED = "key_rejected"
EVENTS = {
    TITLE_FOUND: "a waiting title turns up on NRK",
    OUTAGE: "NRK or TMDB has stopped answering, and when it is back",
    KEY_REJECTED: "TMDB rejects the API key",
}
# What Apprise's server means by them.
ANSWERS = {
    204: "Apprise has nothing under that configuration key.",
    401: "Apprise does not accept the username and password.",
    403: "Apprise denies access to that configuration.",
    404: "Apprise has nothing under that configuration key.",
    424: "Apprise has no channel with that tag, or could not reach it.",
}


class Notifier:
    def __init__(self, config):
        self.config = config          # the "notifications" section
        self.undelivered = {}         # connection id -> why its last one was not

    def send(self, event, title, body, kind="info"):
        connections = [
            connection for connection in self.config["connections"]
            if event in connection["on"]
        ]
        log.info("%s: %s - %s", event, title, body)

        if connections:
            # Searches wait for the caller; they should not wait for this.
            threading.Thread(
                target=self.deliver, args=(connections, title, body, kind),
                daemon=True,
            ).start()

    def deliver(self, connections, title, body, kind):
        for connection in connections:
            error = post(connection, title, body, kind)
            self.undelivered[connection["id"]] = error

            if error:
                log.error("%s not told of %r: %s", connection["name"], title, error)


def test(connection):
    """The error, or None."""
    return post(connection, f"Test from {__package__}", "Notifications work.", "info")


def post(connection, title, body, kind):
    """Hand one message to the Apprise server. The error, or None."""
    user, password = connection["apprise_user"], connection["apprise_password"]
    credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
    key = quote(connection["apprise_key"], safe="")

    try:
        request = Request(
            f"{connection['apprise_url'].rstrip('/')}/notify/{key}",
            data=json.dumps({
                "title": title, "body": body, "type": kind, "tag": connection["tag"],
            }).encode(),
            headers={
                "Content-Type": "application/json",
                **({"Authorization": f"Basic {credentials}"} if user else {}),
            },
        )

        with urlopen(request, timeout=30) as response:
            return ANSWERS.get(response.status)
    except HTTPError as error:
        return ANSWERS.get(error.code, f"Apprise answered {error.code}.")
    except (OSError, ValueError, HTTPException) as error:
        return f"{connection['apprise_url']} cannot be reached: {error}"


def utc_now():
    return datetime.now(timezone.utc)


class Watch:
    """Runs every request to a service. A service that has not answered
    since some hours back is reported once, and once more when it does."""

    def __init__(self, notifier, connection, clock=utc_now):
        self.notifier = notifier
        self.connection = connection          # the "notifications" section
        self.clock = clock
        self.lock = threading.Lock()
        self.failing_since = {}
        self.reported = set()

    def __call__(self, service, request):
        try:
            answer = request()
        except FetchError as error:
            # Not found is an answer.
            if error.status in (400, 404):
                self._answered(service)
            else:
                self._failed(service, error)

            raise

        self._answered(service)

        return answer

    def _failed(self, service, error):
        with self.lock:
            since = self.failing_since.setdefault(service, self.clock())
            rejected = error.status == 401

            patience = timedelta(hours=self.connection["outage_hours"])

            if service in self.reported or not (
                rejected or self.clock() - since >= patience
            ):
                return

            self.reported.add(service)

        if rejected:
            self.notifier.send(
                KEY_REJECTED, f"{service} rejects the API key",
                "New titles cannot be looked up until it is replaced.", "failure",
            )
        else:
            self.notifier.send(
                OUTAGE, f"{service} is not answering",
                f"No answer since {since.astimezone():%d.%m. %H:%M}. Last error: {error}",
                "failure",
            )

    def _answered(self, service):
        with self.lock:
            self.failing_since.pop(service, None)

            if service not in self.reported:
                return

            self.reported.remove(service)

        self.notifier.send(OUTAGE, f"{service} answers again", "", "success")


def unwatched(_, request):
    return request()
