"""No local data required. Optional integration checks use only the pinned files."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import openslide
from PIL import Image, ImageChops

from analysis import analyze
from chat_local import _context, _offline
from reference_samples import DEST, DIGESTS, counts, load, archive


class ReferenceTests(unittest.TestCase):
    def test_half_open_roi(self):
        tile = dict(nuclei=[dict(x=x, y=y, type="inflammatory")
                            for x, y in [(2,3),(4,5),(5,3),(2,6),(1,3),(2,2)]])
        self.assertEqual(counts(tile, [2,3,3,3])["inflammatory"], 2)

    def test_untrusted_files_not_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d)
            for name in DIGESTS:
                (directory/name).write_bytes(b"untrusted")
            with self.assertRaises(ValueError):
                load(directory, directory)
            self.assertFalse((directory / "pannuke").exists())

    @unittest.skipUnless(DEST.is_dir(), "Run prepare_pannuke.py for real tile checks")
    def test_pinned_tiles(self):
        with tempfile.TemporaryDirectory() as d:
            items = load(Path(d))
            self.assertEqual(len(items), 3)
            for key, (tile, png) in items.items():
                roi = tile["roi"]
                with openslide.OpenSlide(str(Path(d)/"pannuke"/(key+".tif"))) as slide:
                    self.assertEqual(slide.dimensions, (256,256))
                    self.assertIsNone(ImageChops.difference(
                        slide.read_region((0,0),0,slide.dimensions).convert("RGB"),
                        Image.open(io.BytesIO(png))).getbbox())
                    result = analyze(slide, roi=roi)
                    self.assertEqual(result["mpp"], [.25,.25])
                result["reference_counts"] = counts(tile,roi)
                ctx = _context(dict(reference=True, reference_row=tile["row"],
                                    reference_total=counts(tile,[0,0,256,256])),result)
                self.assertFalse(ctx["TITAN"])
                self.assertIn("ROI", _offline(ctx,"参照核"))
                self.assertEqual(sum(ctx["reference"]["tile_counts"].values()),len(tile["nuclei"]))
                with zipfile.ZipFile(io.BytesIO(archive(tile,png))) as z:
                    self.assertIsNone(z.testzip())
                    self.assertEqual(json.loads(z.read("reference.json")),tile)
                    table = list(csv.DictReader(io.StringIO(z.read("nuclei.csv").decode("utf-8-sig"))))
                    self.assertEqual(len(table),len(tile["nuclei"]))
