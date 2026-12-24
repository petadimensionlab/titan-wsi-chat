"""Exploratory H&E morphology screen. No cell typing or diagnostic thresholds."""
from __future__ import annotations

from numbers import Integral

import numpy as np
from scipy import ndimage


MAX_PIXELS = 4_194_304
MAX_PATCHES = 32


def _integer(n):
    return isinstance(n, Integral) and not isinstance(n, bool)


def select_regions(dimensions, roi, tumor_patches, *, sample_large=False):
    width, height = dimensions
    if (roi is None) == (tumor_patches is None):
        raise ValueError("矩形または腫瘍パッチを一方だけ指定してください。")
    if roi is not None:
        if not isinstance(roi, (list, tuple)) or len(roi) != 4 or not all(map(_integer, roi)):
            raise ValueError("矩形は整数 [x, y, 幅, 高さ] で指定してください。")
        x, y, w, h = map(int, roi)
        if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
            raise ValueError("矩形全体が画像内に収まるように指定してください。")
        if max(w, h) > 4096 or w * h > MAX_PIXELS:
            if sample_large:
                tile_w, tile_h = min(w, 512), min(h, 512)
                nx, ny = min(4, w // tile_w), min(4, h // tile_h)
                return [[x + (2*i+1)*w//(2*nx) - tile_w//2,
                         y + (2*j+1)*h//(2*ny) - tile_h//2, tile_w, tile_h]
                        for j in range(ny) for i in range(nx)], None
            raise ValueError("領域を縮小してください。各辺 4096 px 以下、面積 4,194,304 px 以下です。")
        return [[x, y, w, h]], None

    if not isinstance(tumor_patches, (tuple, list)) or len(tumor_patches) != 2:
        raise ValueError("腫瘍パッチの座標とサイズが必要です。")
    coords, size = tumor_patches
    coords = np.asarray(coords)
    if (coords.ndim != 2 or coords.shape[1] != 2 or not len(coords)
            or coords.dtype.kind not in "iu"):
        raise ValueError("腫瘍パッチの整数座標がありません。")
    if not _integer(size) or not 1 <= size <= 2048:
        raise ValueError("腫瘍パッチの一辺は 1〜2048 px に対応しています。")
    size = int(size)
    n = min(MAX_PATCHES, MAX_PIXELS // (size * size), len(coords))
    regions = []
    # Midpoint of each equal-length bin in the original patch order.
    for i in range(n):
        x, y = map(int, coords[(2 * i + 1) * len(coords) // (2 * n)])
        if x < 0 or y < 0 or x + size > width or y + size > height:
            continue
        if any(abs(x - a) < size and abs(y - b) < size for a, b, _, _ in regions):
            continue
        regions.append([x, y, size, size])
    if not regions:
        raise ValueError("抽出した腫瘍パッチが画像外です。手動で矩形を指定してください。")
    return regions, len(coords)


def _candidates(image, mx, my):
    # Fixed stain-dependent RGB heuristic. Exclude transparent and neutral pixels.
    rgba = np.asarray(image.convert("RGBA"))
    r, g, b, alpha = rgba.transpose(2, 0, 1)
    mask = (alpha == 255) & (g < 115) & (r < 155) & (b > g + 25.0) & (b > r + 5.0)
    labels, _ = ndimage.label(ndimage.binary_opening(mask))
    counts = np.bincount(labels.ravel())
    for k, bounds in enumerate(ndimage.find_objects(labels), 1):
        if not 12 <= counts[k] * mx * my <= 80:
            continue
        sy, sx = bounds
        # Truncated components can look deceptively compact.
        if sx.start == 0 or sy.start == 0 or sx.stop == image.width or sy.stop == image.height:
            continue
        w, h = sx.stop - sx.start, sy.stop - sy.start
        if counts[k] < 0.55 * w * h or not 0.65 <= w * mx / (h * my) <= 1 / 0.65:
            continue
        ys, xs = np.nonzero(labels[bounds] == k)
        yield sx.start + int(round(xs.mean())), sy.start + int(round(ys.mean()))


def pixel_sizes(properties):
    result = []
    for axis in "xy":
        try:
            value = float(properties.get("openslide.mpp-" + axis))
        except (ValueError, TypeError, OverflowError):
            value = None
        result.append(value if value is not None and 0.1 <= value <= 1 else None)
    return result


def analyze(slide, roi=None, tumor_patches=None, *, calibration=None, sample_large=False):
    """Screen a level-0 rectangle or tumor patches with physical calibration."""
    regions, total = select_regions(slide.dimensions, roi, tumor_patches, sample_large=sample_large)
    sizes = pixel_sizes(slide.properties)
    if calibration is not None:
        if (not isinstance(calibration, list) or len(calibration) != 2 or
                any(type(value) not in (int, float) or not 0.1 <= value <= 1 for value in calibration)):
            raise ValueError("X・Y の画素サイズを 0.1〜1.0 µm/px の範囲で入力してください。")
    used_calibration = None in sizes and calibration is not None
    if used_calibration:
        sizes = [known if known is not None else supplied for known, supplied in zip(sizes, calibration)]
    if None in sizes:
        raise ValueError("解析には X・Y 両方向の画素サイズ（0.1〜1.0 µm/px）が必要です。画像の校正値をご確認ください。")
    mx, my = sizes

    points = []
    pixels = 0
    for x, y, w, h in regions:
        image = slide.read_region((x, y), 0, (w, h))
        points.extend([x + dx, y + dy] for dx, dy in _candidates(image, mx, my))
        pixels += w * h
    area = pixels * mx * my / 1_000_000
    density = len(points) / area
    sampled_roi = roi is not None and sum(w * h for _, _, w, h in regions) < roi[2] * roi[3]
    sampled = sampled_roi or (total is not None and len(regions) < total)
    scope = "手動指定範囲"
    if sampled_roi:
        scope = f"指定範囲から抽出した {len(regions)} 区画"
    if total is not None:
        scope = f"推定腫瘍パッチ {total} 枚中 {len(regions)} 枚"
        if sampled:
            scope += "（一部抽出）"
    summary = (
        f"{scope}で小型濃染円形核の候補 {len(points):,} 個。"
        f"背景を含む解析面積 {area:.4g} mm²、密度 {density:,.1f} 個/mm²。"
        "染色や領域の境界により過検出・見落としがあります。免疫細胞の同定や浸潤の判定はできません。"
    )
    if sampled_roi:
        summary += " 候補数と密度は抽出した区画の集計で、選択範囲全体の値ではありません。"
    if used_calibration:
        summary += " 不足していた画素サイズには入力した校正値を使用しました。"
    return dict(mode="roi" if total is None else "tumor", points=points, count=len(points),
                area_mm2=area, density=density, summary=summary, mpp=[mx, my],
                regions=regions, total_patches=total, sampled=sampled, sampled_roi=sampled_roi,
                roi=roi)
