"""Offline research evaluation on the official GigaTIME paired test patches only."""
import argparse
import csv
import gzip
import hashlib
import importlib.util
import pickle
from pathlib import Path

import numpy as np
from PIL import Image
import torch
from skimage.measure import label

CHANNELS = {"CD3": 13, "CD4": 5, "CD8": 14, "CD20": 12, "CD16": 9, "CD68": 8}


class ArrayReader(pickle.Unpickler):
    def find_class(self, module, name):
        if module == "numpy" and name in ("ndarray", "dtype"):
            return getattr(np, name)
        if module in ("numpy.core.multiarray", "numpy._core.multiarray") and name in ("_reconstruct", "scalar"):
            return getattr(np._core.multiarray, name)
        if module in ("numpy.core.numeric", "numpy._core.numeric") and name == "_frombuffer":
            return np._core.numeric._frombuffer
        raise ValueError((module, name))


def load_model(repo, weights, device):
    path = repo / "scripts" / "archs.py"
    if hashlib.sha256(path.read_bytes()).hexdigest() != "5ff994282d5c60dbb3a62bef5389b3ae85cf0184ee288b127747c01e988e3f4a":
        raise ValueError("Expected official archs.py at acc49b2")
    if hashlib.sha256(weights.read_bytes()).hexdigest() != "d200308302c7fefd13b259c62de546f2c859c28d1079e9f67dc8808915d95d0c":
        raise ValueError("Expected official model.pth at a655603")
    spec = importlib.util.spec_from_file_location("archs", path)
    arch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(arch)
    model = arch.gigatime(23, 3)
    model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    return model.to(device).eval()


@torch.inference_mode()
def infer(model, path, device):
    with Image.open(path) as tile:
        rgb = np.asarray(tile.convert("RGB").resize((512, 512), Image.Resampling.BILINEAR))
    x = torch.tensor(rgb, dtype=torch.float32) / 255
    x = (x - torch.tensor([.485, .456, .406])) / torch.tensor([.229, .224, .225])
    windows = x.reshape(2, 256, 2, 256, 3).permute(0, 2, 4, 1, 3).reshape(4, 3, 256, 256)
    logits = model(windows.to(device))[:, list(CHANNELS.values())].cpu()
    scores = logits.sigmoid().reshape(2, 2, -1, 256, 256).permute(2, 0, 3, 1, 4)
    if not torch.isfinite(scores).all():
        raise ValueError("Nonfinite prediction")
    return scores.reshape(-1, 512, 512).numpy()


def paired_counts(scores, path):
    with gzip.open(path, "rb") as file:
        data = ArrayReader(file).load()
    mask = np.unpackbits(data["comet_array_binary"], axis=-1)[..., :data["original_last_dim"]]
    labels = data["labels_dapi_expanded"]
    if mask.shape != (*labels.shape, 23):
        raise ValueError("Expected a registered 23-channel reference")
    ids = label(labels, background=0, connectivity=2)
    ids = ids.ravel()
    area = np.bincount(ids)[1:]
    counts = []
    for prediction, index in zip(scores, CHANNELS.values()):
        resized = Image.fromarray(prediction).resize(labels.shape[::-1], Image.Resampling.BILINEAR)
        def positive(values):
            return np.bincount(ids, weights=values.ravel())[1:] > area / 2
        pred = positive(np.asarray(resized) > .5)
        actual = positive(mask[..., index])
        counts.append(np.bincount(actual.astype(int)*2 + pred, minlength=4))
    return np.array(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("repo", "weights", "pairs"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--device", default="cpu", choices=("cpu", "mps", "cuda"))
    args = parser.parse_args()
    model = load_model(args.repo, args.weights, args.device)
    with (args.repo / "data/sample_metadata.csv").open() as f:
        keys = [row["pair_name"] for row in csv.DictReader(f)]
    if len(set(keys)) != 50 or len(keys) != 50:
        raise ValueError("Expected all 50 official pairs")
    totals = np.zeros((len(CHANNELS), 4), dtype=np.int64)
    for i, key in enumerate(keys, 1):
        scores = infer(model, args.pairs / (key + "_he.png"), args.device)
        totals += paired_counts(scores, args.pairs / (key + "_comet_binary_thres_labels.pkl.gz"))
        if i % 10 == 0:
            print("pairs", i, flush=True)
    print("marker TN FP FN TP precision recall F1")
    for marker, (tn, fp, fn, tp) in zip(CHANNELS, totals):
        print(marker, tn, fp, fn, tp, *(round(n/d, 5) if d else "NA" for n, d in
              [(tp, tp+fp), (tp, tp+fn), (2*tp, 2*tp+fp+fn)]))


if __name__ == "__main__":
    main()
