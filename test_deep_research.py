import threading
import unittest
from unittest.mock import patch

from deep_research import investigate


class ResearchTests(unittest.TestCase):
    @patch("deep_research.literature._fetch")
    def test_validate_before_network(self, fetch):
        for args in [("free text", "T"), ("X", "Other"), ("A+B", "NK")]:
            with self.assertRaises(ValueError):
                investigate(*args, {}, None)
        fetch.assert_not_called()

    @patch("deep_research.local_text.complete", return_value="[0,0,0]")
    @patch("deep_research.literature.fulltext")
    @patch("deep_research.literature._fetch")
    def test_parallel_evidence(self, fetch, fulltext, complete):
        barrier = threading.Barrier(3, timeout=3)
        sentence = "TEST1 was measured in a population of T cells."
        body = "TEST1 was measured in T cells before immunotherapy resistance testing."

        def mock_search(endpoint, params):
            barrier.wait()
            self.assertNotIn("local-only", str(params))
            self.assertIn("is_retracted:false", params["filter"])
            return [{"id": "https://openalex.org/W1", "publication_year": 2020,
                     "title": "Synthetic example", "ids": {"pmid": "123"},
                     "abstract_inverted_index": {v: [i] for i, v in enumerate(sentence.split())}}]

        fetch.side_effect = mock_search
        fulltext.return_value = body
        result = investigate("TEST1", "T", {"tag": "local-only"}, "model")
        self.assertEqual(result["synthesis"], "local")
        self.assertEqual(len(result["tracks"]), 3)
        self.assertEqual({c.args[1]["search"] for c in fetch.call_args_list}, {
            "TEST1 T cell tumor immunity", "TEST1 T cell expression cancer",
            "TEST1 T cell immunotherapy resistance"})
        self.assertIn("local-only", complete.call_args.args[1])
        self.assertEqual(complete.call_args.kwargs["model"], "model")
        self.assertIn(body, result["report"])
        self.assertIn(sentence, str(result["tracks"]))
        self.assertIn("## Unresolved", result["report"])
        self.assertNotIn("local-only", str(result))
        self.assertEqual(fulltext.call_count, 3)

    @patch("deep_research.local_text.complete", return_value="Fabricated result")
    @patch("deep_research.literature._results")
    def test_partial(self, results, complete):
        def respond(provider, query, **kwargs):
            if query.endswith("resistance"):
                raise ValueError("Private error")
            return dict(items=[dict(title="Synthetic", url="https://openalex.org/W2",
                                    abstract="TEST1 appeared in our synthetic dataset.",
                                    year=2025, pmid="")])
        results.side_effect = respond
        response = investigate("TEST1", "NK", {})
        self.assertEqual(response["synthesis"], "extractive")
        self.assertNotIn("Fabricated", str(response))
        self.assertNotIn("Private", str(response))
        self.assertIn("OpenAlex request failed", response["report"])
        results.side_effect = ValueError
        with self.assertRaises(ValueError):
            investigate("TEST1", "NK", {})

    @patch("deep_research.local_text.complete")
    @patch("deep_research.literature._results")
    def test_interpretation_uses_known_sources(self, results, complete):
        results.return_value = dict(items=[dict(title="Study", url="https://openalex.org/W1",
            year=2025, pmid="", abstract="TEST1 was measured in T cells under these conditions.")])
        complete.side_effect = ["[0,0,0]",'{"1":"This comparison is limited by sampling.","99":"Unknown source."}']
        report = investigate("TEST1","T",{"source":"synthetic"})["report"]
        self.assertIn("This comparison is limited by sampling. [1](https://openalex.org/W1)",report)
        self.assertNotIn("Unknown source",report)

    @patch.dict("os.environ", TITAN_LLM_URL="http://127.0.0.1:11434/v1")
    @patch("local_text._post")
    def test_local_structured_response(self, post):
        from local_text import complete
        post.return_value = {"done":True, "done_reason":"stop", "message":{"content":"[0,0,0]"}}
        self.assertEqual(complete("Return JSON", "paper", "qwen3:4b"), "[0,0,0]")
        self.assertFalse(post.call_args.args[2]["think"])
        post.return_value["done_reason"] = "length"
        with self.assertRaises(ValueError):
            complete("Return JSON", "paper", "qwen3:4b")

    @patch("deep_research.local_text.complete")
    @patch("deep_research.literature._results")
    def test_bad_rank_does_not_suppress_valid_interpretation(self, results, complete):
        results.return_value = dict(items=[dict(title="Study", url="https://openalex.org/W1",
            year=2025, pmid="", abstract="TEST1 was measured in T cells under these conditions.")])
        complete.side_effect = ["[2,1,0]",'{"1":"Cell assignment remains uncertain."}']
        result = investigate("TEST1", "T", {})
        self.assertEqual(result["synthesis"], "mixed")
        self.assertIn("Cell assignment remains uncertain.", result["report"])
