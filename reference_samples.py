"""Only the pinned public reference tiles may enter a demo process."""
import csv
import hashlib
import io
import json
import zipfile

import numpy as np
from PIL import Image
import tifffile

from prepare_pannuke import DEST, SOURCE
from validate_nuclei import CATEGORIES

COHORT = "PanNuke · Lung"
DIGESTS = {
    "manifest.json": "e77f54007210f784384175492bb65069ef6d1c255dbe20fbc5e01100466a734b",
    "lung-1.png": "5ffc310cf64aabb0b48c13cfe33f223d57f742ca81d88bd7248cb1f67bae9a3f",
    "lung-2.png": "abdcd475f8ae99709913075894ba43bc5bf975010d3589c5fab749804865c341",
    "lung-3.png": "77e0bbf17e1e67bf7f9dad9427ed04c21b9688161877647c77a0b6177b37e51b",
}


def load(root, directory=DEST):
    if not directory.exists():
        return {}
    files = {}
    for name, digest in DIGESTS.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024**2:
            raise ValueError("Invalid sample file")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Unexpected PanNuke sample digest")
        files[name] = raw
    manifest = json.loads(files["manifest.json"])
    folder = root / "pannuke"
    folder.mkdir()
    items = {}
    for tile in manifest["tiles"]:
        png = files[tile["image"]]
        with Image.open(io.BytesIO(png)) as im:
            tifffile.imwrite(folder / (tile["id"] + ".tif"), np.asarray(im), tile=(256,256),
                             metadata=None, resolution=(40000,40000), resolutionunit="CENTIMETER",
                             description="Aperio Image Library v12.0.0\n256x256 [0,0 256x256] (256x256) |MPP = 0.25|AppMag = 40")
        items[tile["id"]] = (dict(tile, source=manifest["source"]), png)
    return items


def counts(tile, roi):
    x,y,w,h = roi
    result = dict.fromkeys(CATEGORIES, 0)
    for n in tile["nuclei"]:
        if x <= n["x"] < x+w and y <= n["y"] < y+h:
            result[n["type"]] += 1
    return result


def archive(tile, png):
    def table(header, rows):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerows(rows)
        return output.getvalue().encode("utf-8-sig")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(tile["image"], png)
        z.writestr("reference.json", json.dumps(tile, ensure_ascii=False))
        z.writestr("roi.csv", table(["x","y","width","height","unit","source"],
                                    [[*tile["roi"],"px","derived_from_inflammatory_centroids"]]))
        fields = ["id","type","x","y","area_px"]
        z.writestr("nuclei.csv", table(fields, ([n[k] for k in fields] for n in tile["nuclei"])))
        z.writestr("LICENSE.txt", "\n".join([SOURCE["name"], SOURCE["attribution"], SOURCE["url"],
                  SOURCE["paper_url"], "https://warwick.ac.uk/fac/cross_fac/tia/data/pannuke/",
                  SOURCE["changes"], "Original and derived data: " + SOURCE["license"],
                  SOURCE["license_url"], "For noncommercial research only."]))
    return buf.getvalue()
