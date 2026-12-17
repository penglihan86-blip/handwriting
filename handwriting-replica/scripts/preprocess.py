#!/usr/bin/env python3
"""Stage 1: read-only intake, ink isolation, alpha extraction, line discovery.

The source photographs are never rewritten.  Thresholds are estimated from
each photograph's own paper/ink intensity distribution (Otsu on max(R,G,B),
which suppresses red ruled lines and red printed logos).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks

from common import PROFILES, profile_dir, read_json, sha256_file, utc_now, write_json


def imread(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    im = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if im is None:
        raise ValueError(f"Cannot decode image: {path}")
    return im


def measure_ink(im_bgr: np.ndarray) -> dict[str, Any]:
    """Build a colour-neutral pen alpha map from a cropped RGB/BGR array."""
    v = im_bgr.max(axis=2).astype(np.float32)  # red lines stay bright in max channel
    v8 = np.clip(v, 0, 255).astype(np.uint8)
    otsu, _ = cv2.threshold(v8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    t_hi = float(min(215, int(otsu) + 62))
    t_lo = float(max(0, int(round(float(otsu) * 0.64))))
    alpha = np.clip((t_hi - v) / max(1.0, t_hi - t_lo), 0.0, 1.0).astype(np.float32)
    return {
        "v": v,
        "alpha": alpha,
        "otsu_v": int(otsu),
        "t_lo": t_lo,
        "t_hi": t_hi,
    }


def clean_components(alpha: np.ndarray, v: np.ndarray, otsu: int, min_area: int) -> tuple[np.ndarray, dict[str, Any]]:
    """Remove scanner noise and faint printed rules while retaining pen edges."""
    # Core ink pixels are used for connected-component selection.  Using the
    # un-cleaned threshold here rather than the Otsu mask keeps thin strokes.
    core = (v < float(otsu + 4)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(core, 8)
    keep = np.zeros(n, dtype=bool)
    if n > 1:
        keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_area
    # Keep the anti-aliased fringe attached to retained core strokes.
    keep_u8 = keep[labels].astype(np.uint8)
    keep_u8 = cv2.dilate(keep_u8, np.ones((5, 5), np.uint8), iterations=1)
    alpha_clean = alpha * keep_u8.astype(np.float32)
    # The paper's faint dotted/red guide lines sit in the low-alpha tail after
    # red suppression.  Cutting that tail removes them without harming the
    # dark pen core; a glyph's anti-aliased edge remains well above this floor.
    alpha_clean[alpha_clean < 0.35] = 0.0
    comps = stats[1:, cv2.CC_STAT_AREA] if n > 1 else np.array([], dtype=int)
    return alpha_clean, {
        "components_total": int(max(0, n - 1)),
        "components_kept": int(keep.sum()),
        "min_area_px": int(min_area),
        "dropped_smallest_px": int(comps.min()) if comps.size else None,
        "retained_area_px": int(np.count_nonzero(alpha_clean > 0.45)),
    }


def remove_fitted_rule_lines(
    alpha: np.ndarray, v: np.ndarray, otsu: int, t_hi: float
) -> tuple[np.ndarray, dict[str, Any]]:
    """Fit long, almost-horizontal paper rules and erase only their light ink.

    Pen pixels are protected twice: (1) the line candidate uses the medium-gray
    intensity band rather than the dark pen core, and (2) the removal mask
    excludes a 1px dilation of the dark pen core, so a character's crossing,
    bottom horizontal stroke (底横), fraction bar, and equal-sign strokes are
    never erased by the rule fit.  Printed rules are weak ink while this
    writer's pen is much darker; this is measured per image (Otsu).
    """
    import math

    h, w = alpha.shape
    if w < 200 or h < 100:
        return alpha, {"rules": [], "removed_px": 0}
    # Medium-gray horizontal runs. Kernel scales with page width (about 1/40).
    k = max(25, min(95, int(round(w * 0.026))))
    medium = ((v > otsu * 0.66) & (v < min(235.0, t_hi + 20)) & (alpha > 0.12)).astype(np.uint8)
    opened = cv2.morphologyEx(medium, cv2.MORPH_OPEN, np.ones((1, k), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(opened, 8)
    segments: list[tuple[float, float, float, float, int]] = []
    for i in range(1, n):
        x, y, ww, hh, area = [int(z) for z in stats[i]]
        if ww >= max(k, int(w * 0.035)) and hh <= max(10, int(h * 0.006)) and ww / max(1, hh) >= 5:
            ym = y + hh / 2.0
            segments.append((x, x + ww, ym, ww, area))
    # Cluster segments by extrapolated y at page centre; guide lines can bend
    # by several pixels across a photographed page, so allow ~12px tolerance.
    clusters: list[dict[str, Any]] = []
    for x0, x1, ym, ww, area in sorted(segments, key=lambda z: z[2]):
        xm = (x0 + x1) / 2.0
        placed = False
        for c in clusters:
            # compare at this segment's midpoint using current linear estimate
            a, b = c["a"], c["b"]
            if abs(ym - (a * xm + b)) <= 16:
                c["segments"].append((x0, x1, ym, ww, area))
                placed = True
                break
        if not placed:
            clusters.append({"a": 0.0, "b": ym, "segments": [(x0, x1, ym, ww, area)]})
    rules: list[dict[str, Any]] = []
    remove = np.zeros((h, w), dtype=np.uint8)
    for c in clusters:
        segs = c["segments"]
        if sum(s[3] for s in segs) < w * 0.18:
            continue
        # Sample line mask from opened pixels near the cluster; this follows
        # slight curvature better than a hard global line equation.
        sub = np.zeros((h, w), dtype=np.uint8)
        for x0, x1, ym, ww, area in segs:
            # Only this segment's own bounding band; OR-ing whole columns
            # would mix other rules at the same x into the polynomial fit.
            yh = int(max(2, area // max(1, ww) + 2))
            ya = max(0, int(round(ym)) - yh - 4)
            yb = min(h, int(round(ym)) + yh + 5)
            sub[ya:yb, x0:x1] |= (opened[ya:yb, x0:x1] > 0).astype(np.uint8)
        yy, xx = np.where(sub > 0)
        if xx.size < w * 0.12:
            continue
        # robust quadratic y(x), clipped to horizontal-ish bends
        try:
            coef = np.polyfit(xx.astype(np.float64), yy.astype(np.float64), 2)
        except Exception:
            continue
        # reject curved strokes: fitted line must stay close to horizontal
        if abs(coef[0]) * w > 18 or abs(coef[1]) > 0.10:
            continue
        xs = np.arange(w, dtype=np.float64)
        yfit = np.polyval(coef, xs)
        # Build 7px band around fitted curve, excluding only pixels belonging
        # to a printed weak horizontal fragment.
        band = np.zeros((h, w), dtype=np.uint8)
        for x in range(w):
            yc = int(round(float(yfit[x])))
            if 0 <= yc < h:
                band[max(0, yc - 3) : min(h, yc + 4), x] = 1
        weak_horizontal = band.astype(bool) & (opened > 0)
        if weak_horizontal.sum() < w * 0.08:
            continue
        remove[band > 0] = 1
        rules.append(
            {
                "y_at_left": round(float(np.polyval(coef, 0)), 2),
                "y_at_centre": round(float(np.polyval(coef, w / 2.0)), 2),
                "y_at_right": round(float(np.polyval(coef, w - 1)), 2),
                "coverage_px": int(weak_horizontal.sum()),
                "width_fraction": round(float(np.unique(xx).size) / w, 3),
            }
        )
    if not np.any(remove):
        return alpha, {"rules": [], "removed_px": 0}
    # Protect dark pen core and 1px surroundings: intersections, bottom bars,
    # fraction bars, equal-sign strokes and punctuation stay intact.
    # Otsu sits between real pen and faint bleed/rules on these photographed
    # pages; the old +2 threshold protected the rules themselves. Use a
    # calibrated dark-core fraction and retain a 1px antialias halo.
    core = (v < float(min(otsu * 0.78, 112.0))).astype(np.uint8)
    protected = cv2.dilate(core, np.ones((3, 3), np.uint8), iterations=1) > 0
    # Use the full fitted band, not only the morphologically opened subset:
    # dashed/gapped print remnants are the same rule line but may not pass
    # the open filter in every column.
    actual = (remove > 0) & (~protected)
    out = alpha.copy()
    out[actual] = 0.0
    return out, {"rules": rules, "removed_px": int(actual.sum()), "protected_rule_px": int((remove > 0).sum() - actual.sum())}


def detect_lines(alpha: np.ndarray, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    h, w = alpha.shape
    binary = (alpha > 0.45).astype(np.float32)
    row = binary.sum(axis=1)
    ex = cfg["extraction"]
    sigma = max(3.0, w * float(ex["line_peak_sigma_ratio"]))
    distance = max(40, int(round(w * float(ex["line_peak_distance_ratio"]))))
    smooth = gaussian_filter1d(row, sigma)
    peaks, props = find_peaks(smooth, distance=distance, prominence=float(ex["line_peak_prominence"]))
    bands: list[dict[str, Any]] = []
    for i, p in enumerate(peaks):
        lo = 0 if i == 0 else int((int(peaks[i - 1]) + int(p)) // 2)
        hi = h if i + 1 == len(peaks) else int((int(p) + int(peaks[i + 1])) // 2)
        # Tight vertical ink extent inside the band; useful for diagnostics.
        ys = np.where(binary[lo:hi].sum(axis=1) > 0)[0]
        bands.append(
            {
                "index": i + 1,
                "peak_y": int(p),
                "y0": int(lo),
                "y1": int(hi),
                "ink_y0": int(lo + ys.min()) if ys.size else None,
                "ink_y1": int(lo + ys.max() + 1) if ys.size else None,
                "prominence": round(float(props["prominences"][i]), 2),
            }
        )
    return bands


def extract_sample(root: Path, profile: str, sample: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    pdir = profile_dir(profile)
    raw = pdir / sample["raw"]
    if not raw.exists():
        raise FileNotFoundError(raw)
    digest = sha256_file(raw)
    im = imread(raw)
    h, w = im.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in sample["roi"]]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    crop = im[y0:y1, x0:x1]
    m = measure_ink(crop)
    ex = cfg["extraction"]
    min_area = max(
        int(ex["minimum_component_area_floor"]),
        int(round(crop.shape[0] * crop.shape[1] * float(ex["minimum_component_area_ratio"]))),
    )
    alpha, comp_stats = clean_components(m["alpha"], m["v"], m["otsu_v"], min_area)
    alpha, rule_stats = remove_fitted_rule_lines(alpha, m["v"], m["otsu_v"], m["t_hi"])
    bands = detect_lines(alpha, cfg)
    # Colour of the actual pen pixels (dark retained pixels), reported as sRGB.
    strong = alpha > 0.82
    rgb = crop[:, :, ::-1]
    if np.any(strong):
        ink_rgb = np.median(rgb[strong], axis=0)
    else:
        ink_rgb = np.array([30, 30, 30], dtype=float)
    paper = alpha < 0.02
    if np.any(paper):
        paper_rgb = np.median(rgb[paper], axis=0)
    else:
        paper_rgb = np.array([245, 245, 240], dtype=float)

    out = pdir / "processed"
    out.mkdir(parents=True, exist_ok=True)
    alpha_u8 = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    ink_rgb_arr = np.broadcast_to(ink_rgb.reshape(1, 1, 3), (*alpha.shape, 3)).astype(np.uint8)
    rgba = np.dstack([ink_rgb_arr, alpha_u8])  # RGB + A
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    if not ok:
        raise RuntimeError("PNG encode failed")
    buf.tofile(str(out / f"{sample['id']}.ink.png"))
    cv2.imencode(".png", alpha_u8)[1].tofile(str(out / f"{sample['id']}.alpha.png"))
    # A white-paper diagnostic preview (not used as a glyph source).
    comp = (np.full(crop.shape[:2] + (3,), 250.0, dtype=np.float32) * (1 - alpha[..., None]) +
            ink_rgb.reshape(1, 1, 3) * alpha[..., None]).clip(0, 255).astype(np.uint8)
    cv2.imencode(".jpg", cv2.cvtColor(comp, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 93])[1].tofile(
        str(out / f"{sample['id']}.clean.jpg")
    )
    name_alpha_offset = None
    if sample.get("name_regions"):
        # Names frequently sit outside the body ROI (school form margins), so
        # isolate them from the original photograph with the same calibrated
        # ink measure and store a separate small alpha canvas.
        pts = [
            p
            for region in sample["name_regions"]
            for item in region["chars"]
            for p in item["box"]
        ]
        nx0 = max(0, int(min(p[0] for p in pts)) - 5)
        ny0 = max(0, int(min(p[1] for p in pts)) - 5)
        nx1 = min(w, int(max(p[0] for p in pts)) + 6)
        ny1 = min(h, int(max(p[1] for p in pts)) + 6)
        ncrop = im[ny0:ny1, nx0:nx1]
        nm = measure_ink(ncrop)
        nmin = max(4, int(round(ncrop.shape[0] * ncrop.shape[1] * float(ex["minimum_component_area_ratio"]))))
        nalpha, _ = clean_components(nm["alpha"], nm["v"], nm["otsu_v"], nmin)
        cv2.imencode(".png", np.clip(nalpha * 255.0, 0, 255).astype(np.uint8))[1].tofile(
            str(out / f"{sample['id']}.names.alpha.png")
        )
        name_alpha_offset = [nx0, ny0]
    lines = {
        "source": sample["id"],
        "roi": [x0, y0, x1, y1],
        "alpha_size": [int(alpha.shape[1]), int(alpha.shape[0])],
        "line_pitch_px": float(np.median(np.diff([b["peak_y"] for b in bands]))) if len(bands) > 1 else None,
        "bands": bands,
    }
    write_json(out / f"{sample['id']}.lines.json", lines)
    info = {
        "id": sample["id"],
        "original_name": sample.get("original_name"),
        "raw_path": sample["raw"],
        "sha256": digest,
        "raw_bytes": raw.stat().st_size,
        "dimensions": [int(w), int(h)],
        "roi": [x0, y0, x1, y1],
        "kind": sample.get("kind"),
        "ink_rgb": [round(float(v), 1) for v in ink_rgb],
        "paper_rgb": [round(float(v), 1) for v in paper_rgb],
        "otsu_v": m["otsu_v"],
        "alpha_t_lo": float(m["t_lo"]),
        "alpha_t_hi": float(m["t_hi"]),
        "component_filter": comp_stats,
        "fitted_rule_lines": rule_stats,
        "line_count_projection": len(bands),
        "line_pitch_px": round(float(lines["line_pitch_px"]), 2) if lines["line_pitch_px"] else None,
        "name_alpha_offset": name_alpha_offset,
    }
    return info


def run_extract(profile: str = "peng", force: bool = False) -> dict[str, Any]:
    pdir = profile_dir(profile)
    cfg = read_json(pdir / "config.json")
    if not cfg:
        raise FileNotFoundError(pdir / "config.json")
    results = []
    for sample in cfg["samples"]:
        raw = pdir / sample["raw"]
        alpha_file = pdir / "processed" / f"{sample['id']}.alpha.png"
        if alpha_file.exists() and not force:
            # Still report the current raw hash and geometry.
            old = read_json(pdir / "processed" / "preprocess_summary.json", {})
            found = next((x for x in old.get("samples", []) if x["id"] == sample["id"]), None)
            if found:
                info = found
            else:
                info = extract_sample(Path.cwd(), profile, sample, cfg)
        else:
            info = extract_sample(Path.cwd(), profile, sample, cfg)
        # Read-only guard: preserve bytes and the read-only attribute when present.
        if sha256_file(raw) != info["sha256"]:
            raise RuntimeError(f"Raw sample changed unexpectedly: {raw}")
        results.append(info)
    summary = {
        "profile_id": profile,
        "pipeline_stage": "preprocess",
        "generated_at": utc_now(),
        "raw_policy": cfg["raw_policy"],
        "samples": results,
        "totals": {
            "samples": len(results),
            "ink_pixels_retained": sum(x["component_filter"]["retained_area_px"] for x in results),
            "projection_lines": sum(x["line_count_projection"] for x in results),
        },
    }
    write_json(pdir / "processed" / "preprocess_summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract clean ink alpha and line bands from real handwriting.")
    ap.add_argument("--profile", default="peng")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    summary = run_extract(args.profile, args.force)
    print(json.dumps(summary["totals"], ensure_ascii=False, indent=2))
    for s in summary["samples"]:
        print(
            f"{s['id']}: {s['dimensions'][0]}x{s['dimensions'][1]} | lines~{s['line_count_projection']} | "
            f"pitch={s['line_pitch_px']}px | Otsu={s['otsu_v']} | ink={s['ink_rgb']} | kept px={s['component_filter']['retained_area_px']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
