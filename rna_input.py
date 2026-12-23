"""Local RNA inputs for exploratory profiles and RNA fraction estimation."""
from __future__ import annotations

import csv
from pathlib import Path

import h5py
import numpy as np
from scipy.optimize import nnls

MAX_GENES = 100_000
MAX_CELLS = 1_000_000
MAX_GROUPS = 256


def _require(ok, message="RNA 入力の形式またはサイズを確認してください。"):
    if not ok:
        raise ValueError(message)


def _text(value):
    return (value.decode("utf-8") if isinstance(value, bytes) else str(value)).strip()


def _unique(names):
    _require(0 < len(names) and all(0 < len(s) <= 256 for s in names)
             and len(set(names)) == len(names), "遺伝子名・列名の空欄や重複を確認してください。")
    return names


def _valid(x):
    _require(np.isfinite(x).all() and (x >= 0).all() and (x <= 1e15).all(),
             "非負の有限なカウントまたは線形発現値が必要です。")


def _csv(path):
    _require(path.is_file() and path.suffix.lower() == ".csv" and path.stat().st_size <= 64 * 1024**2)
    genes, rows = [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        groups = _unique([s.strip() for s in next(reader, [])[1:]])
        _require(len(groups) <= MAX_GROUPS)
        for row in reader:
            if not row:
                continue
            _require(len(row) == len(groups) + 1 and len(rows) < MAX_GENES
                     and (len(rows) + 1) * len(groups) <= 4_000_000)
            genes.append(row[0].strip())
            try:
                rows.append(np.asarray(row[1:], dtype=float))
            except ValueError:
                raise ValueError("CSV の発現値は数値で指定してください。") from None
    _unique(genes)
    values = np.stack(rows)
    _valid(values)
    return genes, groups, values


def _select(groups, group):
    _require(group in groups or group == "", "指定した細胞種・サンプルが見つかりません。")
    return groups.index(group) if group else 0


def _labels(ds, limit):
    _require(ds.ndim == 1 and 0 < ds.size <= limit and ds.dtype.itemsize <= 1024)
    return [_text(s) for s in ds[:]]


def _cells(obs, group):
    if "cell_type" not in obs:
        count = len(obs[_text(obs.attrs.get("_index", "_index"))])
        _require(0 < count <= MAX_CELLS)
        _select(["all"], group)
        return ["all"], np.ones(count, dtype=bool)
    field = obs["cell_type"]
    if isinstance(field, h5py.Group):
        categories = _unique(_labels(field["categories"], MAX_GROUPS))
        codes = field["codes"]
        _require(codes.ndim == 1 and codes.dtype.kind == "i" and 0 < codes.size <= MAX_CELLS)
        codes = codes[:]
        _require(codes.min() >= -1 and codes.max() < len(categories))
        labels = [categories[c] if c >= 0 else "" for c in codes]
    else:
        labels = _labels(field, MAX_CELLS)
    groups = list(dict.fromkeys(s for s in labels if s))
    _require(0 < len(groups) <= MAX_GROUPS, "obs.cell_type の分類数は 1〜256 にしてください。")
    chosen = groups[_select(groups, group)]
    return groups, np.fromiter((s == chosen for s in labels), dtype=bool)


def _aggregate(x, mask, genes):
    shape = (len(mask), genes)
    totals = np.zeros(genes)
    if isinstance(x, h5py.Dataset):
        _require(x.shape == shape and x.size <= 250_000_000 and x.dtype.kind in "iuf")
        step = max(1, 1_000_000 // genes)
        for start in range(0, len(mask), step):
            chosen = mask[start:start + step]
            if chosen.any():
                values = x[start:start + step][chosen]
                _valid(values)
                totals += values.sum(axis=0, dtype=float)
        return totals

    encoding = _text(x.attrs["encoding-type"])
    _require(encoding in ("csr_matrix", "csc_matrix") and tuple(x.attrs["shape"]) == shape)
    csr = encoding == "csr_matrix"
    major, minor = shape if csr else shape[::-1]
    data, idx, ptr = x["data"], x["indices"], x["indptr"]
    _require(data.ndim == 1 and data.dtype.kind in "iuf" and data.size <= 100_000_000
             and idx.shape == data.shape and idx.dtype.kind in "iu"
             and ptr.shape == (major + 1,) and ptr.dtype.kind in "iu")
    ptr = ptr[:].astype(np.int64)
    _require(ptr[0] == 0 and ptr[-1] == data.size and (ptr[1:] >= ptr[:-1]).all())
    for start in range(0, data.size, 1_000_000):
        end = min(start + 1_000_000, data.size)
        values = data[start:end]
        _valid(values)
        indices = idx[start:end].astype(np.int64)
        _require(indices.min() >= 0 and indices.max() < minor)
        outer = np.searchsorted(ptr, np.arange(start, end), side="right") - 1
        cells, cols = (outer, indices) if csr else (indices, outer)
        totals += np.bincount(cols, weights=values * mask[cells], minlength=genes)
    return totals


def _fractions(genes, values, reference):
    ref_genes, types, ref = _csv(reference)
    index = {gene: i for i, gene in enumerate(genes)}
    common = [(i, index[g]) for i, g in enumerate(ref_genes) if g in index]
    _require(len(common) >= len(types) >= 2 and len(types) <= 64,
             "参照には 2〜64 種の細胞と、細胞種数以上の共通遺伝子が必要です。")
    ri, vi = zip(*common)
    a, b = ref[list(ri)], values[list(vi)]
    _require((a.sum(axis=0) > 0).all() and b.sum() > 0, "共通遺伝子の発現が不足しています。")
    a /= a.sum(axis=0)
    _require(np.linalg.matrix_rank(a) == len(types), "参照の細胞種を区別できません。")
    weights, _ = nnls(a, b / b.sum())
    _require(weights.sum() > 0, "RNA 寄与率を推定できません。")
    return dict(zip(types, (weights / weights.sum()).tolist()))


def load_profile(path: Path, group: str, reference: Path | None = None) -> dict:
    """For raw X, pool cells before log1p(CP10K). Bulk NNLS returns no profile."""
    try:
        path = Path(path)
        _require(path.is_file() and isinstance(group, str))
        if path.suffix.lower() == ".h5ad":
            _require(reference is None, "参照 CSV はバルク CSV にのみ使用できます。")
            with h5py.File(path, "r") as f:
                var = f["var"]
                genes = _unique(_labels(var[_text(var.attrs.get("_index", "_index"))], MAX_GENES))
                groups, mask = _cells(f["obs"], group)
                counts = _aggregate(f["X"], mask, len(genes))
                n, source = int(mask.sum()), "h5ad"
        else:
            genes, groups, matrix = _csv(path)
            counts = matrix[:, _select(groups, group)]
            if reference is not None:
                return dict(groups=groups, n=1, source="bulk", expression={},
                            fractions=_fractions(genes, counts, Path(reference)))
            n, source = 1, "deconvolved"
        _require(counts.sum() > 0, "選択したグループの発現量がゼロです。")
        normalized = np.log1p(10_000 * counts / counts.sum())
        return dict(groups=groups, n=n, source=source, expression=dict(zip(genes, normalized.tolist())))
    except (csv.Error, OSError, TypeError, KeyError, IndexError, AttributeError, RuntimeError,
            UnicodeError, np.linalg.LinAlgError):
        raise ValueError("ローカル RNA ファイルの形式と読み取り権限を確認してください。") from None
