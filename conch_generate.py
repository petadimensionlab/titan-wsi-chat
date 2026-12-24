#!/usr/bin/env python
"""Rebuild CONCH per-patch classification caches for the TITAN viewer.

Runs CONCH zero-shot classification on the same 512x512 level-0 patches the
TITAN H5 tiles reference, then writes the NPZ cache the viewer reads
(stems / counts / labels / ids, labels in H5 coords order, class indices in
classes.json order).

Usage (conch-env venv, which carries torch + conch):
  conch-env/bin/python conch_generate.py --root ../research/AIMedGroup3/LungCancer_WSI \
      --cohort DrHatanaka_TITAN --cohort DrHatanaka_TITAN_m300
"""

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import h5py
import numpy as np
import torch
import torch.nn.functional as F
from conch.open_clip_custom import create_model_from_pretrained, get_tokenizer
from PIL import Image
import openslide

PATCH = 512
CONCH_INPUT = 448
BATCH = 48
PROMPT = "this is a histopathology image of {}"


def conch_tokenize(tokenizer, texts):
    # transformers 5.x removed batch_encode_plus that conch's helper relies on
    out = tokenizer(texts, max_length=127, truncation=True,
                    padding="max_length", add_special_tokens=True,
                    return_tensors="pt")
    return F.pad(out["input_ids"], (0, 1), value=tokenizer.pad_token_id)


def text_embeddings(model, classes, device, tokenizer):
    texts, owner = [], []
    for idx, cls in enumerate(classes):
        for name in cls["names"]:
            texts.append(PROMPT.format(name))
            owner.append(idx)
    tokens = conch_tokenize(tokenizer, texts).to(device)
    with torch.no_grad():
        emb = model.encode_text(tokens)
        emb /= emb.norm(dim=-1, keepdim=True)
    return emb, torch.tensor(owner, device=device)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--cohort", action="append", required=True, dest="cohorts")
    ap.add_argument("--weights", default="hf_hub:MahmoodLab/conch")
    ap.add_argument("--hf-token", default=None)
    ap.add_argument("--cache", type=Path, default=None,
                    help="cache dir (default: <root>/.viewer_cache)")
    args = ap.parse_args()

    root = args.root.expanduser().resolve()
    cache = (args.cache or root / ".viewer_cache").expanduser()
    cache.mkdir(parents=True, exist_ok=True)
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model, preprocess = create_model_from_pretrained(
        "conch_ViT-B-16", args.weights, hf_auth_token=args.hf_token,
        device=device, return_transform=True)
    model.eval()
    tokenizer = get_tokenizer()

    config = root / "cohorts.json"
    if config.is_file():
        cohorts = json.loads(config.read_text(encoding="utf-8"))
    else:
        dirs = sorted(d for d in (root / "results").glob("*") if d.is_dir() and
                      ((d / "summary.csv").exists() or any(d.glob("*.h5"))))
        cohorts = [dict(name=d.name,
                        data_dir="data/" + d.name.split("_TITAN")[0],
                        results_dir=str(d.relative_to(root))) for d in dirs]
    for cohort in cohorts:
        if cohort["name"] not in args.cohorts:
            continue
        results = root / cohort["results_dir"]
        rd = results.name
        classes = json.loads((results / "conch_zeroshot" / "classes.json")
                             .read_text(encoding="utf-8"))["classes"]
        ids = [c["id"] for c in classes]
        text_emb, owner = text_embeddings(model, classes, device, tokenizer)
        stems, counts, labels = [], [], []
        for h5 in sorted(results.glob("*.h5")):
            stem = h5.stem
            image = None
            data_dir = root / cohort["data_dir"]
            # the viewer keys slides by filename with spaces replaced by underscores
            by_stem = {p.stem.replace(" ", "_"): p
                       for p in data_dir.glob("*.ndpi")}
            by_stem.update({p.stem.replace(" ", "_"): p
                            for ext in (".svs", ".tif", ".tiff")
                            for p in data_dir.glob(f"*{ext}")})
            image = by_stem.get(stem)
            if image is None:
                print(f"[{rd}] {stem}: no image, skipped", file=sys.stderr)
                continue
            with h5py.File(h5, "r") as f:
                coords = f["coords"][:].astype(np.int64)
            slide = openslide.OpenSlide(str(image))
            out = np.empty(len(coords), dtype=np.uint8)
            for start in range(0, len(coords), BATCH):
                box = coords[start:start + BATCH]
                tiles = [preprocess(slide.read_region((int(x), int(y)), 0,
                             (PATCH, PATCH)).convert("RGB"))
                         for x, y in box]
                batch = torch.stack(tiles).to(device)
                with torch.no_grad():
                    img = model.encode_image(batch)
                    img /= img.norm(dim=-1, keepdim=True)
                    sim = img @ text_emb.T
                hits = sim.argmax(dim=-1)
                out[start:start + len(box)] = owner[hits].cpu().numpy()
            slide.close()
            stems.append(stem)
            counts.append(len(coords))
            labels.append(out)
            print(f"[{rd}] {stem}: {len(coords)} patches", flush=True)
        if not stems:
            print(f"[{rd}] nothing generated", file=sys.stderr)
            continue
        target = cache / f"conch_{rd}.npz"
        temporary = cache / f".{target.name}.{uuid4().hex}.tmp"
        try:
            with temporary.open("xb") as output:
                np.savez_compressed(
                    output, stems=np.array(stems), counts=np.array(counts, dtype=np.int64),
                    labels=np.concatenate(labels), ids=np.array(ids),
                )
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        print(f"[{rd}] wrote {target} ({len(stems)} slides)")


if __name__ == "__main__":
    main()
