"""Exercise the real slide reader and API with an isolated synthetic root."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo import generate


class ViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        generate(Path(tmp.name))
        spec = importlib.util.spec_from_file_location("viewer_test", Path(__file__).with_name("app.py"))
        cls.viewer = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, TITAN_ROOT=tmp.name, TITAN_PUBLIC_HOST="",
                        TITAN_ACCESS_TEAM="", TITAN_ACCESS_AUD=""):
            spec.loader.exec_module(cls.viewer)
        cls.client = cls.viewer.app.test_client()

    def test_craft_handoff(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
                patch("sys.platform", "darwin"), patch("subprocess.run") as launch:
            launch.return_value.returncode = 0
            for target, kind in [("GridCraft","xlsx"), ("GridCraft","csv"), ("WordCraft","docx")]:
                url = "/api/slide/0/export/" + kind
                body = {"open_in": target}
                self.assertEqual(self.client.post(url, json=body).status_code, 403)
                response = self.client.post(url, json=body, headers={"Origin": "http://localhost"})
                self.assertEqual(response.status_code, 200)
                path = Path(tmp) / "Downloads" / "TITAN" / response.json["saved"]
                self.assertEqual(path.suffix, "." + kind)
                self.assertGreater(path.stat().st_size, 0)
                self.assertEqual(launch.call_args.args[0], ["/usr/bin/open", "-a", target, str(path)])
            self.assertEqual(launch.call_count, 3)

    def test_slide(self):
        self.assertEqual(self.client.get("/api/slide/0").json["mpp"], 0.5)
        self.assertEqual(self.client.get("/slide/0/tiles/0/0_0.png").mimetype, "image/jpeg")
        data = self.client.get("/api/slide/0/patches?mode=conch").json
        self.assertEqual(data["counts"], [8, 16])

    def test_research(self):
        post = self.client.post
        for request in ({"mode":"tumor"}, {"roi":[400,300,420,420]}):
            result = post("/api/slide/0/analyze", json=request).json
            self.assertGreater(result["count"], 0)
            payload = dict(engine="offline", message="免疫細胞候補", analysis_id=result["analysis_id"])
            self.assertIn(str(result["count"]), post("/api/slide/0/chat", json=payload).json["answer"])
            payload["analysis_id"] = "expired"
            self.assertEqual(post("/api/slide/0/chat", json=payload).status_code, 409)

    def test_access(self):
        self.assertEqual(self.client.get("/api/slides", headers={"Cf-Ray":"test"}).status_code, 403)
        self.assertEqual(self.client.post("/api/slide/0/chat", headers={"Origin":"https://example.org"}).status_code, 403)
        with patch.object(self.viewer.access, "host", "viewer.example.org"):
            self.assertEqual(self.client.get("/api/slides").status_code, 403)

    def test_office_exports_include_current_roi_and_tab_history(self):
        from io import BytesIO
        from docx import Document
        from openpyxl import load_workbook
        from pptx import Presentation

        path = "/api/slide/0"
        roi = [400, 300, 420, 420]
        result = self.client.post(path + "/analyze", json={"roi": roi}).json
        event = dict(time="2026-01-02T03:04:05.123Z", event="analyze", slide=0, mode="roi",
                     roi=roi, candidates=result["count"], area_mm2=result["area_mm2"],
                     density=result["density"], regions=1, sampled=False, filename="PRIVATE-NAME")
        body = dict(analysis_id=result["analysis_id"], session={"events": [event]})

        def download(kind):
            with self.client.post(f"{path}/export/{kind}", json=body) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                return BytesIO(response.data)

        doc = Document(download("docx"))
        self.assertIn("選択範囲と解析条件", [p.text for p in doc.paragraphs])
        self.assertEqual(doc.tables[0].cell(1, 1).text, "核候補の解析")
        self.assertIn("ROI 400, 300, 420, 420 px", doc.tables[0].cell(1, 3).text)
        self.assertNotIn("PRIVATE-NAME", doc.tables[0].cell(1, 3).text)

        workbook = load_workbook(download("xlsx"))
        history = list(workbook["セッション履歴"].values)[1]
        self.assertEqual(history[6:11], (*roi, result["count"]))
        self.assertAlmostEqual(history[11], result["area_mm2"])
        self.assertAlmostEqual(history[12], result["density"])
        self.assertEqual(history[13], 1)
        self.assertIs(history[14], False)
        self.assertNotIn("PRIVATE-NAME", str(history))

        deck = Presentation(download("pptx"))
        text = "\n".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        self.assertIn("核候補の解析履歴", text)
        self.assertIn(f"候補 {result['count']:,} 個", text)
        self.assertNotIn("PRIVATE-NAME", text)

    def test_logout_is_rendered_only_for_authenticated_access_page(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(self.viewer, "STATIC", Path(folder)):
            (Path(folder) / "index.html").write_text(
                '<a href="/cdn-cgi/access/logout" data-access-logout hidden>ログアウト</a>', encoding="utf-8")
            with self.client.get("/") as local:
                self.assertIn("data-access-logout hidden", local.get_data(as_text=True))
            with patch.object(self.viewer.access, "host", "viewer.example.org"), \
                    patch.object(self.viewer.access, "accepts", side_effect=lambda token: token == "test"):
                self.assertEqual(self.client.get("/").status_code, 403)
                response = self.client.get("/", headers={"Cf-Access-Jwt-Assertion": "test"})
                self.assertEqual(response.status_code, 200)
                self.assertIn("data-access-logout>ログアウト", response.get_data(as_text=True))
                self.assertNotIn("data-access-logout hidden", response.get_data(as_text=True))

    def test_locked_origin(self):
        from access import Access
        with patch.dict(os.environ, TITAN_PUBLIC_HOST="viewer.example.org", TITAN_ACCESS_LOCKED="1"):
            locked = Access()
            self.assertFalse(locked.accepts("invalid"))
            with patch.object(self.viewer, "access", locked):
                for path in ["/", "/static/guide.html", "/api/slides", "/slide/0/tiles/0/0_0.png"]:
                    r = self.client.get(path)
                    self.assertEqual(r.status_code, 403)
                    self.assertEqual(r.headers["Cloudflare-CDN-Cache-Control"], "no-store")

    def test_public_demo(self):
        public = "viewer.example.org"
        headers = {"Origin": "https://" + public, "Cf-Access-Jwt-Assertion": "mock-token"}
        with patch.dict(os.environ, TITAN_PUBLIC_CHAT=""), \
                patch.object(self.viewer.access, "host", public), \
                patch.object(self.viewer.access, "accepts", return_value=True):
            self.assertTrue(self.client.get("/api/slides", headers=headers).json["public_demo"])
            for route, data in [("knowledge", {}), ("slide/0/chat", {"image_roi": [0, 0, 80, 80]}),
                                ("slide/0/export/zip", {}), ("slide/0/export/svg", {"caption": True}),
                                ("slide/0/export/xlsx", {"open_in": "GridCraft"})]:
                r = self.client.post("/api/" + route, json=data, headers=headers)
                self.assertEqual(r.status_code, 403)
            url = "/api/slide/0/chat"
            self.assertEqual(self.client.post(url, json={"message": "summary"}).status_code, 403)
            r = self.client.post(url, json={"message": "summary"}, headers=headers)
            self.assertEqual(r.json["engine"], "offline")
            r = self.client.post(url, json={"message": "summary", "engine": "local"}, headers=headers)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json["engine"], "offline")

    def test_conch_from_read_only_research_cache(self):
        original = self.viewer.ROOT / ".viewer_cache" / "conch_results.npz"
        self.assertTrue(original.is_file())
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.viewer, "CACHE", Path(tmp)), \
                patch.object(self.viewer, "_conch_npz", {}):
            self.viewer.load_conch()
            api = "/api/slide/0"
            self.assertTrue(self.client.get(api).json["has_conch_cache"])
            self.assertEqual(self.client.get(api + "/patches?mode=conch").json["counts"], [8, 16])
            result = self.client.post(api + "/analyze", json={"mode":"tumor"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["mode"], "tumor")

    def test_conch_status_distinguishes_missing_and_mismatched_patch_data(self):
        import numpy as np

        api = "/api/slide/0"
        with patch.object(self.viewer, "_conch_npz", {}):
            info = self.client.get(api).json
            self.assertFalse(info["conch_analysis"])
            self.assertIn("NPZ", info["conch_note"])
            self.assertEqual(self.client.get(api + "/patches?mode=conch").json["note"], info["conch_note"])
            self.assertEqual(self.client.post(api + "/analyze", json={"mode": "tumor"}).json["error"], info["conch_note"])
            self.assertEqual(self.client.post(api + "/analyze", json={"roi": [400,300,420,420]}).status_code, 200)

        bad = {"results": dict(stems=["synthetic"], labels=np.array([0]), counts=np.array([1]))}
        with patch.object(self.viewer, "_conch_npz", bad):
            info = self.client.get(api).json
            self.assertFalse(info["conch_analysis"])
            self.assertIn("座標数が一致しません", info["conch_note"])

    def test_conch_falls_back_from_invalid_cache_to_valid_research_cache(self):
        import numpy as np

        invalid = self.viewer.ROOT / "results/conch_zeroshot/conch_results.npz"
        np.savez_compressed(invalid, stems=["synthetic"], counts=[24], labels=[0])
        try:
            with patch.object(self.viewer, "_conch_npz", {}), patch.object(self.viewer, "_conch_errors", {}):
                self.viewer.load_conch()
                self.assertTrue(self.client.get("/api/slide/0").json["conch_analysis"])
        finally:
            invalid.unlink()

    def test_conch_cache_added_after_start_is_available_on_slide_reopen(self):
        import shutil
        from collections import OrderedDict

        filename = "conch_results.npz"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate(root)
            cache = root / ".viewer_cache" / filename
            saved = root / filename
            cache.rename(saved)
            with patch.object(self.viewer, "ROOT", root), patch.object(self.viewer, "CACHE", root / "runtime"), \
                    patch.object(self.viewer, "_slide_cache", OrderedDict()), \
                    patch.object(self.viewer, "_conch_npz", {}), patch.object(self.viewer, "_conch_signatures", {}), \
                    patch.object(self.viewer, "_conch_errors", {}):
                url = "/api/slide/0/patches?mode=conch"
                self.assertIn("見つかりません", self.client.get(url).json["note"])
                shutil.copyfile(saved, cache)
                self.assertTrue(self.client.get("/api/slide/0").json["conch_analysis"])
                self.assertEqual(self.client.get(url).json["counts"], [8, 16])

    def test_temporary_upload_is_private_and_can_be_removed(self):
        from PIL import Image
        import io
        image = io.BytesIO()
        Image.new("RGB", (128, 128), "pink").save(image, "PNG")
        owner = self.viewer.app.test_client()
        visitor = self.viewer.app.test_client()
        headers = {"Origin": "http://localhost", "X-Titan-MPP": "0.25"}
        with tempfile.TemporaryDirectory() as folder, patch.object(
            self.viewer.temporary_images, "enabled", True
        ), patch.object(self.viewer.temporary_images, "dir", Path(folder)), patch.dict(
            self.viewer.app.config, SECRET_KEY="temporary-test-only"
        ):
            uri = "/api/uploads"
            args = dict(data=image.getvalue(), content_type="application/octet-stream")
            self.assertEqual(owner.post(uri, **args).status_code, 403)
            response = owner.post(uri, headers=headers, **args)
            self.assertEqual(response.status_code, 201, response.json)
            sid = response.json["id"]
            try:
                self.assertFalse(list(Path(folder).iterdir()))
                self.assertIn(sid, [s["id"] for s in owner.get("/api/slides").json["slides"]])
                self.assertNotIn(sid, [s["id"] for s in visitor.get("/api/slides").json["slides"]])
                api = f"/api/slide/{sid}"
                tile = f"/slide/{sid}/tiles/0/0_0.png"
                self.assertEqual(visitor.get(api).status_code, 404)
                self.assertEqual(visitor.get(tile).status_code, 404)
                self.assertEqual(owner.get(tile).status_code, 200)
                self.assertEqual(owner.get(api).json["mpp"], 0.25)
                analysis = owner.post(api + "/analyze", json={"roi": [0,0,128,128]}, headers=headers)
                self.assertEqual(analysis.status_code, 200, analysis.json)
                self.assertEqual(visitor.post(f"{uri}/{sid}/remove", headers=headers).status_code, 404)
                self.assertEqual(owner.post(f"{uri}/{sid}/remove", headers=headers).status_code, 200)
                self.assertEqual(owner.get(tile).status_code, 404)
            finally:
                with owner:
                    owner.get("/api/slides")
                    self.viewer.temporary_images.remove(sid)

    def test_access_email_allowlist(self):
        from access import Access
        with tempfile.TemporaryDirectory() as folder:
            allowlist = Path(folder) / "allowed.txt"
            allowlist.write_text("# accounts\nAdmin@example.org\nreader@example.net\n")
            with patch.dict(os.environ, TITAN_PUBLIC_HOST="viewer.example.org",
                            TITAN_ACCESS_TEAM="example", TITAN_ACCESS_AUD="aud",
                            TITAN_ACCESS_EMAILS_FILE=str(allowlist)), patch("access.jwt.PyJWKClient"):
                access = Access()
            with patch("access.jwt.decode", return_value={"email": "READER@example.net"}):
                self.assertTrue(access.accepts("signed-token"))
                allowlist.write_text("Admin@example.org\n")
                self.assertFalse(access.accepts("signed-token"))
                allowlist.unlink()
                self.assertFalse(access.accepts("signed-token"))
            with patch("access.jwt.decode", return_value={}):
                self.assertFalse(access.accepts("signed-token"))

    def test_public_ollama_text_only(self):
        public = "viewer.example.org"
        headers = {"Origin": "https://" + public, "Cf-Access-Jwt-Assertion": "mock-token"}
        url = "/api/slide/0/chat"
        with patch.dict(os.environ, TITAN_PUBLIC_CHAT="ollama",
                        TITAN_LLM_URL="http://127.0.0.1:11434/v1", TITAN_LLM_MODEL="demo-model"), \
                patch.object(self.viewer, "PUBLIC_ENGINE", "ollama"), \
                patch.object(self.viewer.access, "host", public), \
                patch.object(self.viewer.access, "accepts", return_value=True), \
                patch("chat_local._local", return_value="text response") as local:
            slides = self.client.get("/api/slides", headers=headers)
            self.assertEqual(slides.json["public_model"], "demo-model")
            self.assertEqual(slides.json["public_engine"], "ollama")
            with self.viewer._public_generation:
                busy = self.client.post(url, json={"message":"summary"}, headers=headers)
                self.assertEqual(busy.status_code, 429)
                local.assert_not_called()
            for engine in ("local", "auto"):
                with self.subTest(engine=engine):
                    local.reset_mock()
                    body = {"message": "summary", "engine": engine, "model": "client-override"}
                    response = self.client.post(url, json=body, headers=headers)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json["engine"], "local")
                    self.assertEqual(response.json["answer"], "text response")
                    local.assert_called_once()
                    self.assertEqual(local.call_args.args[3:], ("demo-model", None))
            local.reset_mock()
            body = {"message": "summary", "engine": "offline"}
            response = self.client.post(url, json=body, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["engine"], "offline")
            local.assert_not_called()
            for engine in ("local", "auto", "offline"):
                with self.subTest(image_engine=engine):
                    body = {"message": "describe", "engine": engine, "image_roi": [0, 0, 256, 256]}
                    response = self.client.post(url, json=body, headers=headers)
                    self.assertEqual(response.status_code, 403)
                    local.assert_not_called()

    def test_image_opt_in(self):
        with patch.object(self.viewer, "respond", return_value={}) as mock:
            for roi in (None, [0,0,256,256]):
                payload = {"message":"Describe"}
                if roi:
                    payload["image_roi"] = roi
                self.client.post("/api/slide/0/chat", json=payload)
                image = mock.call_args.args[-1]
                if roi:
                    self.assertTrue(image.startswith("data:image/jpeg;base64,"))
                else:
                    self.assertIsNone(image)


class OpenWebUITests(unittest.TestCase):
    def test_adapter(self):
        from flask import Flask
        import webui
        app = Flask(__name__)
        client = app.test_client()
        with patch.dict(os.environ, TITAN_WEBUI_KEY="x"*40):
            webui.install(app, [{"id":0,"name":"private"}], lambda _: {}, None)
        self.assertEqual(client.get("/v1/models").status_code, 401)
        headers = {"Authorization":"Bearer " + "x"*40}
        model = client.get("/v1/models", headers=headers).json["data"][0]["id"]
        self.assertNotIn("private", model)
        data = dict(model=model, messages=[dict(role="user", content="summary")])
        with patch("webui.respond", return_value=dict(answer="answer")):
            def post():
                return client.post("/v1/chat/completions", headers=headers, json=data)
            self.assertEqual(post().json["choices"][0]["message"]["content"], "answer")
            data["stream"] = True
            self.assertIn(b"data: [DONE]", post().data)
            data["model"] = "stale"
            self.assertEqual(post().status_code, 404)
