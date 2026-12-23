"""The web UI: who gets in, and that what is saved is used and kept."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nrkarr.app import create_app
from nrkarr.config import DEFAULTS, merge
from nrkarr.notify import Notifier
from nrkarr.settings import Settings

FORM = {
    "name": "Urgent",
    "apprise_url": "http://apprise:9122", "apprise_key": "mediastack",
    "apprise_user": "notify", "apprise_password": "secret", "tag": "nrkarr",
    "on": ["outage"], "action": "save",
}
ACCOUNT = {"username": "me", "new-password": "pass", "confirm-password": "pass"}
LOGIN = {"username": "me", "password": "pass"}
PAGE = "/settings/notifications"
NEW = f"{PAGE}/new"


class WebTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"
        self.config = merge(DEFAULTS, {
            "server": {"state": str(Path(directory.name) / "state.json")},
        })
        app = create_app(self.config, Settings(self.path, self.config))
        self.client = app.test_client()

    def test_nothing_is_shown_or_saved_without_a_login(self):
        self.client.post("/register", data=ACCOUNT)
        self.client.post("/logout")

        for answer in (self.client.get(PAGE), self.client.post(NEW, data=FORM)):
            self.assertEqual((answer.status_code, answer.location), (302, "/login"))

        self.assertEqual(self.connections(), [])

    def connections(self):
        return self.config["notifications"]["connections"]

    def test_a_second_visitor_cannot_create_an_account(self):
        self.client.post("/register", data=ACCOUNT)
        self.client.post("/logout")
        self.client.post("/register", data={**ACCOUNT, "username": "x"})
        self.assertEqual(self.client.get(PAGE).status_code, 302)
        self.client.post("/login", data={**LOGIN, "password": "x"})
        self.assertEqual(self.client.get(PAGE).status_code, 302)
        self.client.post("/login", data=LOGIN)
        self.assertEqual(self.client.get(PAGE).status_code, 200)

    def test_registering_again_while_logged_in_changes_nothing(self):
        self.client.post("/register", data=ACCOUNT)
        before = self.path.read_text()
        answer = self.client.get("/register")
        self.client.post("/register", data={**ACCOUNT, "username": "x"})

        self.assertEqual((answer.status_code, answer.location), (302, "/titles"))
        self.assertEqual(self.path.read_text(), before)

    def test_a_form_on_another_site_is_refused(self):
        self.client.post("/register", data=ACCOUNT)
        answer = self.client.post(NEW, data=FORM, headers={"Origin": "http://elsewhere"})

        self.assertEqual(answer.status_code, 403)

    def test_what_is_saved_is_used_at_once_and_after_a_restart(self):
        self.client.post("/register", data=ACCOUNT)
        self.client.post(NEW, data=FORM)
        [connection] = self.connections()
        edit = f"{PAGE}/{connection['id']}"
        self.client.post(edit, data={
            **FORM, "name": "Renamed", "apprise_password": "",
        })
        restarted = merge(DEFAULTS, {})
        Settings(self.path, restarted)

        self.assertEqual(self.connections()[0]["name"], "Renamed")
        self.assertEqual(self.connections()[0]["apprise_password"], "secret")
        self.assertEqual(restarted["notifications"]["connections"], self.connections())
        self.assertNotIn('value="secret"', self.client.get(edit).text)
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_a_test_uses_the_form_and_saves_nothing(self):
        self.client.post("/register", data=ACCOUNT)

        with patch("nrkarr.notify.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.status = 200
            page = self.client.post(NEW, data={**FORM, "action": "test"})

        sent = urlopen.call_args.args[0]
        self.assertEqual(sent.full_url, "http://apprise:9122/notify/mediastack")
        self.assertEqual(json.loads(sent.data)["tag"], "nrkarr")
        # Saving next must not lose the password.
        self.assertIn('value="secret"', page.text)
        self.assertEqual(self.connections(), [])

    def test_an_event_goes_to_the_connections_that_have_it(self):
        self.client.post("/register", data=ACCOUNT)
        self.client.post(NEW, data=FORM)
        # On the same server, so its password need not be typed again.
        self.client.post(NEW, data={
            **FORM, "name": "Rest", "tag": "rest", "apprise_password": "",
            "on": ["title_found"],
        })
        urgent, rest = self.connections()
        self.assertEqual(rest["apprise_password"], "secret")

        with patch("nrkarr.notify.threading.Thread") as thread:
            notifier = Notifier(self.config["notifications"])
            notifier.send("outage", "Title", "Body")
            notifier.send("title_found", "Title", "Body")

        told = [call.kwargs["args"][0] for call in thread.call_args_list]
        self.assertEqual(told, [[urgent], [rest]])
        self.client.post(f"{PAGE}/{urgent['id']}", data={"action": "delete"})
        self.assertEqual(self.connections(), [rest])


if __name__ == "__main__":
    unittest.main()
