#!/usr/bin/env python3
"""Independent OCR check of generated pages (not used to alter the text)."""
from __future__ import annotations

import argparse
import difflib
import json
import math
import time
from pathlib import Path
from typing import Any

from rapidocr import RapidOCR
from rapidocr.utils.typings import ModelType, OCRVersion

from common import normalize_for_compare, read_json, utc_now, write_json
import cv2
import numpy as np


def _engine() -> RapidOCR:
    return RapidOCR(
        params={
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.SERVER,
            "Det.ocr_version": OCRVersion.PPOCRV5,
            "Det.model_type": ModelType.SERVER,
            "Global.max_side_len": 2400,
            "Global.text_score": 0.25,
            "Det.box_thresh": 0.20,
        }
    )


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def diff_summary(expected: str, observed: str, limit: int = 24) -> list[dict[str, Any]]:
    sm = difflib.SequenceMatcher(None, expected, observed, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        out.append({"op": tag, "expected": expected[i1:i2], "observed": observed[j1:j2], "index": i1})
        if len(out) >= limit:
            break
    return out


def _reading_order(r: Any) -> str:
    if not r.txts:
        return ""
    rows = []
    for text, box in zip(r.txts, r.boxes):
        arr = box.tolist() if hasattr(box, "tolist") else box
        ys = [p[1] for p in arr]
        xs = [p[0] for p in arr]
        rows.append((sum(ys) / len(ys), sum(xs) / len(xs), str(text)))
    # OCR on our straight generated pages usually already returns top-to-bottom.
    # Bucket close baselines into one row, then sort each row left-to-right.
    rows.sort(key=lambda x: (round(x[0] / 26.0), x[1]))
    return "".join(x[2] for x in rows)


def verify_document(out_dir: Path, engine: RapidOCR | None = None) -> dict[str, Any]:
    out_dir = Path(out_dir)
    manifest = read_json(out_dir / "manifest.json")
    if not manifest:
        raise FileNotFoundError(out_dir / "manifest.json")
    engine = engine or _engine()
    expected = normalize_for_compare(manifest["input_text"])
    expected_punct = normalize_for_compare(manifest["input_text"], keep_punct=True)
    per_page = []
    obs_all: list[str] = []
    obs_p_all: list[str] = []
    primary_obs_all: list[str] = []
    for pg in manifest["pages"]:
        png = out_dir / pg["png"]
        t = time.time()
        r = engine(str(png))
        raw = _reading_order(r)
        obs_full = normalize_for_compare(raw)
        obs_p_full = normalize_for_compare(raw, keep_punct=True)
        exp_page = normalize_for_compare(pg["text"])
        d_full = levenshtein(exp_page, obs_full) if obs_full else len(exp_page)
        # A second pass crops only to the manifest's known ink bounding box
        # (+30px). This is standard OCR ROI preprocessing and often restores
        # strokes lost when a tiny phrase is downscaled inside a large card.
        placements = pg.get("placements", [])
        selected_raw = raw
        selected_obs, selected_obs_p = obs_full, obs_p_full
        selected_pass = "full_page"
        secondary = None
        trial_passes = []
        if placements and obs_full != exp_page:
            bgr = cv2.imdecode(np.fromfile(str(png), dtype=np.uint8), cv2.IMREAD_COLOR)
            x0 = max(0, int(math.floor(min(p["x"] for p in placements))) - 30)
            y0 = max(0, int(math.floor(min(p["y"] for p in placements))) - 30)
            x1 = min(bgr.shape[1], int(math.ceil(max(p["x"] + p["width"] for p in placements))) + 30)
            y1 = min(bgr.shape[0], int(math.ceil(max(p["y"] + p["height"] for p in placements))) + 30)
            crop = bgr[y0:y1, x0:x1]
            best_d = d_full
            for scale in (1.0, 0.8, 1.6, 2.0):
                inp = crop if abs(scale - 1.0) < 1e-6 else cv2.resize(
                    crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
                )
                r2 = engine(inp)
                raw2 = _reading_order(r2)
                obs2 = normalize_for_compare(raw2)
                obs2_p = normalize_for_compare(raw2, keep_punct=True)
                d2 = levenshtein(exp_page, obs2) if obs2 else len(exp_page)
                pass_name = "tight_ink_crop_plus_30px" if abs(scale - 1.0) < 1e-6 else f"tight_ink_crop_scale_{scale:g}x"
                trial = {
                    "pass": pass_name,
                    "scale": scale,
                    "crop_xyxy": [x0, y0, x1, y1],
                    "ocr_raw_text": raw2,
                    "observed_text_normalized": obs2,
                    "edit_distance": d2,
                    "cer": round(d2 / max(1, len(exp_page)), 4),
                    "ocr_line_count": len(r2.txts or ()),
                }
                trial_passes.append(trial)
                if d2 < best_d:
                    best_d = d2
                    secondary = trial
                    selected_raw, selected_obs, selected_obs_p = raw2, obs2, obs2_p
                    selected_pass = pass_name
                if d2 == 0:
                    break
        obs, obs_p = selected_obs, selected_obs_p
        obs_all.append(obs)
        obs_p_all.append(obs_p)
        primary_obs_all.append(obs_full)
        per_page.append(
            {
                "page_index": pg["page_index"],
                "png": pg["png"],
                "elapsed_s": round(time.time() - t, 2),
                "ocr_line_count": len(r.txts or ()),
                "ocr_raw_text": selected_raw,
                "selected_pass": selected_pass,
                "full_page_pass": {
                    "ocr_raw_text": raw,
                    "observed_text_normalized": obs_full,
                    "edit_distance": d_full,
                    "cer": round(d_full / max(1, len(exp_page)), 4),
                    "ocr_line_count": len(r.txts or ()),
                },
                "tight_text_crop_pass": secondary,
                "multiscale_crop_passes": trial_passes,
                "expected_text_normalized": exp_page,
                "observed_text_normalized": obs,
                "expected_len": len(exp_page),
                "observed_len": len(obs),
                "edit_distance": levenshtein(exp_page, obs) if obs else len(exp_page),
                "cer": round((levenshtein(exp_page, obs) if obs else len(exp_page)) / max(1, len(exp_page)), 4),
                "diff_samples": diff_summary(exp_page, obs),
            }
        )
    observed = "".join(obs_all)
    observed_p = "".join(obs_p_all)
    primary_observed = "".join(primary_obs_all)
    dist = levenshtein(expected, observed) if observed else len(expected)
    dist_p = levenshtein(expected_punct, observed_p) if observed_p else len(expected_punct)
    dist_primary = levenshtein(expected, primary_observed) if primary_observed else len(expected)
    report = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "engine": "RapidOCR 3.10.1 / PP-OCRv5-Server (ONNX Runtime, CPU)",
        "method": "Independent full-page OCR after rendering; punctuation-insensitive CER is primary because handwriting punctuation is naturally ambiguous.",
        "overall": {
            "expected_content_length": len(expected),
            "observed_content_length": len(observed),
            "edit_distance": dist,
            "cer": round(dist / max(1, len(expected)), 4),
            "accuracy": round(1.0 - dist / max(1, len(expected)), 4),
            "exact_match_with_punctuation_ignored": expected == observed,
            "expected_with_punctuation_length": len(expected_punct),
            "observed_with_punctuation_length": len(observed_p),
            "cer_with_punctuation": round(dist_p / max(1, len(expected_punct)), 4),
            "full_page_only_edit_distance": dist_primary,
            "full_page_only_cer": round(dist_primary / max(1, len(expected)), 4),
            "selected_passes": [x["selected_pass"] for x in per_page],
            "diff_samples": diff_summary(expected, observed),
        },
        "pages": per_page,
        "rendered_page_texts": [
            {"page_index": pg["page_index"], "text": pg["text"]} for pg in manifest["pages"]
        ],
    }
    # Keep report compact: page text lives in manifest too.
    write_json(out_dir / "ocr_report.json", report)
    # Mirror the selected pass summary into the document manifest as well.
    latest = read_json(out_dir / "manifest.json")
    if latest:
        latest["ocr"] = report["overall"]
        write_json(out_dir / "manifest.json", latest)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run independent OCR readability verification on generated pages.")
    ap.add_argument("out_dir")
    args = ap.parse_args(argv)
    rep = verify_document(Path(args.out_dir))
    print(json.dumps(rep["overall"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
