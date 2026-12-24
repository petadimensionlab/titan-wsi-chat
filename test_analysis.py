import unittest

import numpy as np
from PIL import Image, ImageDraw

from analysis import analyze


class Slide:
    dimensions = (5000, 5000)

    def __init__(self):
        self.properties = {"openslide.mpp-x": "0.5", "openslide.mpp-y": "0.5"}
        self.calls = []

    def read_region(self, location, level, size):
        self.calls.append((location, level, size))
        image = Image.new("RGBA", size, "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((5, 7, 15, 17), fill=(63, 31, 119))
        draw.ellipse((24, 7, 34, 17), fill=(62, 62, 62))
        draw.ellipse((5, 24, 15, 34), fill=(63, 31, 119, 0))
        draw.rectangle((22, 24, 46, 30), fill=(63, 31, 119))
        return image


class AnalysisTests(unittest.TestCase):
    def test_roi(self):
        slide = Slide()
        result = analyze(slide, [70, 20, 100, 80])
        self.assertEqual(slide.calls, [((70, 20), 0, (100, 80))])
        self.assertEqual(result["points"], [[80, 32]])
        self.assertAlmostEqual(result["area_mm2"], 0.002)
        self.assertAlmostEqual(result["density"], 500)
        self.assertFalse(result["sampled"])

    def test_patches(self):
        result = analyze(Slide(), tumor_patches=(np.array([[0, 0], [50, 50], [100, 0], [-1, 0]]), 100))
        self.assertEqual(result["points"], [[10, 12], [110, 12]])
        self.assertEqual(result["total_patches"], 4)
        self.assertTrue(result["sampled"])
        self.assertAlmostEqual(result["area_mm2"], 0.005)

    def test_sampling(self):
        coords = [[i * 64, 0] for i in range(64)]
        result = analyze(Slide(), tumor_patches=(coords, 64))
        self.assertEqual(result["count"], 32)
        self.assertEqual(result["regions"][0], [64, 0, 64, 64])
        self.assertEqual(result["regions"][-1], [4032, 0, 64, 64])

    def test_missing_axis_uses_explicit_calibration(self):
        slide = Slide()
        del slide.properties["openslide.mpp-y"]
        result = analyze(slide, [70, 20, 100, 80], calibration=[0.2, 0.5])
        self.assertEqual(result["mpp"], [0.5, 0.5])
        self.assertIn("校正値", result["summary"])

    def test_large_roi_samples_only_inside_selection(self):
        slide = Slide()
        result = analyze(slide, [100, 100, 4700, 4700], sample_large=True)
        self.assertTrue(result["sampled_roi"])
        self.assertEqual(len(result["regions"]), 16)
        for x, y, w, h in result["regions"]:
            self.assertGreaterEqual(min(x, y), 100)
            self.assertLessEqual(max(x + w, y + h), 4800)
        self.assertIn("選択範囲全体の値ではありません", result["summary"])

    def test_invalid(self):
        slide = Slide()
        for roi in (None, [], [1, 2, 0, 1], [False, 0, 2, 2], [1.1, 1, 1, 1],
                    [4800, 0, 201, 1], [0, 0, 2048, 2049], [0, 0, 4097, 1]):
            with self.assertRaises(ValueError):
                analyze(slide, roi)
        for patches in (([], 1), ([[0, 1]], 2049), ([[5000, 5000]], 10)):
            with self.assertRaises(ValueError):
                analyze(slide, tumor_patches=patches)
        for mpp in (None, "nan", "0", "2"):
            slide.properties["openslide.mpp-x"] = mpp
            with self.assertRaises(ValueError):
                analyze(slide, [0, 0, 20, 20])
        self.assertFalse(slide.calls)
