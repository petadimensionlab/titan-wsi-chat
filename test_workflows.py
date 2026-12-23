"""Exercise the RNA and translation routes without network or model execution."""
import base64
import importlib.util
import json
import math
import os
from collections import OrderedDict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class WorkflowTests(unittest.TestCase):
    origin = "http://localhost"

    @classmethod
    def setUpClass(cls):
        root = tempfile.TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.csv = Path(root.name) / "synthetic.csv"
        cls.csv.write_text("gene,other,chosen\n" + "".join(
            f"SYNTH{i},1,{i}\n" for i in range(1, 105)), encoding="utf-8")
        spec = importlib.util.spec_from_file_location(
            "viewer_workflow_test", Path(__file__).with_name("app.py"))
        cls.viewer = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, TITAN_ROOT=root.name, TITAN_PUBLIC_HOST="",
                        TITAN_ACCESS_TEAM="", TITAN_ACCESS_AUD=""):
            spec.loader.exec_module(cls.viewer)

    def setUp(self):
        self.client = self.viewer.app.test_client()
        self.enterContext(patch("rna.prepared", OrderedDict()))
        self.prediction = {"changes": [{"gene": "SYNTH2", "lfc": 0.1}]}
        self.run_notebook = self.enterContext(patch(
            "colab_job.run_notebook", return_value=self.prediction))
        self.post_text = self.enterContext(patch("local_text._post"))

    def prepare(self, headers=None):
        with self.csv.open("rb") as csv:
            return self.client.post("/api/rna", headers=headers, data={
                "file": (csv, self.csv.name), "source": "deconvolved", "group": "chosen",
                "gene": "synth1", "mode": "activation", "dataset": "norman",
                "panel": "synth2, synth3", "prepare": "colab",
            })

    def prepared_urls(self):
        response = self.prepare()
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        options = response.json
        token = options.pop("token")
        self.assertEqual(options, {
            "genes": 104, "gene": "SYNTH1", "dataset": "norman", "mode": "activation",
        })
        return f"/api/colab/{token}/notebook", f"/api/colab/{token}/run"

    def test_video_colab_needs_local_origin_and_confirmation(self):
        endpoint = "/api/slide/12345/export/mp4"
        with patch.dict(self.viewer.BY_ID, {12345: {"key": "synthetic"}}):
            payload = {"video_backend": "colab"}
            self.assertEqual(self.client.post(endpoint, json=payload).status_code, 403)
            self.assertEqual(self.client.post(endpoint, json=payload,
                                              headers={"Origin": self.origin}).status_code, 400)
            with patch.object(self.viewer, "metrics", return_value={}), patch(
                "exports.render", return_value=b"mp4"
            ) as render:
                response = self.client.post(endpoint, json={**payload, "confirm_colab": True},
                                            headers={"Origin": self.origin})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "video/mp4")
            self.assertEqual(render.call_args.kwargs, {"colab": True})

    def test_colab_prepare_and_download(self):
        download_url, _ = self.prepared_urls()
        response = self.client.get(download_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/x-ipynb+json")
        self.assertEqual(response.headers["Content-Disposition"],
                         'attachment; filename="cellgemma.ipynb"')
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        notebook = json.loads(response.data)
        self.assertEqual(notebook["nbformat"], 4)
        self.assertEqual(notebook["metadata"]["accelerator"], "GPU")
        encoded = next(cell["source"].split('"')[1] for cell in notebook["cells"]
                       if cell["source"].startswith("job_data = "))
        payload = json.loads(base64.b64decode(encoded, validate=True))
        self.assertEqual(payload["gene"], "SYNTH1")
        self.assertEqual(payload["dataset"], "norman")
        self.assertEqual(payload["mode"], "activation")
        self.assertEqual(payload["panel"], ["SYNTH2", "SYNTH3"])
        self.assertEqual(len(payload["expression"]), 104)
        self.assertAlmostEqual(payload["expression"]["SYNTH104"],
                               math.log1p(10_000 * 104 / sum(range(1, 105))))
        self.run_notebook.assert_not_called()

    def test_colab_requires_same_origin_and_explicit_confirmation(self):
        download_url, run_url = self.prepared_urls()
        approved = {"confirm": True, "gpu": "L4"}
        cases = [
            ({}, approved),
            ({"Origin": "https://other.example"}, approved),
            ({"Origin": self.origin}, {"gpu": "L4"}),
            ({"Origin": self.origin}, {"confirm": False, "gpu": "L4"}),
            ({"Origin": self.origin}, {"confirm": 1, "gpu": "L4"}),
            ({"Origin": self.origin}, {"confirm": True, "gpu": "unsupported"}),
        ]
        for headers, payload in cases:
            with self.subTest(headers=headers, payload=payload):
                self.assertEqual(self.client.post(run_url, headers=headers, json=payload).status_code,
                                 403)
        self.assertEqual(self.client.get(download_url).status_code, 200)
        self.run_notebook.assert_not_called()

    def test_t4_needs_its_own_confirmation(self):
        _, url = self.prepared_urls()
        headers = {"Origin": self.origin}
        body = {"gpu": "T4", "confirm": False}
        self.assertEqual(self.client.post(url, headers=headers, json=body).status_code, 403)
        self.run_notebook.assert_not_called()
        body["confirm"] = True
        self.assertEqual(self.client.post(url, headers=headers, json=body).status_code, 200)
        self.assertEqual(self.run_notebook.call_args.args[1], "T4")
        self.assertEqual(self.client.post(url, headers=headers, json=body).status_code, 410)

    def test_colab_run_returns_result_and_consumes_token(self):
        download_url, run_url = self.prepared_urls()
        notebook = json.loads(self.client.get(download_url).data)
        request = {"json": {"confirm": True, "gpu": "A100"},
                   "headers": {"Origin": self.origin}}
        response = self.client.post(run_url, **request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {
            "source": "deconvolved", "group": "chosen", "groups": ["other", "chosen"],
            "n": 1, "genes": 104, "prediction": self.prediction,
        })
        self.assertEqual(self.client.post(run_url, **request).status_code, 410)
        self.assertEqual(self.client.get(download_url).status_code, 410)
        self.run_notebook.assert_called_once_with(notebook, "A100")

    def test_authenticated_cloud_requests_cannot_use_local_workflows(self):
        download_url, run_url = self.prepared_urls()
        public = "viewer.example.org"
        headers = {"Origin": f"https://{public}", "Cf-Access-Jwt-Assertion": "mock-token"}
        # cloudflared rewrites Host to localhost and preserves the browser Origin.
        with (patch.object(self.viewer.access, "host", public),
              patch.object(self.viewer.access, "accepts", return_value=True) as accepts):
            self.assertEqual(self.prepare(headers).status_code, 403)
            self.assertEqual(self.client.get(download_url, headers=headers).status_code, 403)
            self.assertEqual(self.client.post(run_url, headers=headers,
                                              json={"confirm": True, "gpu": "A100"}).status_code, 403)
            self.assertEqual(self.client.post("/api/translate", headers=headers, json={
                "text": "Synthetic sample.", "engine": "plamo", "form": "plain",
            }).status_code, 403)
            accepts.assert_called_with("mock-token")
        self.run_notebook.assert_not_called()
        self.post_text.assert_not_called()

    def test_translate_routes_to_local_plamo_and_ollama(self):
        english = "Synthetic sample expressed SYNTH1 at 2 ng."
        japanese = "合成試料では SYNTH1 が 2 ng 発現した。"
        headers = {"Origin": self.origin}
        self.post_text.return_value = {"translation": japanese}
        with patch.dict(os.environ, TITAN_PLAMO_PORT="8082", TITAN_PLAMO_TOKEN="mock-token"):
            response = self.client.post("/api/translate", headers=headers, json={
                "text": english, "engine": "plamo", "form": "plain",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"translation": japanese})
        port, path, payload, token = self.post_text.call_args.args
        self.assertEqual((port, path, token), (8082, "/api/translate", "mock-token"))
        self.assertEqual({key: payload[key] for key in ("text", "source_lang", "target_lang", "form")},
                         {"text": english, "source_lang": "en", "target_lang": "ja", "form": "plain"})

        self.post_text.return_value = {"choices": [
            {"message": {"content": japanese}, "finish_reason": "stop"},
        ]}
        with patch.dict(os.environ, TITAN_LLM_URL="http://127.0.0.1:11434/v1",
                        TITAN_LLM_MODEL="qwen3:4b"):
            response = self.client.post("/api/translate", headers=headers, json={
                "text": english, "engine": "ollama", "form": "polite",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"translation": japanese})
        port, path, payload = self.post_text.call_args.args
        self.assertEqual((port, path), (11434, "/v1/chat/completions"))
        self.assertIn("敬体", payload["messages"][0]["content"])
        self.assertEqual(payload["messages"][1], {"role": "user", "content": english})
