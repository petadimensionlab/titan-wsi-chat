import tempfile
import unittest
from pathlib import Path

import h5py
import numpy as np
from scipy import sparse

from rna_input import load_profile


class RNAInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "matrix.csv"
        self.path.write_text("gene,A,B\nx,3,0\ny,1,2\n")

    def test_profiles(self):
        result = load_profile(self.path, "")
        self.assertAlmostEqual(result["expression"]["x"], np.log1p(7500))
        self.assertEqual(load_profile(self.path, "B")["expression"]["x"], 0)
        with self.assertRaises(ValueError):
            load_profile(self.path, "missing")
        for table in ("gene,A\nx,-1\n", "gene,A\nx,nan\n", "gene,A\nx,1\nx,1\n"):
            self.path.write_text(table)
            with self.assertRaises(ValueError):
                load_profile(self.path, "")

    def test_bulk(self):
        ref = self.path.with_name("ref.csv")
        ref.write_text("gene,one,two\ny,0,10\nx,1,0\n")
        result = load_profile(self.path, "A", ref)
        self.assertEqual(result["expression"], {})
        self.assertAlmostEqual(result["fractions"]["one"], .75)
        ref.write_text("gene,one,two\nx,1,2\ny,1,2\n")
        with self.assertRaises(ValueError):
            load_profile(self.path, "A", ref)

    def test_h5ad(self):
        path = self.path.with_suffix(".h5ad")
        counts = np.array([[1, 2], [0, 0], [2, 7], [1, 0]])
        for kind in ("dense", "csr", "csc"):
            with h5py.File(path, "w") as f:
                f["obs/cell_type/categories"] = [b"A", b"B"]
                f["obs/cell_type/codes"] = [0, 1, 0, 1]
                f["var/name"] = [b"x", b"y"]
                f["var"].attrs["_index"] = "name"
                if kind == "dense":
                    f["X"] = counts
                else:
                    x = sparse.csr_matrix(counts).asformat(kind)
                    for attr in ("data", "indptr", "indices"):
                        f["X/" + attr] = getattr(x, attr)
                    f["X"].attrs.update({"encoding-type": kind + "_matrix", "shape": x.shape})
            result = load_profile(path, "")
            self.assertEqual(result["n"], 2)
            self.assertAlmostEqual(result["expression"]["x"], np.log1p(2500))
            self.assertEqual(load_profile(path, "B")["expression"]["y"], 0)
