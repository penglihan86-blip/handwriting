#!/usr/bin/env python3
"""Personal-style conditional stroke renderer for unseen glyphs.

This is deliberately NOT a font rasterizer.  Structure only comes from public
stroke-centreline data (Make Me a Hanzi medians; LGPL, credited in assets/).
Every pixel drawn by the model is produced from the writer's measured pen
width, stroke pressure/taper profile, slant, height range and jitter.  The
built-in Latin/digit/punctuation shapes are small vector pen paths.

Provenance for all such glyphs is ``P3_personal_stroke_model`` (synthetic),
never "font fallback" and never claimed to be the author's real letterform.
"""
from __future__ import annotations

import gzip
import json
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MEDIANS = ROOT / "assets" / "stroke_structure" / "personal_stroke_medians.json.gz"


# A small built-in vector pen alphabet for symbols absent from the Han data.
# Coordinates are unit-square (x right, y down).  They are stroke centre-lines,
# not outlines of a font; render_polyline() gives them the personal pen body.
PATHS: dict[str, list[list[list[float]]]] = {
    "7": [[[0.08, 0.12], [0.42, 0.07], [0.92, 0.06]], [[0.88, 0.07], [0.72, 0.35], [0.55, 0.63], [0.32, 0.96]]],
    "D": [[[0.12, 0.05], [0.12, 0.96]], [[0.12, 0.05], [0.47, 0.04], [0.78, 0.18], [0.93, 0.49], [0.80, 0.79], [0.48, 0.96], [0.12, 0.96]]],
    "F": [[[0.15, 0.04], [0.15, 0.96]], [[0.15, 0.05], [0.83, 0.04]], [[0.15, 0.47], [0.68, 0.46]]],
    "，": [[[0.62, 0.50], [0.45, 0.64], [0.28, 0.85], [0.17, 0.99]]],
    "、": [[[0.24, 0.37], [0.47, 0.53], [0.70, 0.74]]],
    "。": [[[0.62, 0.49], [0.48, 0.40], [0.29, 0.46], [0.22, 0.62], [0.31, 0.78], [0.51, 0.82], [0.67, 0.70], [0.68, 0.55], [0.62, 0.49]]],
    "；": [[[0.60, 0.31], [0.65, 0.39]], [[0.63, 0.05], [0.60, 0.12]], [[0.56, 0.62], [0.48, 0.73], [0.43, 0.86], [0.40, 0.97]]],
    "：": [[[0.61, 0.40], [0.65, 0.48]], [[0.60, 0.75], [0.64, 0.83]]],
    "！": [[[0.55, 0.06], [0.53, 0.26], [0.50, 0.58]], [[0.49, 0.82], [0.52, 0.90]]],
    "？": [[[0.25, 0.27], [0.37, 0.13], [0.56, 0.10], [0.72, 0.19], [0.76, 0.34], [0.68, 0.48], [0.52, 0.60], [0.47, 0.74]], [[0.46, 0.88], [0.50, 0.94]]],
    "（": [[[0.72, 0.12], [0.51, 0.29], [0.40, 0.52], [0.52, 0.76], [0.72, 0.92]]],
    "）": [[[0.28, 0.12], [0.49, 0.29], [0.60, 0.52], [0.48, 0.76], [0.28, 0.92]]],
    "“": [[[0.38, 0.32], [0.44, 0.23], [0.42, 0.40], [0.34, 0.46]], [[0.65, 0.32], [0.71, 0.23], [0.69, 0.40], [0.61, 0.46]]],
    "”": [[[0.30, 0.22], [0.39, 0.31], [0.36, 0.49], [0.27, 0.42]], [[0.57, 0.22], [0.66, 0.31], [0.63, 0.49], [0.54, 0.42]]],
    "‘": [[[0.40, 0.28], [0.46, 0.20], [0.43, 0.38], [0.35, 0.45]]],
    "’": [[[0.32, 0.22], [0.40, 0.31], [0.36, 0.49], [0.27, 0.42]]],
    "—": [[[0.04, 0.55], [0.32, 0.52], [0.66, 0.54], [0.96, 0.51]]],
    "…": [[[0.25, 0.65], [0.29, 0.73]], [[0.48, 0.65], [0.52, 0.73]], [[0.72, 0.65], [0.76, 0.73]]],
}


def _stroke_bbox(medians: list[list[list[float]]]) -> tuple[float, float, float, float]:
    pts = [p for s in medians for p in s]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class PersonalStrokeModel:
    def __init__(self, medians_path: Path | str | None = None):
        p = Path(medians_path) if medians_path else DEFAULT_MEDIANS
        self.medians: dict[str, list[list[list[float]]]] = {}
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for line in f:
                j = json.loads(line)
                m = j.get("medians")
                if m and isinstance(m, list) and m and isinstance(m[0], list):
                    self.medians[j["character"]] = m
        refs = []
        for ch in "国永明家我你需嘉":
            if ch in self.medians:
                x0, y0, x1, y1 = _stroke_bbox(self.medians[ch])
                refs.append(y1 - y0)
        self.reference_height = float(np.median(refs)) if refs else 800.0
        self.cache: dict[str, list[list[list[float]]]] = {}

    def get_strokes(self, ch: str) -> tuple[list[list[list[float]]] | None, str]:
        if ch in self.medians:
            return self.medians[ch], "mmah_stroke_medians"
        if ch in PATHS:
            return PATHS[ch], "builtin_vector_pen_paths"
        return None, "unresolved"

    def _resample(self, pts: list[list[float]], step: float) -> np.ndarray:
        arr = np.asarray(pts, dtype=np.float32)
        if arr.shape[0] == 1:
            return arr.copy()
        seg = np.linalg.norm(np.diff(arr, axis=0), axis=1)
        total = float(seg.sum())
        if total < 1e-4:
            return arr[:1].copy()
        n = max(2, int(round(total / max(0.5, step))) + 1)
        s = np.linspace(0.0, total, n)
        cum = np.r_[0.0, np.cumsum(seg)]
        x = np.interp(s, cum, arr[:, 0])
        y = np.interp(s, cum, arr[:, 1])
        return np.stack([x, y], axis=1)

    @staticmethod
    def _rotate(points: np.ndarray, angle_deg: float) -> np.ndarray:
        if abs(angle_deg) < 0.05:
            return points
        t = math.radians(angle_deg)
        c, s = math.cos(t), math.sin(t)
        # screen coordinates, positive angle tilts clockwise
        return np.stack([points[:, 0] * c - points[:, 1] * s, points[:, 0] * s + points[:, 1] * c], axis=1)

    def synthesize(self, ch: str, base_h: float, stroke_px: float, rng: Any,
                   char_scale: float = 1.0, variation_scale: float = 1.0,
                   rotation_scale: float = 1.0) -> dict[str, Any] | None:
        medians, structure_source = self.get_strokes(ch)
        if medians is None:
            return None
        is_han = "\u3400" <= ch <= "\u9fff"
        if is_han:
            x0, y0, x1, y1 = _stroke_bbox(medians)
            ref_bbox_h = max(1.0, y1 - y0)
            # The median bbox is the centre-line extent. After adding pen
            # radius and a small antialias pad, 0.84 lands at the measured
            # tight-ink glyph height (~57px at base 57), not 1.2x larger.
            scale = (base_h * 0.84 / self.reference_height) * float(np.clip(rng.gauss(1.0, 0.070 * variation_scale), 0.87, 1.18))
            # Condense relative to the public median only as a tiny style prior;
            # width otherwise follows the character's natural structure.
            sx = scale * float(np.clip(rng.gauss(0.86, 0.035 * variation_scale), 0.80, 0.95))
            sy = scale
            points = []
            for s in medians:
                # Make Me a Hanzi median coordinates use y-up; flip into
                # normal screen coordinates before applying the pen model.
                arr = np.asarray(s, dtype=np.float32).copy()
                arr[:, 1] = y1 - arr[:, 1]
                arr = arr - np.array([x0, 0.0], dtype=np.float32)
                points.append(arr * np.array([sx, sy], dtype=np.float32))
            theta = float(np.clip(rng.gauss(0.0, 0.9 * rotation_scale), -2.8, 2.8))
            allp = self._rotate(np.vstack(points), theta)
            # Apply small per-glyph shear and nonlinear wobble after rotation.
            shear = float(np.clip(rng.gauss(-0.018, 0.028 * variation_scale), -0.075, 0.055))
            allp[:, 0] += shear * (allp[:, 1] - allp[:, 1].min())
            stroke_factor = float(np.clip(rng.gauss(1.0, 0.08), 0.86, 1.16)) * (0.92 if len(medians) > 12 else 1.0)
            stroke_base = stroke_px * char_scale * stroke_factor
            # wobble amplitude intentionally sub-pixel to ~1px: enough to feel
            # hand-drawn, not enough to make OCR corners unrecognisable.
            phase1, phase2 = rng.random() * 6.283, rng.random() * 6.283
            amp = 0.55 * variation_scale
            allp[:, 0] += amp * np.sin(allp[:, 1] * 0.13 + phase1)
            allp[:, 1] += amp * 0.7 * np.sin(allp[:, 0] * 0.11 + phase2)
            cursor = 0
            tpoints = []
            for p in points:
                q = self._rotate(p, theta)
                q[:, 0] += shear * (q[:, 1] - q[:, 1].min())
                q[:, 0] += amp * np.sin(q[:, 1] * 0.13 + phase1)
                q[:, 1] += amp * 0.7 * np.sin(q[:, 0] * 0.11 + phase2)
                tpoints.append(q)
        else:
            # Unit vector shapes: uppercase/digits are ~0.68 of Han height;
            # punctuation retains a small natural size around the baseline.
            if ch.isdigit() or (ch.isascii() and ch.isalpha()):
                h = base_h * (0.68 if ch.isdigit() or ch.isupper() else 0.55) * float(np.clip(rng.gauss(1.0, 0.04), 0.93, 1.08))
                w = h * (0.58 if ch.isupper() else 0.52)
            elif ch in "，、。；：":
                h = base_h * (0.34 if ch in "，、。" else 0.48) * float(np.clip(rng.gauss(1.0, 0.04), 0.92, 1.08))
                w = h * (0.66 if ch != "。" else 0.74)
            elif ch in "！？":
                h = base_h * 0.58 * float(np.clip(rng.gauss(1.0, 0.04), 0.92, 1.08))
                w = h * 0.54
            elif ch in "（）“”‘’":
                h = base_h * 0.50 * float(np.clip(rng.gauss(1.0, 0.04), 0.92, 1.08))
                w = h * (0.52 if ch in "（）" else 0.68)
            else:
                h, w = base_h * 0.38, base_h * 0.38
            w *= float(np.clip(rng.gauss(1.0, 0.035 * variation_scale), 0.9, 1.08))
            h *= float(np.clip(rng.gauss(1.0, 0.035 * variation_scale), 0.9, 1.08))
            theta = float(np.clip(rng.gauss(0.0, 1.0 * rotation_scale), -2.8, 2.8))
            tpoints = []
            for s in medians:
                arr = np.asarray(s, dtype=np.float32) * np.array([w, h], dtype=np.float32)
                arr[:, 0] += 0.06 * w * (arr[:, 1] / max(1.0, h) - 0.5)
                tpoints.append(self._rotate(arr, theta))
            stroke_base = stroke_px * char_scale * (0.88 if is_han else 0.78) * float(np.clip(rng.gauss(1.0, 0.07), 0.86, 1.13))
        allp = np.vstack(tpoints)
        mn, mx = allp.min(axis=0), allp.max(axis=0)
        pad = int(math.ceil(stroke_base * 0.56 + 1.0))
        W = max(2, int(math.ceil(mx[0] - mn[0])) + 2 * pad)
        H = max(2, int(math.ceil(mx[1] - mn[1])) + 2 * pad)
        off = np.array([pad - mn[0], pad - mn[1]], dtype=np.float32)
        tpoints = [p + off for p in tpoints]
        # Supersampled discs give round variable-width pen strokes.  Width
        # profile is trained/measured: start ~0.72, belly ~1.08, exit ~0.72.
        SS = 3
        canvas = np.zeros((H * SS, W * SS), dtype=np.uint8)
        for si, pts in enumerate(tpoints):
            arr = pts.astype(np.float32)
            # arc-length resample in final pixels
            seg = np.linalg.norm(np.diff(arr, axis=0), axis=1)
            total = float(seg.sum())
            if total < 0.05:
                continue
            step = max(0.55, 0.34 * stroke_base)
            n = max(3, int(round(total / step)) + 1)
            tt = np.linspace(0.0, 1.0, n)
            cum = np.r_[0.0, np.cumsum(seg)]
            xs = np.interp(tt * total, cum, arr[:, 0])
            ys = np.interp(tt * total, cum, arr[:, 1])
            # Per-stroke pressure: slightly heavier at turn/entry; taper exits.
            sf = float(np.clip(rng.gauss(1.0, 0.055), 0.88, 1.13))
            prof = 0.72 + 0.36 * np.sin(np.pi * tt) ** 0.55
            prof += 0.035 * np.sin((tt * rng.uniform(5.0, 9.0) + rng.random() * 6.0) * 2.0)
            widths = np.maximum(1.0, stroke_base * sf * prof)
            for x, y, wd in zip(xs, ys, widths):
                cv2.circle(canvas, (int(round(x * SS)), int(round(y * SS))), max(1, int(round(wd * SS * 0.5))), 255, -1, lineType=cv2.LINE_AA)
        # Downsample and add a faint dry-ink modulation.
        alpha = cv2.resize(canvas.astype(np.float32) / 255.0, (W, H), interpolation=cv2.INTER_AREA)
        alpha = np.clip(alpha, 0, 1).astype(np.float32)
        alpha[alpha < 0.035] = 0.0
        return {
            "ch": ch,
            "alpha": alpha,
            "width": W,
            "height": H,
            "provenance": "P3_personal_stroke_model",
            "glyph_id": None,
            "source_id": None,
            "stroke_model": "personal_v2_conditional_stroke_model",
            "structure_source": structure_source,
            "stroke_count": len(tpoints),
            "stroke_width_px_mean": round(float(stroke_base), 3),
            "rotation_deg": round(float(theta), 2),
            "font": None,
        }
