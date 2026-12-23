"""Offline evaluation of analysis.analyze against RationAI/PanNuke fold1."""
import argparse
import hashlib
import io
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from analysis import analyze


FOLD1_SHA256 = "84428c1abae5015baf6b324f4927fe8558bbb6610137eb047a335aae7d040f25"
LUNG = 10
INFLAMMATORY = 1
CATEGORIES = ("neoplastic", "inflammatory", "connective", "dead", "epithelial")


class Patch:
    """Read a 40× PanNuke tile as a level-zero slide, without resampling."""

    properties = {"openslide.mpp-x": "0.25", "openslide.mpp-y": "0.25"}

    def __init__(self, image):
        self.image = image
        self.dimensions = image.size

    def read_region(self, xy, level, size):
        if xy != (0, 0) or level != 0 or size != self.dimensions:
            raise ValueError("Expected a full-resolution tile")
        return self.image


def decode(encoded):
    return Image.open(io.BytesIO(encoded["bytes"]))


def score(row):
    slide = Patch(decode(row["image"]))
    if slide.dimensions != (256, 256):
        raise ValueError("Unexpected tile shape")
    points = analyze(slide, roi=[0, 0, 256, 256])["points"]
    reference = row["categories"].count(INFLAMMATORY)
    tp, errors = 0, Counter()
    if points:
        x, y = np.asarray(points).T
        hits = []
        overlaps = [set() for _ in points]
        for encoded, category in zip(row["instances"], row["categories"], strict=True):
            mask = np.asarray(decode(encoded).convert("1"))
            if mask.shape != (256, 256) or not mask.any():
                raise ValueError("Invalid nuclear mask")
            inside = mask[y, x]
            if category == INFLAMMATORY:
                hits.append(inside)
            for i in np.flatnonzero(inside):
                overlaps[i].add(CATEGORIES[category])
        matched = set()
        if hits:
            indices = maximum_bipartite_matching(csr_matrix(np.asarray(hits)), perm_type="column")
            matched = set(indices[indices >= 0])
            tp = len(matched)
        for i, labels in enumerate(overlaps):
            if i not in matched:
                kind = "outside" if not labels else "multiple" if len(labels) > 1 else next(iter(labels))
                errors["fp_" + ("duplicate" if kind == "inflammatory" else kind)] += 1
    return Counter(images=1, positive_images=int(bool(reference)), candidates=len(points),
                   reference=reference, tp=tp, fp=len(points) - tp, fn=reference - tp, **errors)


def summarize(name, counts):
    tp = counts["tp"]
    print(name, dict(counts))
    for label, numerator, denominator in (
        ("precision", tp, counts["candidates"]),
        ("recall", tp, counts["reference"]),
        ("F1", 2 * tp, counts["candidates"] + counts["reference"]),
    ):
        print(label, f"{numerator / denominator:.2%}" if denominator else "N/A")


def main():
    import pyarrow.parquet as pq

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parquet", type=Path)
    args = parser.parse_args()
    with args.parquet.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != FOLD1_SHA256:
            parser.error("Expected pinned RationAI/PanNuke fold1 parquet (see NUCLEI_VALIDATION.md)")
        source.seek(0)
        total, lung = Counter(), Counter()
        for batch in pq.ParquetFile(source).iter_batches(batch_size=32):
            for row in batch.to_pylist():
                counts = score(row)
                total.update(counts)
                if row["tissue"] == LUNG:
                    lung.update(counts)
    summarize("Lung", lung)
    summarize("All (including Lung)", total)


if __name__ == "__main__":
    main()
