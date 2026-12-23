"""Synthetic inputs only. No running model required."""
import json
import unittest
from unittest.mock import patch

from chat_local import respond


SLIDE = {"n_patches": "80", "pred": "LUAD", "pred_scores": "LUAD:0.7|LUSC:0.3",
         "conch": {"frac_tumor": "0.4", "frac_LYMPH": "0.15", "tumor_adj_lymph": "0",
                   "lymph_to_tumor_med_um": "nan"}}
NUCLEI = {"count": 3, "density": 6, "area_mm2": 0.5, "mode": "tumor", "sampled": True,
          "regions": [[0, 0, 128, 128]], "total_patches": 4}


class ChatTests(unittest.TestCase):
    @patch("chat_local.http.client.HTTPConnection")
    def test_offline(self, conn):
        def ask(q, slide=SLIDE, analysis=None):
            return respond(slide, {"engine": "offline", "message": q}, analysis)["answer"]

        self.assertIn("LUAD 0.7", ask("解析結果を要約して"))
        self.assertIn("腫瘍 40.0%", ask("腫瘍の割合は？"))
        answer = ask("immune cells?", analysis=NUCLEI)
        self.assertIn("sample only", answer)
        self.assertIn("6/mm²", answer)
        self.assertIn("0.0%", answer)
        self.assertNotIn("nan", answer)
        self.assertIn("未取得", ask("免疫細胞候補は？", {}))
        self.assertNotIn("LUAD", ask("summary", {}))
        conn.assert_not_called()

    @patch("chat_local.http.client.HTTPConnection")
    def test_invalid_url(self, conn):
        for host in ("example.org", "localhost@example.org", "127.0.0.1.example.org"):
            with patch.dict("os.environ", TITAN_LLM_URL=f"http://{host}:80/v1"):
                result = respond({}, {"message": "summary", "model": "unit"})
                self.assertEqual(result["engine"], "offline")
                self.assertIn("warning", result)
        conn.assert_not_called()

    @patch.dict("os.environ", TITAN_LLM_URL="http://localhost:8080", TITAN_LLM_MODEL="unit")
    @patch("chat_local.http.client.HTTPConnection")
    def test_local(self, conn):
        http = conn.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":"test"}}]}'
        rec = dict(SLIDE, name="private", path="private", pred="private",
                   pred_scores="private:1", tissue={"case_id": "private", "frac_tumor": "private"})
        payload = {"message": "summary", "history": [{"role": "user", "content": "hi", "other": "private"}]}
        result = respond(rec, payload, dict(NUCLEI, summary="private", points=["private"]))
        self.assertEqual(result, {"engine": "local", "answer": "test"})
        conn.assert_called_once_with("127.0.0.1", 8080, timeout=60)
        method, route, body, _ = http.request.call_args.args
        self.assertEqual((method, route), ("POST", "/v1/chat/completions"))
        self.assertNotIn("private", body)
        self.assertIn("0.15", body)
        self.assertEqual(json.loads(body)["model"], "unit")
        response.status = 302
        self.assertIn("warning", respond(rec, payload))
        self.assertEqual(http.request.call_count, 2)

    @patch.dict("os.environ", TITAN_LLM_URL="http://localhost:11434/v1", TITAN_LLM_MODEL="text")
    @patch("chat_local.http.client.HTTPConnection")
    def test_vision(self, conn):
        http = conn.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"message":{"content":"view"},"done":true,"done_reason":"stop"}'
        image = "data:image/jpeg;base64,/9j/2Q=="
        payload = {"message": "describe"}
        for model in ("gemma4:e4b", "qwen3-vl:8b"):
            if model.startswith("qwen"):
                payload["model"] = model
            result = respond(SLIDE, payload, image_url=image)
            self.assertEqual(result, {"engine": "local", "answer": "view"})
            body = json.loads(http.request.call_args.args[2])
            self.assertEqual(body["model"], model)
            content = body["messages"][-1]["content"]
            self.assertIn("describe", content)
            self.assertEqual(body["messages"][-1]["images"], ["/9j/2Q=="])
            self.assertEqual(body["think"], model.startswith("qwen3-vl:"))
            self.assertEqual(http.request.call_args.args[1], "/api/chat")
            self.assertIn("H&E", body["messages"][0]["content"])
        response.status = 400
        failed = respond(SLIDE, payload, image_url=image)
        self.assertIn("warning", failed)
        self.assertNotIn("LUAD", failed["answer"])
        with self.assertRaises(ValueError):
            respond(SLIDE, payload, image_url="https://example.org/slide")
        with self.assertRaises(ValueError):
            respond(SLIDE, dict(payload, engine="offline"), image_url=image)
        self.assertEqual(http.request.call_count, 3)

    @patch("chat_local.http.client.HTTPConnection")
    def test_container_allows_only_ollama_service(self, conn):
        with patch.dict("os.environ", TITAN_LLM_URL="http://ollama:11434/v1", TITAN_CONTAINER="0"):
            self.assertEqual(respond({}, {"message": "summary"})["engine"], "offline")
        with patch.dict("os.environ", TITAN_LLM_URL="http://other:11434/v1", TITAN_CONTAINER="1"):
            self.assertEqual(respond({}, {"message": "summary"})["engine"], "offline")
        conn.assert_not_called()
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"message":{"content":"test"},"done":true,"done_reason":"stop"}'
        with patch.dict("os.environ", TITAN_LLM_URL="http://ollama:11434/v1", TITAN_CONTAINER="1"):
            self.assertEqual(respond({}, {"message": "summary"})["engine"], "local")
        conn.assert_called_once_with("ollama", 11434, timeout=60)

    def test_mac_docker_endpoint(self):
        from local_text import llm_endpoint
        endpoint = "http://host.docker.internal:11434/v1"
        with patch.dict("os.environ", TITAN_LLM_URL=endpoint, TITAN_CONTAINER="1"):
            self.assertEqual(llm_endpoint(), ("host.docker.internal", 11434))
        with patch.dict("os.environ", TITAN_LLM_URL=endpoint, TITAN_CONTAINER="0"):
            with self.assertRaises(ValueError):
                llm_endpoint()

    def test_validation(self):
        for payload in (None, {}, {"message": " "}, {"message": "a" * 2001},
                        {"message": "hi", "history": [{"role": "system", "content": "test"}]},
                        {"message": "hi", "model": "hosted:cloud"}):
            with self.assertRaises(ValueError):
                respond({}, payload)


if __name__ == "__main__":
    unittest.main()
