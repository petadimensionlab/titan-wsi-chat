#!/usr/bin/env python3
"""TITAN 解析結果 × WSI 画像 統合ビューワ.

data/ の NDPI 画像と results/ の TITAN 出力 (summary.csv, .h5, .pt) を
ファイル名で突合し, スライド表示 + パッチ座標オーバーレイ + メタデータ表示を行う.

起動: ./run_viewer.sh  (http://localhost:8700)
"""
from __future__ import annotations

import os
import secrets
import sys
import tempfile
import csv
import hashlib
import io
import json
import math
import threading
from collections import OrderedDict
from pathlib import Path
from zipfile import BadZipFile

import h5py
import numpy as np
import openslide
from flask import Flask, Response, abort, g, jsonify, request, send_from_directory
from PIL import Image

import base64
import subprocess
import deep_research
import office_export
import rna
import exports
import graphical
import knowledge
import feedback
import uploads
import webui
import reference_samples as samples
from report_session import parse_session
from access import Access
from analysis import analyze, pixel_sizes, select_regions
from chat_local import respond, _context

STATIC = Path(__file__).resolve().parent / "dist"
TILE = 256
DEMO = __name__ == "__main__" and "--demo" in sys.argv
access = Access()


PUBLIC_ENGINE = os.getenv("TITAN_PUBLIC_CHAT", "")
if os.getenv("TITAN_CONTAINER") == "1" and PUBLIC_ENGINE and not access.host:
    raise RuntimeError("Configure Cloudflare Access before starting the public viewer")


def public_model():
    if access.host and PUBLIC_ENGINE in ("ollama", "strata"):
        model = os.getenv("TITAN_LLM_MODEL")
        if not model or not os.getenv("TITAN_LLM_URL"):
            raise RuntimeError("Configure a fixed local model and endpoint")
        return model
    return None


_public_generation = threading.BoundedSemaphore(1)
if public_model() and os.getenv("TITAN_LLM_KEY_FILE"):
    os.environ["TITAN_LLM_KEY"] = Path(os.environ["TITAN_LLM_KEY_FILE"]).read_text().strip()
    if not os.environ["TITAN_LLM_KEY"]:
        raise RuntimeError("Empty local LLM key")

if access.host and not DEMO and os.getenv("TITAN_PUBLIC_DATA") != "1":
    raise RuntimeError("Cloudflare mode requires --demo or TITAN_PUBLIC_DATA=1 with Access. "
                       "Refusing to discover local slides.")
REFERENCES = {}
if DEMO:
    from demo import generate
    _temporary = tempfile.TemporaryDirectory()
    ROOT = Path(_temporary.name)
    generate(ROOT)
    if "--pannuke" in sys.argv:
        REFERENCES = samples.load(ROOT)
        if not REFERENCES:
            raise RuntimeError("Run prepare_pannuke.py before --pannuke")
else:
    ROOT = Path(os.environ.get("TITAN_ROOT", STATIC.parent.parent)).expanduser().resolve()
CACHE = Path(os.environ.get("TITAN_CACHE", ROOT / ".viewer_cache"))


def discover():
    """Flat data/results or one results directory per cohort."""
    base = ROOT / "results"
    config = ROOT / "cohorts.json"
    if not DEMO and "TITAN_ROOT" not in os.environ and not config.exists():
        config = STATIC.parent / "cohorts.local.json"
    if not DEMO and config.is_file():
        return json.loads(config.read_text(encoding="utf-8"))
    dirs = sorted(d for d in base.glob("*") if d.is_dir() and
                  ((d / "summary.csv").exists() or any(d.glob("*.h5"))))
    if not dirs or (base / "summary.csv").exists() or any((ROOT / "data").glob("*.*")):
        dirs.insert(0, base)
    return [dict(name="合成デモ" if DEMO else d.name,
                 data_dir="data" if d == base else "data/" + d.name.split("_TITAN")[0],
                 results_dir=str(d.relative_to(ROOT))) for d in dirs]


COHORTS = discover()
if REFERENCES:
    COHORTS.append(dict(name=samples.COHORT, data_dir="pannuke", results_dir="pannuke_results"))
app = Flask(__name__, static_folder=None)
app.config.update(MAX_CONTENT_LENGTH=65536, TRUSTED_HOSTS=["localhost", "127.0.0.1"])
temporary_images = uploads.Uploads(app, access)


def slide_record(sid):
    temporary = temporary_images.get(sid)
    return temporary.record if temporary else BY_ID.get(sid)


@app.before_request
def local_only():
    public = access.host
    if not public and ("Cf-Ray" in request.headers or "Cf-Access-Jwt-Assertion" in request.headers):
        abort(403)
    if public and not access.accepts(request.headers.get("Cf-Access-Jwt-Assertion")):
        abort(403)
    if public and request.method == "POST" and not request.origin:
        abort(403)
    origin = f"https://{public}" if public else request.host_url.rstrip("/")
    if request.method == "POST" and request.origin and request.origin != origin:
        abort(403)


@app.after_request
def privacy(response):
    response.headers["Cache-Control"] = "no-store"
    if access.host:
        response.headers["Cloudflare-CDN-Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; form-action 'none'; object-src 'none'"
        if not request.path.startswith("/api/report/") else "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'")
    return response


def stem_key(name: str) -> str:
    return Path(name).stem.replace(" ", "_")


# ---------------------------------------------------------------- index ---
def build_index() -> list[dict]:
    slides: list[dict] = []
    sid = 0
    for cohort in COHORTS:
        data_dir = ROOT / cohort["data_dir"]
        res_dir = ROOT / cohort["results_dir"]

        summary: dict[str, dict] = {}
        scsv = res_dir / "summary.csv"
        if scsv.exists():
            with scsv.open(newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    summary[stem_key(row.get("filename", ""))] = row

        seen: set[str] = set()
        imgs = sorted(
            p for p in data_dir.glob("*")
            if p.suffix.lower() in {".ndpi", ".svs", ".tif", ".tiff"}
            and not p.name.startswith("._")
        ) if data_dir.exists() else []
        for p in imgs:
            key = stem_key(p.name)
            seen.add(key)
            h5 = res_dir / f"{key}.h5"
            pt = res_dir / f"{key}.pt"
            slides.append(
                _record(
                    sid, cohort, str(p.relative_to(ROOT)), key,
                    h5 if h5.exists() else None,
                    pt if pt.exists() else None,
                    summary.get(key),
                )
            )
            sid += 1

        # 結果のみ (画像が見つからない) レコード
        for key, row in sorted(summary.items()):
            if key in seen:
                continue
            h5 = res_dir / f"{key}.h5"
            pt = res_dir / f"{key}.pt"
            if not key:
                continue
            slides.append(
                _record(
                    sid, cohort, Path(row.get("filename", key)).name, key,
                    h5 if h5.exists() else None,
                    pt if pt.exists() else None,
                    row,
                )
            )
            sid += 1
    return slides


def _record(
    sid: int, cohort: dict, rel_path: str, key: str,
    h5: Path | None, pt: Path | None, row: dict | None,
) -> dict:
    rec = {
        "id": sid,
        "cohort": cohort["name"],
        "name": Path(rel_path).name,
        "key": key,
        "path": rel_path,
        "has_image": (ROOT / rel_path).is_file() and Path(rel_path).parent == Path(cohort["data_dir"]),
        "has_h5": h5 is not None,
        "has_pt": pt is not None,
        "has_report": (ROOT / cohort["results_dir"] / "report.html").exists(),
        "h5": str(h5.relative_to(ROOT)) if h5 else None,
        "pt": str(pt.relative_to(ROOT)) if pt else None,
        "label": (row or {}).get("label", ""),
        "status": (row or {}).get("status", ""),
        "n_patches": (row or {}).get("n_patches", ""),
        "size_mb": (row or {}).get("size_mb", ""),
        "seconds": (row or {}).get("seconds", ""),
        "pred": (row or {}).get("pred", ""),
        "pred_scores": (row or {}).get("pred_scores", ""),
        "error": (row or {}).get("error", ""),
    }
    if REFERENCES and cohort["name"] == samples.COHORT:
        tile = REFERENCES[key][0]
        rec.update(reference=True, label="Lung", reference_row=tile["row"],
                   reference_total=samples.counts(tile, [0, 0, tile["width"], tile["height"]]))
    return rec


SLIDES = build_index()
BY_ID = {s["id"]: s for s in SLIDES}

# ------------------------------------------------- 組織クラスタ解析 (A-1〜3) ---
TISSUE_COHORT = next((c for c in COHORTS if
                      (ROOT / c["results_dir"] / "tissue_analysis").is_dir()), COHORTS[0])
TISSUE_DIR = ROOT / TISSUE_COHORT["results_dir"] / "tissue_analysis"
TISSUE: dict = {"clusters": [], "metrics": {}}


def load_tissue() -> None:
    TISSUE["clusters"] = []
    TISSUE["metrics"] = {}
    tj = TISSUE_DIR / "cluster_table.json"
    if tj.exists():
        try:
            TISSUE["clusters"] = json.loads(tj.read_text(encoding="utf-8")).get("clusters", [])
        except json.JSONDecodeError:
            pass
    tm = TISSUE_DIR / "slide_metrics.csv"
    if tm.exists():
        with tm.open(newline="", encoding="utf-8") as f:
            TISSUE["metrics"] = {r["stem"]: r for r in csv.DictReader(f)}


load_tissue()

# ------------------------------------------------- CONCH zero-shot (B) ---
CONCH: dict = {"classes": []}
_conch_npz: dict = {}        # results_dir 名 -> {stems, labels, counts}
_conch_metrics: dict = {}    # results_dir 名 -> {stem: csv row}
_conch_errors: dict = {}
_conch_signatures: dict = {}
_conch_lock = threading.Lock()


def read_conch_cache(path, ids):
    with np.load(path, allow_pickle=False) as data:
        stems, counts, labels = (data[key] for key in ("stems", "counts", "labels"))
        if ("ids" in data and (data["ids"].ndim != 1 or data["ids"].tolist() != ids)
                or stems.ndim != 1 or stems.dtype.kind != "U"
                or counts.shape != stems.shape or counts.dtype.kind not in "iu"
                or np.any(counts < 0) or labels.ndim != 1 or labels.dtype.kind not in "iu"
                or np.any(labels < 0) or np.any(labels >= len(ids))
                or sum(map(int, counts)) != len(labels)):
            raise ValueError("Invalid CONCH cache")
        return dict(stems=stems.tolist(), labels=labels, counts=counts)


def load_conch(*, changed_only=False) -> None:
    with _conch_lock:
        _load_conch(changed_only)


def _load_conch(changed_only):
    for cohort in COHORTS:
        rd = Path(cohort["results_dir"]).name
        res_dir = ROOT / cohort["results_dir"] / "conch_zeroshot"
        basename = f"conch_{rd}.npz"
        cj = res_dir / "classes.json"
        paths = dict.fromkeys((res_dir / basename, res_dir.parent / basename,
                               ROOT / ".viewer_cache" / basename, CACHE / basename))
        mcsv = res_dir / "slide_metrics.csv"
        signatures = {}
        for path in (cj, mcsv, *paths):
            try:
                stat = path.stat()
                signatures[path] = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            except OSError:
                continue
        if changed_only and _conch_signatures.get(rd) == signatures:
            continue
        _conch_signatures[rd] = signatures
        candidates = [path for path in paths if path in signatures]
        cache = None
        try:
            classes = json.loads(cj.read_text(encoding="utf-8"))["classes"]
            ids = [c["id"] for c in classes]
            if not ids or any(not isinstance(key, str) for key in ids) or len(set(ids)) != len(ids):
                raise ValueError("Invalid CONCH classes")
        except (OSError, KeyError, TypeError, ValueError):
            _conch_errors[rd] = "CONCH の分類定義（classes.json）を読み込めません。"
        else:
            if not CONCH["classes"]:
                CONCH["classes"] = classes
            if classes != CONCH["classes"]:
                _conch_errors[rd] = "CONCH の分類定義が他のコホートと一致しません。"
            elif not candidates:
                _conch_errors[rd] = "CONCH のパッチ分類キャッシュ（NPZ）が見つかりません。"
            else:
                _conch_errors[rd] = "CONCH のパッチ分類キャッシュ（NPZ）の形式や分類 ID が一致しません。"
                for npz in candidates:
                    try:
                        cache = read_conch_cache(npz, ids)
                    except (OSError, KeyError, ValueError, TypeError, BadZipFile):
                        continue
                    _conch_errors.pop(rd, None)
                    break
        if cache is None:
            _conch_npz.pop(rd, None)
        else:
            _conch_npz[rd] = cache
        rows = {}
        if mcsv in signatures:
            try:
                with mcsv.open(newline="", encoding="utf-8") as f:
                    rows = {r["stem"]: r for r in csv.DictReader(f)}
            except (OSError, KeyError, UnicodeError, csv.Error):
                pass
        _conch_metrics[rd] = rows


load_conch()

# ------------------------------------------------------- openslide cache ---
_slide_cache: "OrderedDict[int, openslide.OpenSlide]" = OrderedDict()
_slide_lock = threading.Lock()

# 低解像度側 (downsample > THUMB_FACTOR) のタイルは、この倍率のサムネイルから生成
THUMB_FACTOR = 8
_thumb_cache: "OrderedDict[int, Image.Image]" = OrderedDict()


def get_slide(sid: int) -> openslide.OpenSlide:
    temporary = temporary_images.get(sid)
    if temporary:
        # Keep the underlying unnamed file alive for the whole request.
        g.temporary_image = temporary
        return temporary.slide
    rec = BY_ID.get(sid)
    if not rec or not rec["has_image"]:
        abort(404, "slide image not found")
    with _slide_lock:
        if sid in _slide_cache:
            s = _slide_cache.pop(sid)
            _slide_cache[sid] = s
            return s
    s = openslide.OpenSlide(str(ROOT / rec["path"]))
    with _slide_lock:
        _slide_cache[sid] = s
        while len(_slide_cache) > 4:
            _slide_cache.popitem(last=False)
    return s


def get_thumb(sid: int) -> Image.Image:
    """THUMB_FACTOR 倍率のサムネイル (ディスク+メモリキャッシュ)."""
    with _slide_lock:
        if sid in _thumb_cache:
            im = _thumb_cache.pop(sid)
            _thumb_cache[sid] = im
            return im
    rec = BY_ID[sid]
    s = get_slide(sid)
    p = ROOT / rec["path"]
    tag = hashlib.md5(f"{p}:{p.stat().st_mtime_ns}:tf{THUMB_FACTOR}".encode()).hexdigest()
    cache_jpg = CACHE / f"thumb_{tag}.jpg"
    if cache_jpg.exists():
        im = Image.open(cache_jpg)
        im.load()
    else:
        CACHE.mkdir(exist_ok=True)
        im = s.get_thumbnail(
            (max(1, s.dimensions[0] // THUMB_FACTOR),
             max(1, s.dimensions[1] // THUMB_FACTOR))
        ).convert("RGB")
        im.save(cache_jpg, quality=90)
    with _slide_lock:
        _thumb_cache[sid] = im
        while len(_thumb_cache) > 8:
            _thumb_cache.popitem(last=False)
    return im


# ----------------------------------------------------------------- api ---
rna.install(app, access)
feedback.install(app, access)


@app.get("/simulation")
@app.get("/simulation/")
def simulation_page():
    return send_from_directory(STATIC / "simulation", "index.html")


@app.get("/rna")
@app.get("/rna/")
def rna_page():
    return send_from_directory(STATIC / "rna", "index.html")


@app.get("/")
def index():
    if not access.host:
        return send_from_directory(STATIC, "index.html")
    try:
        html = (STATIC / "index.html").read_text(encoding="utf-8")
    except FileNotFoundError:
        abort(404)
    # Cloudflare authentication has already been checked by before_request.
    html = html.replace("data-access-logout hidden", "data-access-logout", 1)
    return Response(html, mimetype="text/html")


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(STATIC / "static", name)


@app.get("/_astro/<path:name>")
def assets(name):
    return send_from_directory(STATIC / "_astro", name)


@app.get("/api/slides")
def api_slides():
    temporary = temporary_images.get()
    return jsonify(
        {
            "has_reference": bool(REFERENCES),
            "public_demo": bool(access.host),
            "session_scope": hashlib.sha256(request.headers.get("Cf-Access-Jwt-Assertion", "").encode()).hexdigest() if access.host else "local",
            "public_data": bool(access.host and not DEMO and os.getenv("TITAN_PUBLIC_DATA") == "1"),
            "public_model": public_model(),
            "public_engine": PUBLIC_ENGINE if public_model() else None,
            "native_apps": sys.platform == "darwin" and not access.host,
            "cohorts": [c["name"] for c in COHORTS],
            "slides": SLIDES + ([temporary.record] if temporary else []),
            "uploads": temporary_images.enabled,
            "upload_limit_mb": temporary_images.max_bytes // 1024**2,
            "has_atlas": (ROOT / "reports/atlas_manifest.json").is_file(),
            "has_summary": (ROOT / "reports/conch_zeroshot_report.html").is_file(),
        }
    )


@app.post("/api/uploads")
def upload_image():
    if not temporary_images.enabled:
        abort(404)
    expected = f"https://{access.host}" if access.host else request.host_url.rstrip("/")
    if request.origin != expected:
        abort(403)
    request.max_content_length = temporary_images.max_bytes
    length = request.content_length
    if not length or length > temporary_images.max_bytes:
        return jsonify(error="画像のサイズが上限を超えているか、サイズを取得できません。"), 413
    if request.mimetype != "application/octet-stream":
        return jsonify(error="画像ファイルを選択してください。"), 415
    try:
        mpp = request.headers.get("X-Titan-MPP")
        if mpp:
            mpp = float(mpp)
            if not 0.1 <= mpp <= 1.0:
                raise ValueError("画素サイズは 0.1〜1.0 µm/px の範囲で指定してください。")
        return jsonify(temporary_images.add(request.stream, length, mpp)), 201
    except uploads.UploadFull as exc:
        return jsonify(error=str(exc)), 429
    except (ValueError, openslide.OpenSlideError, Image.DecompressionBombError, OSError):
        return jsonify(error="画像を開けません。対応形式、画素サイズ、一時メモリの空きを確認してください。"), 422


@app.post("/api/uploads/<int:sid>/remove")
def remove_upload(sid):
    expected = f"https://{access.host}" if access.host else request.host_url.rstrip("/")
    if request.origin != expected:
        abort(403)
    if not temporary_images.remove(sid):
        abort(404)
    with _recent_lock:
        for key in list(_recent):
            if key[0] == sid:
                del _recent[key]
    return jsonify(removed=True)


@app.get("/api/slide/<int:sid>/reference")
@app.get("/api/slide/<int:sid>/sample.zip")
def sample_data(sid):
    rec = slide_record(sid)
    if not rec or not rec.get("reference"):
        abort(404)
    tile, png = REFERENCES[rec["key"]]
    if request.path.endswith(".zip"):
        return Response(samples.archive(tile, png), mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="PanNuke-{tile["id"]}.zip"'})
    return jsonify(tile)


@app.get("/api/slide/<int:sid>")
def api_slide(sid: int):
    rec = slide_record(sid)
    if rec is None:
        abort(404)
    info = dict(rec)
    if rec["has_image"]:
        s = get_slide(sid)
        w0, h0 = s.dimensions
        n_levels = 1 + max(0, math.ceil(math.log2(max(w0, h0))))
        info["levels"] = [
            {
                "level": i,
                "width": math.ceil(w0 / 2**i),
                "height": math.ceil(h0 / 2**i),
                "downsample": 2**i,
            }
            for i in range(n_levels)
        ]
        info["mpp_axes"] = pixel_sizes(s.properties)
        info["mpp"] = info["mpp_axes"][0]
    try:
        labels, _, _ = conch_patch_data(rec)
    except ValueError as exc:
        info.update(has_conch_cache=False, conch_analysis=False, conch_note=str(exc))
    else:
        has_tumor = bool(np.any(np.isin(labels, tumor_classes())))
        info.update(has_conch_cache=True, conch_analysis=has_tumor,
                    conch_note="" if has_tumor else "LUAD・LUSC の推定腫瘍パッチがありません。")
    info.update(metrics(rec))
    return jsonify(info)


def metrics(rec):
    if rec.get("uploaded"):
        return {}
    extra = {}
    key = rec["key"]
    if rec["cohort"] == TISSUE_COHORT["name"] and key in TISSUE["metrics"]:
        extra["tissue"] = TISSUE["metrics"][key]
    rd = next(Path(c["results_dir"]).name for c in COHORTS if c["name"] == rec["cohort"])
    if key in _conch_metrics.get(rd, {}):
        extra["conch"] = _conch_metrics[rd][key]
    return extra


webui.install(app, SLIDES, metrics, access.host)


def conch_slide_labels(rec):
    if not rec.get("h5"):
        raise ValueError("このスライドのパッチ座標 H5 が見つかりません。")
    load_conch(changed_only=True)
    rd = Path(rec["h5"]).parent.name
    d = _conch_npz.get(rd)
    if not d:
        raise ValueError(_conch_errors.get(rd, "CONCH のパッチ分類キャッシュ（NPZ）が見つかりません。"))
    if d["stems"].count(rec["key"]) != 1:
        raise ValueError("NPZ のスライド名に一致する記録がありません。重複とファイル名を確認してください。")
    idx = d["stems"].index(rec["key"])
    counts, labels = d["counts"], d["labels"]
    start = int(counts[:idx].sum())
    return labels[start:start + int(counts[idx])]


def h5_coordinates(rec):
    with h5py.File(ROOT / rec["h5"], "r") as f:
        coords = f["coords"][:]
        size = f["coords"].attrs.get("patch_size_level0", 512)
    if coords.ndim != 2 or coords.shape[1] != 2 or coords.dtype.kind not in "iu":
        raise ValueError("H5 の coords が整数の [x, y] 座標ではありません。")
    return coords, size


def conch_patch_data(rec):
    labels = conch_slide_labels(rec)
    try:
        coords, size = h5_coordinates(rec)
    except (OSError, KeyError) as exc:
        raise ValueError("このスライドの H5 座標を読み込めません。") from exc
    if len(labels) != len(coords):
        raise ValueError("CONCH 分類と H5 の座標数が一致しません。元の H5 とキャッシュの組み合わせを確認してください。")
    return labels, coords, size


def tumor_classes():
    return [i for i, c in enumerate(CONCH["classes"]) if c["id"] in ("LUAD", "LUSC")]


def tumor_patches(rec):
    labels, coords, size = conch_patch_data(rec)
    selected = coords[np.isin(labels, tumor_classes())]
    if not len(selected):
        raise ValueError("LUAD・LUSC の推定腫瘍パッチがありません。")
    return selected, size


_recent = OrderedDict()
_recent_lock = threading.Lock()


@app.post("/api/deep-research")
def api_research():
    if access.host:
        return jsonify(error="文献調査はローカル画面から実行してください。"),403
    body = request.get_json(silent=True)
    if not isinstance(body,dict):
        return jsonify(error="JSON object required"),400
    context = {}
    sid = body.get("sid")
    if sid is not None:
        if type(sid) is not int or sid not in BY_ID:
            return jsonify(error="スライドを選択してください。"),400
        rec = BY_ID[sid]
        token = body.get("analysis_id")
        with _recent_lock:
            result = _recent.get((sid,token)) if isinstance(token,str) else None
        if token and not result:
            return jsonify(error="再解析してください。"),409
        context = _context({**rec,**metrics(rec)},result)
    elif isinstance(body.get("rna"),dict):
        raw = body["rna"]
        context = {key:raw[key] for key in ("source","genes","n","fractions","scenario","prediction") if key in raw}
    try:
        return jsonify(deep_research.investigate(body.get("gene"),body.get("cell"),context,body.get("model")))
    except ValueError as exc:
        return jsonify(error=str(exc)),400


NATIVE = {"docx":["Microsoft Word","WordCraft"],"xlsx":["Microsoft Excel","GridCraft"],
          "csv":["Microsoft Excel","GridCraft"],"pptx":["DeckCraft"],"pdf":["PdfCraft","Preview"]}


def open_native(kind, output, target):
    if (access.host or sys.platform != "darwin" or target not in NATIVE.get(kind,[])
            or request.origin != request.host_url.rstrip("/")):
        return jsonify(error="対応する Mac のローカル環境で実行してください。"),403
    root = Path.home() / "Downloads" / "TITAN"
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile(dir=root,prefix="report-",suffix="."+kind,delete=False) as f:
        f.write(output)
    result = subprocess.run(["/usr/bin/open","-a",target,f.name],capture_output=True)
    if result.returncode:
        return jsonify(error="アプリを開けません。Downloads/TITAN に保存しました。"),422
    return jsonify(saved=Path(f.name).name)


@app.post("/api/knowledge")
def api_knowledge():
    if access.host:
        return jsonify(error="免疫細胞ナレッジベースの検索はローカル版で利用できます。"), 403
    query = request.get_json(silent=True)
    if not isinstance(query, dict):
        return jsonify(error="JSON object required"), 400
    try:
        return jsonify(knowledge.search(query.get("cell"), query.get("query", "")))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.post("/api/slide/<int:sid>/export/<kind>")
@app.post("/api/slide/<int:sid>/analyze")
@app.post("/api/slide/<int:sid>/chat")
def research(sid, kind=None):
    rec = slide_record(sid)
    if rec is None:
        return jsonify(error="スライドが見つかりません。"), 404
    is_synthetic = DEMO and not (rec.get("reference") or rec.get("uploaded"))
    if kind in ("docx", "xlsx", "pptx"):
        request.max_content_length = 262144
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="JSON object required"), 400
    use_colab = data.get("video_backend") == "colab"
    is_chat = request.path.endswith("/chat")
    if use_colab and (access.host or kind != "mp4"
                      or request.origin != request.host_url.rstrip("/")):
        return jsonify(error="Colab 動画はローカル画面から実行してください。"), 403
    if use_colab and data.get("confirm_colab") is not True:
        return jsonify(error="Colab への送信を確認してください。"), 400
    try:
        if access.host:
            if (kind == "zip" or data.get("caption") or data.get("open_in")
                    or "image_roi" in data):
                return jsonify(error="この機能はローカル専用です。"), 403
            if is_chat:
                data["model"] = public_model()
                data["engine"] = "local" if data["model"] and data.get("engine") != "offline" else "offline"
        if kind or is_chat:
            token = data.get("analysis_id")
            result = None
            if token is not None:
                with _recent_lock:
                    result = _recent.get((sid, token)) if isinstance(token, str) else None
                if not result:
                    return jsonify(error="範囲解析の結果が期限切れです。「解除」で範囲解析を外すか、再解析してからお試しください。", code="analysis_expired"), 409
            if kind in ("svg","zip"):
                svg = graphical.diagram({**rec, **metrics(rec)}, result, is_synthetic, data.get("caption") is True)
                output = graphical.package(svg) if kind == "zip" else svg.encode()
                return Response(output, mimetype="application/zip" if kind == "zip" else "image/svg+xml",
                                headers={"Content-Disposition": f'attachment; filename="abstract.{kind}"'})
            if kind:
                exporter = office_export if kind in office_export.FORMATS else exports
                options = {"colab": True} if use_colab else {}
                if kind in ("docx", "xlsx", "pptx"):
                    options["session"] = parse_session(data.get("session"))
                output = exporter.render(kind, {**rec, **metrics(rec)}, result, is_synthetic, **options)
                if data.get("open_in"):
                    return open_native(kind, output, data["open_in"])
                return Response(output, mimetype=exporter.FORMATS[kind], headers={
                    "Content-Disposition": f'attachment; filename="titan-report.{kind}"'})
            image_url = None
            if "image_roi" in data:
                if not rec["has_image"] or data.get("engine") == "offline":
                    raise ValueError("画像付き質問には WSI とローカル視覚モデルが必要です。")
                slide = get_slide(sid)
                regions, _ = select_regions(slide.dimensions, data["image_roi"], None)
                x, y, w, h = regions[0]
                crop = slide.read_region((x, y), 0, (w, h)).convert("RGB")
                crop.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                crop.save(buf, "JPEG", quality=92)
                image_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            if access.host and data["engine"] == "local":
                if not _public_generation.acquire(blocking=False):
                    return jsonify(error="ローカル LLM が回答を作成中です。少し待ってから再度お試しください。"), 429
                try:
                    return jsonify(respond({**rec, **metrics(rec)}, data, result))
                finally:
                    _public_generation.release()
            reply = respond({**rec, **metrics(rec)}, data, result, image_url)
            if access.host and not data["model"]:
                reply["warning"] = "公開サーバーに Ollama モデルが設定されていないため、定型回答を表示します。"
            return jsonify(reply)

        if not rec["has_image"]:
            raise ValueError("画像がありません。解析には元の WSI が必要です。")
        if data.get("mode") == "tumor" and "roi" not in data:
            result = analyze(get_slide(sid), tumor_patches=tumor_patches(rec), calibration=data.get("mpp"))
        elif data.get("mode", "roi") == "roi" and data.get("roi") is not None:
            result = analyze(get_slide(sid), roi=data["roi"], calibration=data.get("mpp"),
                             sample_large=data.get("sample_large") is True)
        else:
            raise ValueError("矩形か推定腫瘍パッチを選択してください。")
        if rec.get("reference"):
            tile = REFERENCES[rec["key"]][0]
            result["reference_counts"] = samples.counts(tile, result["regions"][0])
            if result["regions"][0] == tile["roi"]:
                result["summary"] = result["summary"].replace("手動指定範囲", "参照 ROI", 1)
            result["summary"] += " 面積と密度は 0.25 µm/px と仮定した参考値です。"
        if not rec.get("uploaded"):
            cohort = next(c for c in COHORTS if c["name"] == rec["cohort"])
            markers = ROOT / cohort["results_dir"] / "markers" / (rec["key"] + ".csv")
            try:
                result["markers"] = knowledge.region_markers(markers, result["regions"], is_synthetic)
            except ValueError as exc:
                result["marker_error"] = str(exc)
        token = secrets.token_urlsafe(24)
        with _recent_lock:
            _recent[sid, token] = {k:v for k,v in result.items() if k != "points"}
            if len(_recent) > 128:
                _recent.popitem(last=False)
        return jsonify(**result, analysis_id=token)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except (OSError, KeyError, openslide.OpenSlideError):
        return jsonify(error="画像または解析ファイルを読み込めません。"), 422


@app.get("/api/slide/<int:sid>/patches")
def api_patches(sid: int):
    """h5 のパッチ座標 +色を返す. mode=pca (デフォルト) or mode=cluster (組織クラスタ)."""
    rec = slide_record(sid)
    if rec is None:
        abort(404)
    if not rec["has_h5"]:
        return jsonify({"coords": [], "colors": [], "patch_size": 0})

    mode = request.args.get("mode", "pca")
    if mode == "conch":
        try:
            labels, coords, size = conch_patch_data(rec)
        except ValueError as exc:
            return jsonify(coords=[], colors=[], patch_size=0, note=str(exc))
        palette = np.asarray([c["color"] for c in CONCH["classes"]], dtype=np.uint8)
        return jsonify(coords=coords.tolist(), colors=palette[labels].tolist(), patch_size=int(size),
                       counts=np.bincount(labels.astype(np.intp), minlength=len(palette)).tolist())

    h5p = ROOT / rec["h5"]
    tag = hashlib.md5(f"{h5p}:{h5p.stat().st_mtime_ns}".encode()).hexdigest()
    npz = CACHE / f"{tag}.npz"
    if npz.exists():
        z = np.load(npz)
        coords, colors, psize = z["coords"], z["colors"], int(z["psize"])
    else:
        with h5py.File(h5p, "r") as f:
            coords = f["coords"][:].astype(np.int64)
            psize = int(f["coords"].attrs.get("patch_size_level0", 512))
            feats = np.asarray(f["features"][:], dtype=np.float32) if "features" in f else None
        colors = _pca_colors(feats) if feats is not None else np.full((len(coords), 3), 128, dtype=np.uint8)
        CACHE.mkdir(exist_ok=True)
        np.savez_compressed(npz, coords=coords, colors=colors, psize=psize)

    if mode == "cluster":
        tc = CACHE / "tissue_clusters.npz"
        if not tc.exists() or rec["cohort"] != TISSUE_COHORT["name"]:
            return jsonify({"coords": [], "colors": [], "patch_size": 0,
                            "note": "tissue_analysis が未実行です"})
        z = np.load(tc)
        stems = [str(s) for s in z["stems"]]
        if rec["key"] not in stems:
            return jsonify({"coords": [], "colors": [], "patch_size": 0,
                            "note": "このスライドは組織クラスタ解析の対象外です"})
        i = stems.index(rec["key"])
        ids = z["labels"][int(z["counts"][:i].sum()): int(z["counts"][:i + 1].sum())]
        palette = np.array([c["color"] for c in TISSUE["clusters"]], dtype=np.uint8)
        if len(ids) != len(coords):
            return jsonify({"coords": [], "colors": [], "patch_size": 0,
                            "note": "組織クラスタ解析は 別のデータ の patch 構成で実行済みのため、このビューワ行では色分けできません"})
        colors = palette[ids]
    return jsonify(
        {
            "patch_size": psize,
            "coords": coords.tolist(),
            "colors": colors.tolist(),
        }
    )


@app.get("/api/tissue")
def api_tissue():
    return jsonify(TISSUE)


@app.get("/api/conch")
def api_conch():
    load_conch(changed_only=True)
    return jsonify(CONCH)


def _pca_colors(feats: np.ndarray) -> np.ndarray:
    """768次元特徴量を PCA(2成分) で 'hot'  colormap 風 RGB に."""
    if min(feats.shape) < 2:
        return np.full((len(feats), 3), 128, dtype=np.uint8)
    f = feats - feats.mean(axis=0, keepdims=True)
    try:
        _, _, vt = np.linalg.svd(f, full_matrices=False)
        p = f @ vt[:2].T
    except np.linalg.LinAlgError:
        p = np.zeros((len(f), 2), dtype=np.float32)
    ang = np.arctan2(p[:, 1], p[:, 0])
    r = (p[:, 0] ** 2 + p[:, 1] ** 2) ** 0.5
    t = 0.5 * (ang / math.pi + 1.0) * 0.85 + 0.15 * (
        r.argsort().argsort() / max(len(r) - 1, 1)
    )
    t = np.clip(t, 0, 1)
    hot = np.stack(
        [
            np.clip(3 * t, 0, 1),
            np.clip(3 * t - 1, 0, 1),
            np.clip(3 * t - 2, 0, 1),
        ],
        axis=1,
    )
    return (hot * 255).astype(np.uint8)


@app.get("/slide/<int:sid>/tiles/<int:level>/<int:x>_<int:y>.png")
def tile(sid: int, level: int, x: int, y: int):
    s = get_slide(sid)
    w0, h0 = s.dimensions
    if level > 32:
        abort(404)
    f = 2**level
    if f > max(w0, h0) * 2 or x < 0 or y < 0:
        abort(404)
    ox, oy = x * TILE * f, y * TILE * f
    if ox >= w0 or oy >= h0:
        abort(404)
    tw = min(TILE, math.ceil((w0 - ox) / f))
    th = min(TILE, math.ceil((h0 - oy) / f))
    try:
        if f <= THUMB_FACTOR or sid not in BY_ID:
            L = s.get_best_level_for_downsample(f)
            # read_region: location/size は level0 座標系。出力を (tw,th) に縮小
            scale = f / s.level_downsamples[L]
            read_w, read_h = round(tw * scale), round(th * scale)
            if sid not in BY_ID:
                read_w = max(1, min(read_w, math.ceil((w0 - ox) / s.level_downsamples[L])))
                read_h = max(1, min(read_h, math.ceil((h0 - oy) / s.level_downsamples[L])))
                if read_w * read_h > 26_000_000:
                    abort(422, "large uploaded WSI requires a coarse image pyramid")
            img = s.read_region((ox, oy), L, (read_w, read_h)).convert("RGB")
            if f > 1:
                img = img.resize((tw, th), Image.BILINEAR)
        else:
            base = get_thumb(sid)
            sf = f // THUMB_FACTOR
            tx, ty = x * TILE * sf, y * TILE * sf
            box = (
                min(tx, base.width),
                min(ty, base.height),
                min(base.width, tx + tw * sf),
                min(base.height, ty + th * sf),
            )
            if box[2] <= box[0] or box[3] <= box[1]:
                abort(404)
            img = base.crop(box).resize((tw, th), Image.BILINEAR)
    except openslide.OpenSlideError:
        app.logger.exception("tile error")
        abort(500)
    buf = io.BytesIO()
    if (slide_record(sid) or {}).get("reference"):
        img.save(buf, format="PNG")
        return Response(buf.getvalue(), mimetype="image/png")
    img.save(buf, format="JPEG", quality=88)
    return Response(buf.getvalue(), mimetype="image/jpeg")


@app.get("/api/report/<cohort>")
def api_report(cohort: str):
    for c in COHORTS:
        if c["name"] == cohort:
            rp = ROOT / c["results_dir"] / "report.html"
            if rp.exists():
                return send_from_directory(rp.parent, rp.name)
    abort(404)


@app.get("/reports/<path:name>")
def download_report(name: str):
    """reports/ の生成レポートをダウンロード (単一 HTML など)."""
    base = ROOT / "reports"
    rp = (base / name).resolve()
    if base.resolve() not in rp.parents or not rp.is_file():
        abort(404)
    return send_from_directory(rp.parent, rp.name, as_attachment=True)


if __name__ == "__main__":
    n_img = sum(1 for s in SLIDES if s["has_image"])
    n_res = sum(1 for s in SLIDES if s["has_h5"])
    print(f"slides: {len(SLIDES)}  (image: {n_img}, h5: {n_res})")
    if not (STATIC / "index.html").exists():
        raise SystemExit("Build UI first: npm ci && npm run build")
    from waitress import serve
    feedback.start_telegram_worker()
    port = int(os.getenv("TITAN_PORT", "8700"))
    bind = "0.0.0.0" if os.getenv("TITAN_CONTAINER") == "1" else "127.0.0.1"
    print(f"http://{bind}:{port}", flush=True)
    serve(app, host=bind, port=port, threads=8, max_request_body_size=max(1024**3, temporary_images.max_bytes))
