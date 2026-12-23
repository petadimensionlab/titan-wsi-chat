import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from knowledge import search


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, TITAN_KG_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(tmp.name) / "NK_relationships_pmid_gene_normalized.csv"
        with self.path.open("w", encoding="utf-8-sig", newline="") as stream:
            out = csv.writer(stream)
            out.writerow([":START_ID", ":END_ID", "relationship", "weight:int", "sources"])
            out.writerow(["Node", "Alpha", "links", 1, "['123.txt', '456.txt', '123.txt']"])
            for i in range(2, 42):
                out.writerow(["Alpha-" + str(i), "Node", "links", i, "[]"])

    def test_matches(self):
        result = search("nk", " aLpHa ")
        self.assertEqual(result["total"], 41)
        self.assertEqual(len(result["items"]), 30)
        self.assertEqual(result["items"][0], dict(source="Node", target="Alpha", relation="links",
                                                   weight=1, pmids=["123", "456"]))
        self.assertEqual(result["items"][1]["weight"], 41)
        self.assertEqual(search("NK", "")["items"][0]["weight"], 41)
        self.assertEqual(search("NK", "other"), dict(items=[], total=0))

    def test_errors(self):
        for cell, query in [("T", ""), ("../NK", ""), ("NK", None), ("NK", "x" * 257)]:
            with self.assertRaises(ValueError):
                search(cell, query)
        self.path.write_text("wrong,header\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            search("NK", "")


class MarkerTests(unittest.TestCase):
    def test_roi(self):
        from knowledge import region_markers
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "markers.csv"
            path.write_text("x,y,source,markers\n0,1,GigaTIME,CD3|CD8\n2,1,mIF,CD3\n10,4,IHC,CD20\n")
            rows = region_markers(path, [[0,0,10,10]])
            self.assertEqual([(r["source"],r["marker"]) for r in rows],
                             [("GigaTIME","CD3"), ("GigaTIME","CD8"), ("mIF","CD3")])
