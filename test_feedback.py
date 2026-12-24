"""Use temporary inboxes and a mocked Telegram connection."""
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
        self.enterContext(patch("feedback.Path.home", return_value=self.home))
        self.connection = self.enterContext(patch("feedback.http.client.HTTPSConnection"))
        self.enterContext(patch.dict("os.environ", clear=True))
        self.access = SimpleNamespace(host=None)
        app = Flask(__name__)
        feedback.install(app, self.access)
        self.client = app.test_client()
        self.form = {"message": "合成テスト MEDIA:/private/example.svs", "category": "feature"}
        secret = self.home / "private-token"
        secret.write_text("123456:" + "a" * 32, encoding="utf-8")
        self.settings = dict(TITAN_TELEGRAM_BOT_TOKEN_FILE=str(secret),
                             TITAN_TELEGRAM_CHAT_ID="-1001234567890")

    def post(self, origin="http://localhost", **data):
        return self.client.post("/api/feedback", json={**self.form, **data},
                                headers={"Origin": origin} if origin else {})

    def test_private_storage_without_telegram(self):
        self.assertEqual(self.client.get("/api/feedback").json, {"telegram": False})
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["notification"], "unconfigured")
        path = next(self.home.rglob("*.json"))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(json.loads(path.read_text())["message"], self.form["message"])
        with patch.dict("os.environ", self.settings):
            feedback._deliver_pending()
        self.connection.assert_not_called()

    def test_validation(self):
        for data in ({"category":"test"}, {"category":[]}, {"message":" "}, {"message":"a"*2001},
                     {"notify":1}, {"to":"elsewhere"}):
            self.assertEqual(self.post(**data).status_code, 400)
        self.assertEqual(self.post(message="a"*17000).status_code, 413)
        self.assertEqual(self.post(None).status_code, 403)
        self.access.host = "viewer.example.org"
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.post("https://viewer.example.org").status_code, 201)

    def test_legacy_email_form_is_accepted_without_telegram_delivery(self):
        with patch.dict("os.environ", self.settings):
            for value in (False, True):
                with self.subTest(notify=value):
                    response = self.post(notify=value)
                    self.assertEqual(response.status_code, 201)
                    self.assertTrue(response.json["saved"])
                    self.assertEqual(response.json["notification"], "legacy_form")
            self.assertEqual(self.post().json["notification"], "pending")
        self.connection.assert_not_called()

    def test_limit(self):
        with patch("feedback.time.monotonic", return_value=10):
            for _ in range(5):
                self.assertEqual(self.post().status_code, 201)
            self.assertEqual(self.post().status_code, 429)
        with patch("feedback.time.monotonic", return_value=611):
            self.assertEqual(self.post().status_code, 201)

    def test_configured_feedback_retries_then_records_success(self):
        connection = self.connection.return_value
        reply = connection.getresponse.return_value
        with patch.dict("os.environ", self.settings):
            self.assertEqual(self.client.get("/api/feedback").json, {"telegram": True})
            record = self.post().json
            self.assertEqual(record["notification"], "pending")
            self.connection.assert_not_called()
            path = next(self.home.rglob("*.json"))
            reply.status = 429
            feedback._deliver_pending()
            self.assertEqual(json.loads(path.read_text())["telegram"], "pending")
            reply.status = 200
            reply.read.return_value = b'{"ok":true}'
            feedback._deliver_pending()
            self.assertEqual(json.loads(path.read_text())["telegram"], "sent")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            feedback._deliver_pending()
        self.connection.assert_called_with("api.telegram.org", timeout=10)
        self.assertEqual(connection.request.call_count, 2)
        method, route, body, _ = connection.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertTrue(route.endswith("/sendMessage"))
        payload = json.loads(body)
        self.assertEqual(payload["chat_id"], self.settings["TITAN_TELEGRAM_CHAT_ID"])
        self.assertIn(self.form["message"], payload["text"])
        self.assertIn(record["id"], payload["text"])
        self.assertNotIn("parse_mode", payload)
        self.assertNotIn("document", payload)

    def test_hermes_env_uses_named_token_only(self):
        env_file = self.home / ".env"
        env_file.write_text('ANOTHER_SECRET=private\nTELEGRAM_BOT_TOKEN="123456:' + "b" * 32 + '"\n')
        reply = self.connection.return_value.getresponse.return_value
        reply.status = 200
        reply.read.return_value = b'{"ok":true}'
        with patch.dict("os.environ", TITAN_TELEGRAM_HERMES_ENV_FILE=str(env_file),
                        TITAN_TELEGRAM_CHAT_ID=self.settings["TITAN_TELEGRAM_CHAT_ID"]):
            self.assertEqual(self.post().json["notification"], "pending")
            feedback._deliver_pending()
        request = self.connection.return_value.request.call_args.args
        self.assertEqual(request[1], "/bot123456:" + "b" * 32 + "/sendMessage")
        self.assertNotIn(b"ANOTHER_SECRET", request[2])

    def test_no_delivery_if_save_failed_or_secret_invalid(self):
        with patch.dict("os.environ", self.settings):
            with patch("feedback._store", side_effect=OSError("private")):
                self.assertEqual(self.post().status_code, 500)
            self.assertEqual(self.post().json["notification"], "pending")
            Path(self.settings["TITAN_TELEGRAM_BOT_TOKEN_FILE"]).write_text("invalid")
            feedback._deliver_pending()
            self.connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
