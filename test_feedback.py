"""Synthetic feedback, temporary inbox, mocked SMTP only."""
import json
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask
import feedback


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        def mock(target, **options):
            obj = patch(target, **options)
            self.addCleanup(obj.stop)
            return obj.start()
        mock("feedback.Path.home", return_value=self.home)
        self.ssl = mock("feedback.smtplib.SMTP_SSL")
        self.smtp = mock("feedback.smtplib.SMTP")
        env = patch.dict("os.environ", clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.access = SimpleNamespace(host=None)
        app = Flask(__name__)
        feedback.install(app, self.access)
        self.client = app.test_client()
        self.form = {"message": "合成テスト", "category": "feature"}
        self.env = dict(TITAN_SMTP_HOST="smtp.example.org", TITAN_SMTP_FROM="app@example.org",
                        TITAN_FEEDBACK_TO="admin@example.org")

    def post(self, origin="http://localhost", **data):
        return self.client.post("/api/feedback", json={**self.form, **data},
                                headers={"Origin": origin} if origin else {})

    def test_consent_and_private_storage(self):
        with patch.dict("os.environ", self.env):
            response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["notification"], "not_requested")
        path = next(self.home.rglob("*.json"))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(json.loads(path.read_text())["message"], self.form["message"])
        self.assertEqual(self.post(notify=True).json["notification"], "unconfigured")
        self.ssl.assert_not_called()
        self.smtp.assert_not_called()

    def test_validation(self):
        for data in ({"category":"test"}, {"message":" "}, {"message":"a"*2001},
                     {"notify":1}, {"to":"elsewhere@example.org"}):
            self.assertEqual(self.post(**data).status_code, 400)
        self.assertEqual(self.post(message="a"*17000).status_code, 413)
        self.assertEqual(self.post(None).status_code, 403)
        self.access.host = "viewer.example.org"
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.post("https://viewer.example.org").status_code, 201)

    def test_limit(self):
        with patch("feedback.time.monotonic", return_value=10):
            for _ in range(5):
                self.assertEqual(self.post().status_code, 201)
            self.assertEqual(self.post().status_code, 429)
        with patch("feedback.time.monotonic", return_value=611):
            self.assertEqual(self.post().status_code, 201)

    def test_settings_and_password_file(self):
        settings = lambda: self.client.get("/api/feedback").json
        self.assertEqual(settings(), {"recipient": None, "smtp": False})
        secret = self.home / "password"
        with patch.dict("os.environ", self.env, TITAN_SMTP_USER="app", TITAN_SMTP_PASSWORD_FILE=str(secret)):
            self.assertEqual(settings(), {"recipient": "admin@example.org", "smtp": False})
            secret.write_text("synthetic-secret\n")
            self.assertEqual(settings(), {"recipient": "admin@example.org", "smtp": True})
            self.assertTrue(self.post(notify=True).json["notified"])
            self.ssl.return_value.login.assert_called_once_with("app", "synthetic-secret")

    def test_tls_and_errors(self):
        with patch.dict("os.environ", self.env):
            self.assertTrue(self.post(notify=True).json["notified"])
            self.assertEqual(self.ssl.return_value.send_message.call_args.kwargs["to_addrs"],
                             ["admin@example.org"])
            with patch.dict("os.environ", TITAN_SMTP_PORT="587"):
                self.smtp.return_value.starttls.side_effect = OSError("private")
                result = self.post(notify=True)
                self.assertEqual(result.json["notification"], "failed")
                self.assertTrue(result.json["saved"])
                self.smtp.return_value.send_message.assert_not_called()
            with patch("feedback._store", side_effect=OSError("private")):
                self.assertEqual(self.post(notify=True).status_code, 500)
            self.ssl.assert_called_once()


if __name__ == "__main__":
    unittest.main()
