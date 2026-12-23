import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from literature import search, fulltext


class LiteratureTests(unittest.TestCase):
    @patch("literature._fetch")
    def test_validation(self, fetch):
        for gene in ("", "free text", "A&B", "X" * 33, None, "A\n", "免疫"):
            with self.assertRaises(ValueError):
                search("openalex", gene)
        with self.assertRaises(ValueError):
            search("unknown", "GENE")
        fetch.assert_not_called()

    @patch.dict(os.environ, {"SEARXNG_URL": "http://127.0.0.1:8080"})
    @patch("literature._fetch")
    def test_searxng(self, fetch):
        fetch.return_value = [{"title": "bad", "url": url} for url in
                              ("javascript:x", "//example.org", "https://a@b", "ftp://foo")]
        fetch.return_value += [{"title": "Result", "url": "https://example.org",
                                "publishedDate": "2020-01-01", "content": "summary"}] * 15
        result = search("searxng", "TEST.1")
        fetch.assert_called_once_with("http://127.0.0.1:8080/search",
                                      {"q": "TEST.1 tumor immunity", "format": "json"})
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(result["items"][0]["year"], 2020)
        self.assertEqual(result["items"][0]["snippet"], "summary")

    @patch.dict(os.environ, {"OPENALEX_API_KEY": "test-secret"})
    @patch("literature.http.client.HTTPSConnection")
    def test_openalex(self, client):
        conn = client.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"results":[{"id":"https://example.org","title":"X","abstract_inverted_index":{"a":[0,2],"b":[1]},"ids":{"pmid":"https://pubmed.ncbi.nlm.nih.gov/123/" }}]}'
        result = search("openalex", "TEST-A")
        self.assertEqual(result["items"], [{"url": "https://example.org", "title": "X", "year": None, "abstract": "a b a", "pmid": "123"}])
        params = parse_qs(urlsplit(conn.request.call_args.args[1]).query)
        self.assertEqual(params["api_key"], ["test-secret"])
        self.assertEqual(params["search"], ["TEST-A tumor immunity"])
        response.status = 302
        with self.assertRaises(ValueError) as error:
            search("openalex", "TEST-A")
        self.assertNotIn("test-secret", str(error.exception))
        self.assertEqual(conn.request.call_count, 2)

    @patch("literature._read")
    def test_only_open_access(self, read):
        with self.assertRaises(ValueError):
            fulltext("123/other")
        read.assert_not_called()
        read.return_value = b'{"resultList":{"result":[{"pmid":"123","pmcid":"PMC456","isOpenAccess":"N"}]}}'
        with self.assertRaises(ValueError):
            fulltext("123")
        read.assert_called_once()

    @patch("literature._read")
    def test_body(self, read):
        read.side_effect = [
            b'{"resultList":{"result":[{"pmid":"123","pmcid":"PMC456","isOpenAccess":"Y"}]}}',
            b'<article><front>skip</front><body><sec><title>Title</title><p>Hello <b>world</b>.</p>'
            b'</sec></body><back>skip</back></article>'
        ]
        self.assertEqual(fulltext("123"), "Title\n\nHello world.")
        self.assertEqual(read.call_args.args[0], "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC456/fullTextXML")
