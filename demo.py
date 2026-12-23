"""Create a disposable slide and illustrative metadata without reading any inputs."""
import json
import random

import h5py
import numpy as np
import tifffile
from PIL import Image, ImageDraw


def generate(root):
    data = root / "data"
    results = root / "results"
    conch = results / "conch_zeroshot"
    cache = root / ".viewer_cache"
    for path in (data, conch, cache):
        path.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1536, 1024), "#fff8fa")
    draw = ImageDraw.Draw(image)
    rng = random.Random(42)
    draw.ellipse((20, 15, 1516, 1009), fill="#f3bfd4")
    for _ in range(460):
        x, y = rng.randrange(1536), rng.randrange(1024)
        if ((x-768)/680)**2 + ((y-512)/426)**2 > 1:
            continue
        draw.ellipse((x-52,y-34,x+52,y+34), fill=rng.choice(["#e89cbb","#ffe4e9","#f4b4ce"]))
        for _ in range(10):
            u, v = x+rng.randrange(-46,47), y+rng.randrange(-30,31)
            draw.ellipse((u-9,v-4,u+9,v+4), fill="#ac6c9e")
    cells = ["x,y,source,markers"]
    for i in range(420):
        x, y = int(rng.gauss(720,225)), int(rng.gauss(512,130))
        if 0 <= x < 1536 and 0 <= y < 1024:
            marker = ("CD3|CD8", "CD20", "CD3|CD4", "CD16")[i % 4]
            cells.append(f"{x},{y},demo,{marker}")
        draw.ellipse((x-6,y-6,x+6,y+6), fill="#392056")
    (results / "markers").mkdir()
    (results / "markers/synthetic.csv").write_text("\n".join(cells))
    tifffile.imwrite(data / "synthetic.svs", np.asarray(image), tile=(256,256), metadata=None,
                     description="Aperio Image Library v12.0.0\n1536x1024 [0,0 1536x1024] (256x256) |MPP = 0.5|AppMag = 20")
    coords = [(x*256,y*256) for y in range(4) for x in range(6)]
    labels = [0 if 1 <= y//256 <= 2 and 1 <= x//256 <= 4 else 1 for x,y in coords]
    with h5py.File(results / "synthetic.h5", "w") as f:
        f.create_dataset("coords", data=coords).attrs["patch_size_level0"] = 256
        f["features"] = np.random.default_rng(42).normal(size=(24,8))
    (results / "summary.csv").write_text(
        "filename,label,status,n_patches,pred,pred_scores\nsynthetic.svs,DEMO,ok,24,LUAD,LUAD:0.72|LUSC:0.28\n")
    classes = [dict(id="LUAD", ja="肺腺癌", color=[215,72,86]),
               dict(id="STROMA", ja="間質", color=[43,158,136])]
    (conch / "classes.json").write_text(json.dumps(dict(classes=classes)))
    (conch / "slide_metrics.csv").write_text(
        "stem,frac_LUAD,frac_STROMA,frac_tumor\nsynthetic,0.3333,0.6667,0.3333\n")
    np.savez(cache / "conch_results.npz", stems=["synthetic"], counts=[24],
             labels=labels, ids=["LUAD","STROMA"])
