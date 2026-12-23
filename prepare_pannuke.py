"""Prepare three local PanNuke reference tiles. No app or public folder is modified.

Install pyarrow in the viewer's Python environment. Run
    python prepare_pannuke.py /path/to/fold1.parquet
or python prepare_pannuke.py --download to fetch the pinned file temporarily.
The dataset and derived annotations are for noncommercial use under CC BY-NC-SA 4.0.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

import numpy as np

from validate_nuclei import CATEGORIES, FOLD1_SHA256, INFLAMMATORY, LUNG, decode


DEST = Path.home() / ".local/share/titan-viewer/pannuke"
REPO = "https://huggingface.co/datasets/RationAI/PanNuke"
REVISION = "1f498f7bd6a85ef5f204c592b41ac881eab61005"
URL = f"{REPO}/resolve/{REVISION}/data/fold1-00000-of-00001.parquet"
SOURCE = {
    "name": "PanNuke",
    "url": f"{REPO}/tree/{REVISION}",
    "license": "CC BY-NC-SA 4.0",
    "license_url": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "attribution": "Gamper et al. (2019, 2020), RationAI conversion",
    "paper_url": "https://arxiv.org/abs/2003.10778",
    "split": "fold1",
    "tissue": "Lung",
    "sha256": FOLD1_SHA256,
    "changes": (
        "Top three lung tiles by inflammatory nucleus count, ties by zero-based row. "
        "Original PNGs unchanged. Binary instance masks converted to pixel-edge contours "
        "(even-odd fill), pixel-center centroids and pixel areas. Coordinates start at "
        "the top left. ROI [x,y,width,height] is the first 128 px square in row-major "
        "order with the most inflammatory centroids. Selected examples only, not a "
        "prevalence estimate or a tumor annotation."
    ),
}


def contours(mask):
    """Trace directed edges. Shared edges of adjacent foreground pixels cancel."""
    edges = set()
    for y, x in np.argwhere(mask).tolist():
        corners = [(x, y), (x+1, y), (x+1, y+1), (x, y+1)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            if (b, a) in edges:
                edges.remove((b, a))
            else:
                edges.add((a, b))
    outgoing = {}
    for a, b in sorted(edges):
        outgoing.setdefault(a, []).append(b)
    rings = []
    while outgoing:
        start = p = next(iter(outgoing))
        ring = []
        while True:
            ring.append(p)
            dest = outgoing[p].pop()
            if not outgoing[p]:
                del outgoing[p]
            p = dest
            if p == start:
                break
        # Omit redundant vertices along straight edges.
        rings.append([b for a, b, c in zip(ring[-1:] + ring[:-1], ring, ring[1:] + ring[:1])
                      if a[0] != c[0] and a[1] != c[1]])
    return rings


def nuclei_for(row):
    nuclei = []
    for i, (encoded, category) in enumerate(zip(row["instances"], row["categories"], strict=True), 1):
        mask = np.asarray(decode(encoded).convert("1"))
        if mask.shape != (256, 256) or not mask.any():
            raise ValueError("Invalid nuclear mask")
        y, x = mask.nonzero()
        nuclei.append(dict(id=i, type=CATEGORIES[category], x=round(float(x.mean()) + .5, 4),
                           y=round(float(y.mean()) + .5, 4), area_px=len(x), contours=contours(mask)))
    return nuclei


def reference_roi(nuclei):
    side = 128
    starts = np.arange(256 - side + 1)
    hits = np.zeros((len(starts), len(starts)), dtype=int)
    for nucleus in nuclei:
        if nucleus["type"] == CATEGORIES[INFLAMMATORY]:
            x, y = nucleus["x"], nucleus["y"]
            hit_x = (starts <= x) & (x < starts + side)
            hit_y = (starts <= y) & (y < starts + side)
            hits += hit_y[:, None] & hit_x
    y, x = np.unravel_index(hits.argmax(), hits.shape)
    return [int(x), int(y), side, side]


def extract(source, directory):
    import pyarrow.parquet as pq

    if hashlib.file_digest(source, "sha256").hexdigest() != FOLD1_SHA256:
        raise ValueError("Expected pinned RationAI/PanNuke fold1 parquet")
    source.seek(0)
    parquet = pq.ParquetFile(source)
    labels = parquet.read(columns=["tissue", "categories"]).to_pylist()
    ranked = sorted((row["categories"].count(INFLAMMATORY), i)
                    for i, row in enumerate(labels)
                    if row["tissue"] == LUNG and INFLAMMATORY in row["categories"])
    indices = [i for n, i in sorted(ranked, key=lambda pair: -pair[0])[:3]]
    rows = {}
    offset = 0
    for group in range(parquet.num_row_groups):
        end = offset + parquet.metadata.row_group(group).num_rows
        needed = [i for i in indices if offset <= i < end]
        if needed:
            table = parquet.read_row_group(group)
            for i in needed:
                rows[i] = table.slice(i - offset, 1).to_pylist()[0]
        offset = end
    tiles = []
    for number, i in enumerate(indices, 1):
        row = rows[i]
        with decode(row["image"]) as image:
            if (image.format, image.mode, image.size) != ("PNG", "RGB", (256, 256)):
                raise ValueError("Expected a 256 px RGB PNG")
            image.verify()
        key = f"lung-{number}"
        filename = key + ".png"
        nuclei = nuclei_for(row)
        tiles.append(dict(id=key, image=filename, row=i, width=256, height=256,
                          mpp=.25, roi=reference_roi(nuclei), nuclei=nuclei))
        (directory / filename).write_bytes(row["image"]["bytes"])
    manifest = dict(version=1, source=SOURCE, tiles=tiles)
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n"
    (directory / "manifest.json").write_bytes(payload.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parquet", nargs="?", type=Path)
    parser.add_argument("--download", action="store_true", help="Fetch the pinned fold1 parquet (~280 MB)")
    args = parser.parse_args()
    if bool(args.parquet) == args.download:
        parser.error("Provide an existing parquet file or --download")
    DEST.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=DEST.parent) as work:
        root = Path(work)
        source = args.parquet or root / "fold1.parquet"
        if args.download:
            with urlopen(URL, timeout=120) as response, source.open("wb") as out:
                shutil.copyfileobj(response, out)
        staging = root / "pannuke"
        staging.mkdir(mode=0o700)
        with source.open("rb") as stream:
            extract(stream, staging)
        files = sorted(staging.iterdir())
        if DEST.exists():
            if DEST.is_symlink() or any((DEST / f.name).is_symlink() or
                                        not (DEST / f.name).is_file() or
                                        (DEST / f.name).read_bytes() != f.read_bytes() for f in files):
                raise SystemExit(f"Existing dataset differs. Move it aside first: {DEST}")
        else:
            staging.rename(DEST)
        for f in files:
            path = DEST / f.name
            print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)


if __name__ == "__main__":
    main()
