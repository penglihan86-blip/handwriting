#!/usr/bin/env python3
"""Remove detached neighbouring-ink fragments when OCR confirms the cleaned glyph."""
from __future__ import annotations

import argparse
import json
import shutil
import time
from collections import Counter
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from common import profile_dir, read_json, utc_now, write_json


def _white_image(alpha: np.ndarray, ink: list[float]) -> np.ndarray:
    h, w = alpha.shape
    c = np.full((h + 20, w + 20, 3), 248.0, dtype=np.float32)
    c[10 : 10 + h, 10 : 10 + w] = (
        248.0 * (1 - alpha[:, :, None]) + np.array(ink, dtype=np.float32) * alpha[:, :, None]
    )
    return np.clip(c, 0, 255).astype(np.uint8)


def run_refine(profile: str = "peng", force: bool = False) -> dict[str, Any]:
    """Try a conservative connected-component cleanup on accepted crops.

    Only non-largest components smaller than 35% of the largest are considered
    removable. A cleaned crop replaces the original in generation ONLY when
    recognizer-only OCR still returns the exact label with a non-degraded
    confidence. The untouched candidate PNG remains available for audit.
    """
    pdir = profile_dir(profile)
    meta_path = pdir / "characters" / "metadata.json"
    meta = read_json(meta_path)
    variants = meta["variants"]
    for v in variants:
        v.pop("png_refined", None)
        v.pop("refine_removed_components", None)
        v.pop("selfcheck_score_refined", None)
    accepted = [v for v in variants if v.get("accepted_for_reuse") and v.get("label_status") != "name_verified"]
    candidates = []
    for v in accepted:
        im = cv2.imdecode(np.fromfile(str(pdir / v["png"]), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if im is None:
            continue
        a = im[:, :, 3].astype(np.float32) / 255.0
        n, lab, stats, _ = cv2.connectedComponentsWithStats((a > 0.35).astype(np.uint8), 8)
        if n <= 2:
            continue
        areas = stats[1:, 4]
        largest = float(areas.max())
        keep = np.zeros(n, dtype=bool)
        keep[1:] = areas >= 0.35 * largest
        if keep.sum() == n - 1:
            continue
        a2 = a * keep[lab].astype(np.float32)
        if a2.sum() < a.sum() * 0.25:
            continue
        candidates.append((v, a2, int((~keep[1:]).sum())))
    out_dir = pdir / "characters_clean"
    if out_dir.exists():
        if out_dir.resolve().parent != pdir.resolve():
            raise RuntimeError("Refusing to clean outside the profile directory")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    examples: list[dict[str, Any]] = []
    if candidates:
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
        for i, (v, a2, removed) in enumerate(candidates, 1):
            r = engine(_white_image(a2, [30, 29, 28]))
            txt = (r.txts or [""])[0] if r.txts else ""
            sc = float(r.scores[0]) if r.scores else 0.0
            if txt == v["ch"] and sc >= max(0.85, float(v.get("selfcheck_score", 0.0)) - 0.04):
                rel = f"characters_clean/{v['glyph_id'].replace('/', '_')}.png"
                rgba = np.dstack(
                    [
                        np.broadcast_to(np.array([30, 29, 28], dtype=np.uint8), (*a2.shape, 3)),
                        np.clip(a2 * 255, 0, 255).astype(np.uint8),
                    ]
                )
                cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))[1].tofile(str(pdir / rel))
                v["png_refined"] = rel
                v["refine_removed_components"] = removed
                v["selfcheck_score_refined"] = round(sc, 4)
                examples.append(
                    {
                        "glyph_id": v["glyph_id"],
                        "ch": v["ch"],
                        "png_refined": rel,
                        "old_score": v.get("selfcheck_score"),
                        "new_score": round(sc, 4),
                        "removed_components": removed,
                    }
                )
            if i % 250 == 0:
                print(f"  refine {i}/{len(candidates)} ({time.time()-t0:.1f}s)", flush=True)
        print(f"  refine finished: {len(examples)}/{len(candidates)} accepted cleanups", flush=True)
    meta["refinement"] = {
        "generated_at": utc_now(),
        "tried": len(candidates),
        "cleaned": len(examples),
        "rule": "remove non-largest components <35% largest area if recognizer-only OCR still returns exact label at non-degraded confidence",
        "by_character": dict(Counter(e["ch"] for e in examples).most_common()),
        "examples": examples,
        "note": "Original candidate PNGs are untouched; generator uses png_refined when present.",
    }
    meta["counts"]["refined_variants"] = len(examples)
    write_json(meta_path, meta)
    return meta["refinement"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Refine accepted glyph crops with OCR-confirmed stray-ink removal.")
    ap.add_argument("--profile", default="peng")
    args = ap.parse_args(argv)
    r = run_refine(args.profile)
    print(json.dumps({k: r[k] for k in ("tried", "cleaned")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
