"""Read an optional, local immune knowledge graph without copying its data."""
import csv
import heapq
import os
import re
from pathlib import Path


def _directory():
    configured = os.environ.get("TITAN_KG_DIR")
    if configured:
        return Path(configured).expanduser()
    for parent in Path(__file__).resolve().parents:
        directory = parent / "immune-knowledgegraph.github.io" / "data"
        if directory.is_dir():
            return directory
    raise ValueError("免疫知識グラフの data フォルダを TITAN_KG_DIR に指定してください。")


def search(cell, query):
    """Rank exact node matches first, then by descending edge weight."""
    if not isinstance(cell, str) or cell.strip().upper() not in ("T", "B", "NK"):
        raise ValueError("細胞種は T、B、NK のいずれかを指定してください。")
    if not isinstance(query, str) or len(query) > 256:
        raise ValueError("検索語は 256 文字以内の文字列にしてください。")
    key = query.strip().casefold()
    filename = cell.strip().upper() + "_relationships_pmid_gene_normalized.csv"
    path = _directory() / filename
    columns = (":START_ID", ":END_ID", "relationship", "weight:int", "sources")
    top = []
    total = 0
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            header = next(rows, [])
            indices = [header.index(c) for c in columns]
            for row in rows:
                if not row:
                    continue
                src, dst, rel, value, refs = [row[i].strip() for i in indices]
                weight = int(value)
                if not (src and dst and rel) or weight < 0:
                    raise ValueError
                nodes = (src.casefold(), dst.casefold())
                if key and key not in nodes[0] and key not in nodes[1]:
                    continue
                total += 1
                # Preserve source order for ties while retaining only the best 30.
                entry = (key in nodes, weight, -total, src, dst, rel, refs)
                if len(top) < 30:
                    heapq.heappush(top, entry)
                else:
                    heapq.heappushpop(top, entry)
    except OSError:
        raise ValueError(f"{filename} を開けません。TITAN_KG_DIR を確認してください。") from None
    except (csv.Error, ValueError, IndexError):
        raise ValueError(f"{filename} の CSV 形式が正しくありません。") from None
    items = []
    for _, weight, _, src, dst, rel, refs in sorted(top, reverse=True):
        pmids = re.findall(r"\b([0-9]{1,9})\.txt\b", refs)
        items.append(dict(source=src, target=dst, relation=rel, weight=weight,
                          pmids=list(dict.fromkeys(pmids))))
    return {"items": items, "total": total}


# Search contexts only. Marker presence never assigns a lineage.
CONTEXTS = {"CD3":"T", "CD4":"T", "CD8":"T", "CD20":"B", "CD16":"NK"}


def region_markers(path, regions, demo=False):
    """One row per cell centroid, with pipe-separated upstream marker calls."""
    if not path.is_file():
        return []
    counts = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not {"x","y","source","markers"}.issubset(reader.fieldnames or []):
                raise ValueError
            for row in reader:
                x, y = int(row["x"]), int(row["y"])
                source = row["source"]
                if source not in ("mIF","IHC","GigaTIME") and not (demo and source == "demo"):
                    raise ValueError
                if not any(a <= x < a+w and b <= y < b+h for a,b,w,h in regions):
                    continue
                for marker in {m.strip().upper() for m in row["markers"].split("|")}:
                    if marker in CONTEXTS:
                        key = source, marker
                        counts[key] = counts.get(key, 0) + 1
    except (ValueError, TypeError, AttributeError, OSError, csv.Error):
        raise ValueError("マーカー CSV の列・座標・出典を確認してください。") from None
    return [dict(source=s, marker=m, count=n, cell=CONTEXTS[m]) for (s,m),n in sorted(counts.items())]
