#!/usr/bin/env python3
"""Stage 3: glyph quality self-checks, stroke/structure features, calibration."""
from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from skimage.morphology import skeletonize

from common import is_han, profile_dir, read_json, utc_now, write_json


def _rgba_white(path: Path, pad: int = 10) -> np.ndarray:
    im = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if im is None or im.ndim != 3 or im.shape[2] != 4:
        raise ValueError(f"Expected RGBA glyph: {path}")
    a = im[:, :, 3:4].astype(np.float32) / 255.0
    rgb = im[:, :, :3][:, :, ::-1].astype(np.float32)
    c = np.full((im.shape[0] + 2 * pad, im.shape[1] + 2 * pad, 3), 248.0, dtype=np.float32)
    c[pad : pad + im.shape[0], pad : pad + im.shape[1]] = 248.0 * (1 - a) + rgb * a
    return np.clip(c, 0, 255).astype(np.uint8)


def verify_variants(profile: str = "peng", force: bool = False) -> dict[str, Any]:
    """Run recognizer-only OCR on each candidate crop.

    This is an independent self-check of the cut-out and its OCR-derived label.
    A character is eligible for real-glyph reuse only when the single-glyph
    recognizer returns exactly that character with high confidence.  This is
    deliberately conservative; rejected crops remain in the audit trail.
    """
    pdir = profile_dir(profile)
    meta_path = pdir / "characters" / "metadata.json"
    meta = read_json(meta_path)
    variants = meta["variants"]
    pending = [v for v in variants if force or "selfcheck_text" not in v]
    if pending:
        from rapidocr import RapidOCR
        from rapidocr.utils.typings import ModelType, OCRVersion

        engine = RapidOCR(
            params={
                "Global.use_det": False,
                "Global.use_cls": False,
                "Global.use_rec": True,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.SERVER,
            }
        )
        t0 = time.time()
        for n, v in enumerate(pending, 1):
            try:
                r = engine(_rgba_white(pdir / v["png"]))
                txt = (r.txts or [""])[0] if r.txts else ""
                sc = float(r.scores[0]) if r.scores else 0.0
            except Exception as exc:  # pragma: no cover - external model edge case
                txt, sc = "", 0.0
                v["selfcheck_error"] = str(exc)[:200]
            v["selfcheck_text"] = txt
            v["selfcheck_score"] = round(sc, 4)
            if n % 250 == 0:
                print(f"  self-check {n}/{len(pending)} ({time.time()-t0:.1f}s)", flush=True)
        print(f"  self-check finished {len(pending)} crops in {time.time()-t0:.1f}s", flush=True)
    for v in variants:
        ch = v["ch"]
        match = (v.get("selfcheck_text", "").strip() == ch)
        if is_han(ch) or ch.isalnum():
            v["accepted_for_reuse"] = bool(
                (match and float(v.get("selfcheck_score", 0)) >= 0.80)
                or v.get("label_status") == "name_verified"
            )
        else:
            v["accepted_for_reuse"] = False
    meta["quality_check"] = {
        "method": "recognizer-only PP-OCRv5-Server on each isolated RGBA on white",
        "rule": "exact returned label and score >= 0.80 (Han/alnum); manually verified names exempt",
        "accepted": sum(bool(v["accepted_for_reuse"]) for v in variants),
        "rejected": sum(not bool(v["accepted_for_reuse"]) for v in variants),
        "engine": "RapidOCR 3.10.1 / PP-OCRv5-Server",
    }
    meta["counts"]["accepted_for_reuse"] = meta["quality_check"]["accepted"]
    meta["counts"]["accepted_unique"] = len({v["ch"] for v in variants if v["accepted_for_reuse"]})
    write_json(meta_path, meta)
    return meta["quality_check"]


def glyph_features(path: Path) -> dict[str, Any] | None:
    im = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if im is None or im.ndim != 3 or im.shape[2] != 4:
        return None
    a = im[:, :, 3].astype(np.float32) / 255.0
    h, w = a.shape
    if h < 6 or w < 2:
        return None
    binary = a > 0.45
    area = int(binary.sum())
    if area < 6:
        return None
    skel = skeletonize(binary)
    n_sk = int(skel.sum())
    if n_sk < 2:
        return None
    dt = cv2.distanceTransform(binary.astype(np.uint8), cv2.DIST_L2, 5)
    widths = 2.0 * dt[skel]
    nb = cv2.filter2D(skel.astype(np.uint8), cv2.CV_16S, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT)
    endpoints = int(np.count_nonzero(skel & (nb == 2)))
    junctions = int(np.count_nonzero(skel & (nb >= 4)))
    n_cc, _, stats, _ = cv2.connectedComponentsWithStats(binary.astype(np.uint8), 8)
    # Principal slant: mean skeleton x at each occupied row regressed on y.
    sy, sx = np.where(skel)
    slant = 0.0
    if sy.size > 5 and np.unique(sy).size > 3:
        rows = []
        for yy in np.unique(sy):
            rows.append((float(yy), float(sx[sy == yy].mean())))
        ry = np.array([r[0] for r in rows])
        rx = np.array([r[1] for r in rows])
        slope = float(np.polyfit(ry, rx, 1)[0])
        slant = math.degrees(math.atan(slope))
    ys, xs = np.where(binary)
    return {
        "width": int(w),
        "height": int(h),
        "aspect": round(w / h, 4),
        "ink_density": round(float(area) / (w * h), 4),
        "stroke_width_px": round(float(np.mean(widths)), 3),
        "stroke_width_ratio": round(float(np.mean(widths)) / h, 4),
        "skeleton_length_px": int(n_sk),
        "skeleton_endpoints": endpoints,
        "skeleton_junctions": junctions,
        "glyph_components": int(n_cc - 1),
        "slant_deg": round(float(slant), 3),
        "centroid_x": round(float(xs.mean()) / w, 4),
        "centroid_y": round(float(ys.mean()) / h, 4),
    }


def _q(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    return float(np.percentile(np.asarray(values, dtype=float), p))


def _summary(values: list[float], digits: int = 3) -> dict[str, Any]:
    clean = [float(x) for x in values if x is not None and np.isfinite(x)]
    if not clean:
        return {"n": 0, "median": None, "p10": None, "p90": None}
    return {
        "n": len(clean),
        "median": round(_q(clean, 50), digits),
        "p10": round(_q(clean, 10), digits),
        "p25": round(_q(clean, 25), digits),
        "p75": round(_q(clean, 75), digits),
        "p90": round(_q(clean, 90), digits),
        "mean": round(statistics.fmean(clean), digits),
        "min": round(min(clean), digits),
        "max": round(max(clean), digits),
    }


def run_features(profile: str = "peng", verify: bool = True, force_verify: bool = False) -> dict[str, Any]:
    pdir = profile_dir(profile)
    cfg = read_json(pdir / "config.json")
    meta_path = pdir / "characters" / "metadata.json"
    meta = read_json(meta_path)
    if verify:
        print("Verifying isolated candidates with recognizer-only OCR ...", flush=True)
        qc = verify_variants(profile, force=force_verify)
        meta = read_json(meta_path)
    # OCR-confirmed removal of stray fragments from neighbouring characters.
    # This runs after self-check and before feature statistics so the measured
    # stroke statistics describe the glyphs actually used for generation.
    from refine_glyphs import run_refine

    print("Refining accepted crops with OCR-confirmed component cleanup ...", flush=True)
    refine = run_refine(profile)
    meta = read_json(meta_path)
    variants = meta["variants"]
    accepted = [v for v in variants if v.get("accepted_for_reuse") and is_han(v["ch"])]

    print(f"Measuring stroke/structure features on {len(accepted)} accepted Han glyphs ...", flush=True)
    feature_rows: list[dict[str, Any]] = []
    per_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    per_char: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for v in accepted:
        f = glyph_features(pdir / v.get("png_refined", v["png"]))
        if not f:
            continue
        row = {"glyph_id": v["glyph_id"], "ch": v["ch"], "source_id": v["source_id"], **f}
        feature_rows.append(row)
        v["features"] = f
        per_source[v["source_id"]].append(f)
        per_char[v["ch"]].append(f)
    meta["pipeline_revision"] = cfg.get("pipeline_revision", "v2")
    _pre_fp = read_json(pdir / "processed" / "preprocess_summary.json", {})
    meta["source_fingerprints"] = [
        {
            "id": s["id"],
            "sha256": s["sha256"],
            "roi": s["roi"],
            "kind": s.get("kind"),
        }
        for s in _pre_fp.get("samples", [])
    ]
    write_json(meta_path, meta)  # attach features to variants for downstream/traceability

    all_feat_keys = [
        "aspect",
        "ink_density",
        "stroke_width_px",
        "stroke_width_ratio",
        "skeleton_endpoints",
        "skeleton_junctions",
        "glyph_components",
        "slant_deg",
    ]
    overall = {k: _summary([r[k] for r in feature_rows]) for k in all_feat_keys}
    by_source = {sid: {k: _summary([r[k] for r in rows]) for k in all_feat_keys} for sid, rows in per_source.items()}

    # Geometry at the source-image scale (needed to compose native-looking pages).
    source_geom: dict[str, Any] = {}
    for sid, rows in per_source.items():
        all_rows = [v for v in variants if v["source_id"] == sid and v.get("accepted_for_reuse")]
        hs = [float(r["height"]) for r in all_rows]
        ws = [float(r["width"]) for r in all_rows]
        source_geom[sid] = {
            "accepted_glyphs": len(all_rows),
            "width_px": _summary(ws, 2),
            "height_px": _summary(hs, 2),
        }

    # Every-source geometry includes accepted punctuation/digit units where useful,
    # while the style feature table above is Han-only.
    for sid in source_geom:
        all_v = [v for v in variants if v["source_id"] == sid and v.get("accepted_for_reuse")]
        source_geom[sid]["accepted_all_characters"] = len(all_v)

    # Relative scales and baseline offsets use each source's own measured median.
    height_scales, width_scales, baseline_offsets = [], [], []
    for sid, rows in per_source.items():
        if not rows:
            continue
        mh = float(np.median([r["height"] for r in rows]))
        mw = float(np.median([r["width"] for r in rows]))
        for r in rows:
            height_scales.append(r["height"] / mh)
            width_scales.append(r["width"] / mw)
    for v in accepted:
        o = v.get("cell_center_offset_ratio")
        if o is not None:
            baseline_offsets.append(float(o))

    # Character spacing from adjacent accepted deskewed glyph boxes on the same line.
    line_variants: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for v in variants:
        if v.get("accepted_for_reuse") and v.get("line_index") is not None and v.get("bbox_deskewed"):
            line_variants[(v["source_id"], int(v["line_index"]))].append(v)
    gaps, gap_ratios = [], []
    for _, vv in line_variants.items():
        vv = sorted(vv, key=lambda x: x["char_index"])
        for a, b in zip(vv, vv[1:]):
            if b["char_index"] != a["char_index"] + 1:
                continue
            gap = b["bbox_deskewed"][0] - a["bbox_deskewed"][2]
            gap = max(0, gap)
            gaps.append(gap)
            gap_ratios.append(gap / max(1.0, a["width"]))

    # Layout is calibrated on sources 01-03, which share the same photograph scale.
    layout_sources = cfg.get("layout_metric_sources", ["source-01", "source-02", "source-03"])
    layout_heights = [r["height"] for sid in layout_sources for r in per_source.get(sid, [])]
    layout_widths = [r["width"] for sid in layout_sources for r in per_source.get(sid, [])]
    pre = read_json(pdir / "processed" / "preprocess_summary.json", {})
    pitch = [float(x["line_pitch_px"]) for x in pre.get("samples", []) if x["id"] in layout_sources and x.get("line_pitch_px")]
    page_dims = [x["dimensions"] for x in pre.get("samples", []) if x["id"] in layout_sources]
    curated = read_json(pdir / cfg["ocr_sources"]["curated_transcripts"])
    char_counts = [len("".join(t.split())) for s in layout_sources for t in curated["sources"].get(s, {}).get("lines", {}).values()]
    # Line slope and paragraph indent from OCR quadrilaterals (original photograph geometry).
    slopes_by_source: dict[str, list[float]] = defaultdict(list)
    lefts_by_source: dict[str, list[tuple[float, int]]] = defaultdict(list)
    advances_by_source: dict[str, list[float]] = defaultdict(list)
    for sid in layout_sources:
        ocr = read_json(pdir / cfg["ocr_sources"]["supervised_lines"] / f"{sid}.json")
        keep = {int(k) for k in curated["sources"].get(sid, {}).get("lines", {}).keys()}
        for i in sorted(keep):
            if i >= len(ocr["lines"]):
                continue
            ol = ocr["lines"][i]
            (tlx, tly), (trx, try_), (brx, bry), (blx, bly) = ol["box"]
            slope = math.degrees(math.atan2(try_ - tly, trx - tlx))
            if abs(slope) < 25:
                slopes_by_source[sid].append(slope)
            lefts_by_source[sid].append((float(min(tlx, blx)), len("".join(ol["text"].split()))))
            line_len = len("".join(ol["text"].split()))
            if line_len >= 3:
                advance = (math.dist((tlx, tly), (trx, try_)) + math.dist((blx, bly), (brx, bry))) / 2.0 / line_len
                advances_by_source[sid].append(advance)
    indent_chars: list[float] = []
    for sid, rows in lefts_by_source.items():
        rows_long = [x for x in rows if x[1] >= 15]
        if len(rows_long) < 3:
            continue
        left_values = sorted(x[0] for x in rows_long)
        base = left_values[max(0, int(len(left_values) * 0.2) - 1)]
        cw = float(np.median(layout_widths)) if layout_widths else 46.0
        extras = [(x - base) / cw for x, _ in rows if 0.8 <= (x - base) / cw <= 3.2 and _ >= 12]
        indent_chars.extend(extras)
    measured_char_width = _q(layout_widths, 50) if layout_widths else 46.0
    measured_char_height = _q(layout_heights, 50) if layout_heights else 55.0
    line_pitch_med = _q(pitch, 50) if pitch else 73.0
    line_height_ratio = line_pitch_med / measured_char_height if measured_char_height else 1.3
    spacing_ratio = _q(gap_ratios, 50) if gap_ratios else 0.08
    indent_est = _q(indent_chars, 50) if indent_chars else 2.0

    calibration = {
        "profile_id": profile,
        "generated_at": utc_now(),
        "measurement_status": "measured",
        "data_used": {
            "raw_sample_count": len(cfg["samples"]),
            "quality_check": read_json(meta_path).get("quality_check", {}),
            "feature_glyphs": len(feature_rows),
            "refined_glyphs": refine["cleaned"],
            "layout_metric_sources": layout_sources,
        },
        "initial_estimates_from_design": {
            "character.width_height_ratio": [0.75, 1.05],
            "character.rotation_degrees": [-4, 5],
            "character.height_scale": [0.86, 1.12],
            "character.width_scale": [0.88, 1.1],
            "character.baseline_offset_ratio": [-0.06, 0.08],
            "character.stroke_width_ratio": [0.035, 0.065],
            "layout.characters_per_line": [30, 36],
            "layout.character_spacing_ratio": [0.03, 0.18],
            "layout.line_height_ratio": [1.45, 1.8],
            "layout.paragraph_indent": 2,
            "ink_color": "#191919",
        },
        "measured": {
            "character": {
                "width_height_ratio": _summary(all_feat_keys and [r["aspect"] for r in feature_rows]),
                "rotation_degrees_line_slope": _summary([s for a in slopes_by_source.values() for s in a]),
                "per_source_line_slope": {sid: _summary(v) for sid, v in slopes_by_source.items()},
                "height_scale": _summary(height_scales),
                "width_scale": _summary(width_scales),
                "baseline_offset_ratio": _summary(baseline_offsets),
                "stroke_width_ratio": _summary([r["stroke_width_ratio"] for r in feature_rows]),
                "glyph_slant_deg": _summary([r["slant_deg"] for r in feature_rows]),
            },
            "structure": {
                "ink_density": _summary([r["ink_density"] for r in feature_rows]),
                "skeleton_endpoints": _summary([r["skeleton_endpoints"] for r in feature_rows]),
                "skeleton_junctions": _summary([r["skeleton_junctions"] for r in feature_rows]),
                "glyph_components": _summary([r["glyph_components"] for r in feature_rows]),
                "stroke_width_px": _summary([r["stroke_width_px"] for r in feature_rows]),
            },
            "layout": {
                "page_dimensions_px": page_dims,
                "character_width_px": _summary(layout_widths),
                "character_height_px": _summary(layout_heights),
                "line_pitch_px": _summary(pitch),
                "line_height_ratio": round(float(line_height_ratio), 3),
                "characters_per_line": _summary([float(x) for x in char_counts]),
                "character_spacing_ratio": _summary(gap_ratios),
                "ink_gap_px": _summary(gaps),
                "advance_px_per_character": _summary([a for vs in advances_by_source.values() for a in vs]),
                "advance_ratio_to_median_width": _summary(
                    [a / measured_char_width for vs in advances_by_source.values() for a in vs]
                ),
                "paragraph_indent_chars": round(float(indent_est), 3),
            },
            "ink": {
                "sample_ink_rgb": {x["id"]: x["ink_rgb"] for x in pre.get("samples", [])},
                "median_dark_ink_rgb": [
                    round(float(np.median([x["ink_rgb"][k] for x in pre.get("samples", [])])), 1)
                    for k in range(3)
                ],
            },
        },
        "by_source": by_source,
        "source_geometry": source_geom,
        "note": (
            "All numeric ranges in measured are computed from verified real glyph crops and source-line geometry. "
            "stroke_width and skeleton branching are image measurements (not inferred calligraphy labels); "
            "rotation is the measured line slope rather than an assumed tilt."
        ),
    }
    write_json(pdir / "calibration.json", calibration)
    features_doc = {
        "profile_id": profile,
        "generated_at": utc_now(),
        "feature_key": "per accepted real Han glyph",
        "overall": overall,
        "by_source": by_source,
        "variants": feature_rows,
    }
    write_json(pdir / "features.json", features_doc)

    # Compact production profile: measured values, with feedback overrides merged at generation time.
    profile_doc = {
        "profile_id": profile,
        "display_name": cfg.get("display_name", profile),
        "schema_version": 2,
        "measurement_status": "measured",
        "sample_count": len(cfg["samples"]),
        "generated_at": utc_now(),
        "raw_policy": cfg["raw_policy"],
        "calibrated_from": {
            "raw_samples": len(cfg["samples"]),
            "real_glyph_variants_total": len(variants),
            "real_glyph_variants_accepted": sum(bool(v.get("accepted_for_reuse")) for v in variants),
            "unique_accepted_characters": len({v["ch"] for v in variants if v.get("accepted_for_reuse")}),
            "feature_glyphs": len(feature_rows),
        },
        "measured": calibration["measured"],
        "style_defaults": cfg["generation_defaults"],
        "layout_calibration_sources": layout_sources,
    }
    write_json(pdir / "profile.json", profile_doc)
    return calibration


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify and measure real handwritten glyph variants.")
    ap.add_argument("--profile", default="peng")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--force-verify", action="store_true")
    args = ap.parse_args(argv)
    cal = run_features(args.profile, verify=not args.no_verify, force_verify=args.force_verify)
    print(json.dumps(cal["data_used"], ensure_ascii=False, indent=2))
    print("Measured aspect:", cal["measured"]["character"]["width_height_ratio"])
    print("Measured stroke_width_ratio:", cal["measured"]["character"]["stroke_width_ratio"])
    print("Measured layout:", cal["measured"]["layout"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
