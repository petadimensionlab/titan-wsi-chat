"""Synthetic unit tests, with no model, network or patient data."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import cell_model as cell


class CellModelTests(unittest.TestCase):
    def test_validation(self):
        with patch.dict("os.environ", TITAN_CELLGEMMA_DIR=""):
            self.assertFalse(cell.available())
            with self.assertRaisesRegex(RuntimeError, "TITAN_CELLGEMMA_DIR"):
                cell.predict({"G": 1}, "G", "knockdown", "jurkat")
        for expression in ({}, {"A": -1}, {"B": float("nan")}, {"a": 1, "A": 1}, {"G": 100}):
            with self.assertRaises(ValueError):
                cell.predict(expression, "G", "activation", "norman")
        for mode, dataset in (("deletion", "k562"), ("activation", "jurkat"), ("knockdown", "../k562")):
            with self.assertRaises(ValueError):
                cell.predict({"G": 1}, "G", mode, dataset)

    @patch("cell_model._decode", return_value=np.array([1.2, 0.1, -0.4]))
    @patch("cell_model._generate", return_value=("-G5 +G7 -UNKNOWN +G9", True))
    def test_ranked_predictions(self, generate, decode):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", TITAN_CELLGEMMA_DIR=tmp):
            root = Path(tmp)
            (root / "kg_sentences.json").write_text('{"G7": "G7 example"}')
            folder = root / "decoders/norman"
            folder.mkdir(parents=True)
            profile = {f"G{i}": 1.0 for i in range(110)}
            profile["G99"] = 2.0
            (folder / "mean_delta_global.json").write_text(json.dumps(dict.fromkeys(profile, 0.05)))
            result = cell.predict(profile, "g7", "activation", "norman", ["G5", "G404"])
            prompt = generate.call_args.args[1]
            self.assertIn("Gene activation: G7 example\n\nSource: G99 ", prompt)
            self.assertIn("Mean Global prediction: G99 ", prompt)
            self.assertEqual([row[:4] for row in decode.call_args.args[1]],
                             [[1, 0, 2, 1], [1, 1, 2, 1], [0, 0, 2, 1]])
            self.assertEqual(len(result["changes"]), 30)
            self.assertEqual(result["changes"][0]["gene"], "G7")
            self.assertAlmostEqual(result["changes"][0]["lfc"], 1.25, places=5)
            self.assertAlmostEqual(result["panel"][1]["lfc"], -0.35, places=5)
            self.assertEqual(result["missing_panel"], ["G404"])
            self.assertTrue(result["truncated"])
            self.assertIn("Gene activation", result["warning"])
            with self.assertRaises(ValueError):
                cell.predict(profile, "UNKNOWN", "activation", "norman")
            with self.assertRaises(ValueError):
                cell.predict({"G7": 1}, "G7", "activation", "norman")

    def test_no_empty_residual(self):
        with self.assertRaises(RuntimeError):
            cell._reconstruct(None, ["G"], np.zeros(1), "+UNKNOWN")


if __name__ == "__main__":
    unittest.main()
