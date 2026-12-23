"""Open synthetic report exports and check their content and data types."""
import csv
from io import BytesIO, StringIO
import unittest

from docx import Document
from openpyxl import load_workbook

import office_export


class OfficeExportTests(unittest.TestCase):
    def setUp(self):
        self.rec = {
            "name": "private synthetic identifier",
            "n_patches": "10",
            "pred": "LUAD",
            "pred_scores": "LUAD:0.87512|LUSC:0.12488|unapproved:1",
            "conch": {"frac_tumor": 0.4321, "frac_LYMPH": 0.05},
            "tissue": {"frac_tumor": 0.4, "lymph_to_tumor_med_um": 23.456},
        }
        self.analysis = {
            "mode": "tumor", "regions": [(1, 2, 3, 4)], "total_patches": 2,
            "sampled": True, "count": 4, "area_mm2": 0.125, "density": 32.0,
        }

    def test_word_has_editable_headings_and_demo_label(self):
        output = office_export.render("docx", self.rec, self.analysis, True)
        doc = Document(BytesIO(output))
        paragraphs = {p.text: p.style.name for p in doc.paragraphs}
        self.assertEqual(paragraphs["合成デモ"], "Subtitle")
        self.assertEqual(paragraphs["TITAN 研究レポート"], "Title")
        self.assertEqual(paragraphs["小型濃染核の探索"], "Heading 1")
        self.assertIn("推定腫瘍パッチ 2 枚中 1 枚", paragraphs)
        self.assertNotIn(self.rec["name"], "\n".join(paragraphs))

    def test_xlsx_preserves_numeric_cells_and_source_groups(self):
        output = office_export.render("xlsx", self.rec, self.analysis, False)
        sheet = load_workbook(BytesIO(output)).active
        self.assertEqual(sheet.freeze_panes, "A2")
        rows = {(group, key): (label, value, unit)
                for group, label, key, value, unit in sheet.values}
        self.assertEqual(rows["レポート", "report_type"][1], "研究用")
        self.assertEqual(rows["TITAN", "n_patches"][1], 10)
        self.assertEqual(rows["TITAN", "score_LUAD"][1], 0.87512)
        self.assertEqual(rows["CONCH", "frac_tumor"][1], 0.4321)
        self.assertEqual(rows["組織クラスタ", "frac_tumor"][:2], ("腫瘍・上皮", 0.4))
        self.assertEqual(rows["小型濃染核の探索", "area_mm2"][1:], (0.125, "mm²"))
        self.assertNotIn(("TITAN", "score_unapproved"), rows)

    def test_csv_keeps_japanese_and_unrounded_values(self):
        output = office_export.render("csv", self.rec, self.analysis, True)
        self.assertTrue(output.startswith(b"\xef\xbb\xbf"))
        decoded = output.decode("utf-8-sig")
        rows = list(csv.reader(StringIO(decoded)))
        self.assertIn(["レポート", "利用区分", "report_type", "合成デモ", ""], rows)
        self.assertIn(["組織クラスタ", "リンパ球→腫瘍 最短距離の中央値",
                       "lymph_to_tumor_med_um", "23.456", "µm"], rows)
        self.assertIn(["小型濃染核の探索", "候補密度", "density", "32.0", "個/mm²"], rows)
        self.assertNotIn(self.rec["name"], decoded)

    def test_pdf_with_missing_measurements_has_japanese_font(self):
        output = office_export.render("pdf", {}, None, False)
        self.assertTrue(output.startswith(b"%PDF-"))
        self.assertIn(b"/HeiseiKakuGo-W5", output)
        self.assertTrue(output.rstrip().endswith(b"%%EOF"))


if __name__ == "__main__":
    unittest.main()
