#!/usr/bin/env python3
"""Stage 5-6: reuse real glyphs first, style-synthesise unseen glyphs, write pages."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import time
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from common import (
    is_han,
    normalize_for_compare,
    profile_dir,
    read_json,
    safe_slug,
    split_paragraphs,
    utc_now,
    write_json,
)
from layout import CLOSING, OPENING, is_ascii_word_char, layout_pages, make_cells
from stroke_model import PersonalStrokeModel

try:  # package import or script import
    from export import build_pdf
except Exception:  # pragma: no cover
    build_pdf = None


def _font_path(name: str) -> Path:
    p = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / name
    return p


def _rotate_alpha(alpha: np.ndarray, angle_deg: float) -> np.ndarray:
    if abs(angle_deg) < 0.08:
        return alpha
    h, w = alpha.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle_deg, 1.0)
    c, s = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = max(1, int(math.ceil(h * s + w * c))), max(1, int(math.ceil(h * c + w * s)))
    M[0, 2] += nw / 2.0 - w / 2.0
    M[1, 2] += nh / 2.0 - h / 2.0
    return cv2.warpAffine(alpha, M, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=0.0)


def _shear_alpha(alpha: np.ndarray, shear: float) -> np.ndarray:
    if abs(shear) < 0.008:
        return alpha
    h, w = alpha.shape[:2]
    extra = int(math.ceil(abs(shear) * h)) + 2
    M = np.array([[1.0, shear, extra / 2.0 - shear * (h - 1) / 2.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    return cv2.warpAffine(alpha, M, (w + extra, h), flags=cv2.INTER_LINEAR, borderValue=0.0)


def _adjust_stroke(alpha: np.ndarray, gain: float) -> np.ndarray:
    if abs(gain) < 0.002:
        return alpha
    k = np.ones((3, 3), np.uint8)
    if gain > 0:
        other = cv2.dilate(alpha, k, iterations=1)
        w = min(0.75, gain * 3.0)
    else:
        other = cv2.erode(alpha, k, iterations=1)
        w = min(0.85, -gain * 3.0)
    return np.clip(alpha * (1 - w) + other * w, 0, 1).astype(np.float32)


def _skeleton_width_px(alpha: np.ndarray) -> float:
    from skimage.morphology import skeletonize

    binary = alpha > 0.48
    if binary.sum() < 8:
        return 0.0
    skel = skeletonize(binary)
    if not skel.any():
        return 0.0
    dt = cv2.distanceTransform(binary.astype(np.uint8), cv2.DIST_L2, 5)
    return float(2.0 * dt[skel].mean())


def _match_font_weight(alpha: np.ndarray, target_px: float) -> np.ndarray:
    """Thin brushed font faces toward the measured pen stroke width in pixels."""
    width_px = _skeleton_width_px(alpha)
    if width_px <= target_px * 1.12:
        return alpha
    k = np.ones((3, 3), np.uint8)
    cur = alpha
    for _ in range(3):
        cur = cv2.erode(cur, k, iterations=1)
        if cur.max() < 0.4 or cur.sum() < alpha.sum() * 0.25:
            return alpha
        width_px = _skeleton_width_px(cur)
        if width_px <= target_px * 1.10:
            return cur
    return cur


class GlyphFactory:
    def __init__(self, profile: str, seed: int, cursive: float, feedback: dict[str, Any]):
        self.profile = profile
        self.pdir = profile_dir(profile)
        self.cfg = read_json(self.pdir / "config.json")
        self.profile_doc = read_json(self.pdir / "profile.json")
        self.cal = read_json(self.pdir / "calibration.json")
        self.meta = read_json(self.pdir / "characters" / "metadata.json")
        self.pre_summary = read_json(self.pdir / "processed" / "preprocess_summary.json")
        _current_fp = [
            {"id": s["id"], "sha256": s["sha256"], "roi": s["roi"], "kind": s.get("kind")}
            for s in self.pre_summary.get("samples", [])
        ]
        if self.meta.get("source_fingerprints") != _current_fp:
            raise RuntimeError(
                "Stale glyph cache: source fingerprints/ROIs differ from processed images. "
                "Re-run `hwr.py bootstrap --force` instead of using old caches."
            )
        self.ink_by_source = {
            x["id"]: float(np.mean(x.get("ink_rgb", [31, 29, 28]))) for x in self.pre_summary.get("samples", [])
        }
        self.rng = random.Random(seed)
        self.stroke_model = PersonalStrokeModel()
        self.seed = seed
        self.feedback = feedback or {}
        self.overrides = {**{k: 0.0 for k in (
            "cursive_delta", "stroke_gain", "char_scale_delta", "spacing_delta",
            "line_pitch_delta", "rotation_delta", "variation_delta"
        )}, **self.feedback.get("overrides", {})}
        self.cursive = float(max(0.0, min(1.0, cursive + float(self.overrides["cursive_delta"]))))
        self.stroke_gain = float(self.overrides["stroke_gain"])
        self.char_scale = 1.0 + float(self.overrides["char_scale_delta"])
        self.rotation_scale = max(0.0, 1.0 + float(self.overrides["rotation_delta"]))
        self.variation_scale = max(0.0, 1.0 + float(self.overrides["variation_delta"]))
        mL = self.cal["measured"]["layout"]
        self.base_h = float(mL["character_height_px"]["median"]) * self.char_scale
        self.base_w = float(mL["character_width_px"]["median"]) * self.char_scale
        self.line_pitch = float(mL["line_pitch_px"]["median"]) * (1.0 + float(self.overrides["line_pitch_delta"]))
        # Measured ink-gap distribution has median 0 in this compact hand; use
        # the middle of its measured p50..p90 interval, then let x-height variation
        # open natural local gaps.  Feedback can shift this bounded value.
        # p50..p90 of the directly measured tight-box gap is 0..0.081; use
        # 0.070 for ordinary running text so real glyphs do not touch.
        self.spacing_ratio = max(0.0, 0.070 + float(self.overrides["spacing_delta"]))
        self.spacing_px = self.spacing_ratio * self.base_w
        self.indent_chars = float(mL.get("paragraph_indent_chars", 2.0))
        self.ink_rgb = tuple(int(round(v)) for v in self.cal["measured"]["ink"].get("median_dark_ink_rgb", [31, 29, 28]))
        self.stroke_px = float(self.cal["measured"]["structure"]["stroke_width_px"]["median"])
        self.defaults = self.cfg["generation_defaults"]
        self.pdir_chars = self.pdir / "characters"
        self.variants = {v["glyph_id"]: v for v in self.meta["variants"]}
        self.accepted = [v for v in self.meta["variants"] if v.get("accepted_for_reuse")]
        self.source_med_h: dict[str, float] = {}
        for sid in sorted({v["source_id"] for v in self.accepted if is_han(v["ch"])}):
            hs = [v["height"] for v in self.accepted if v["source_id"] == sid and is_han(v["ch"])]
            if hs:
                self.source_med_h[sid] = float(np.median(hs))
        # A conservative quality gate: discard shape outliers that passed text
        # self-check by luck. Hand-verified names are always retained.
        pools: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for v in self.accepted:
            ch = v["ch"]
            if is_han(ch):
                sid = v["source_id"]
                mh = self.source_med_h.get(sid, v["height"])
                mw = float(np.median([x["width"] for x in self.accepted if x["source_id"] == sid and is_han(x["ch"])]))
                f = v.get("features") or {}
                quality = float(v.get("selfcheck_score_refined", v.get("selfcheck_score", 0)))
                if v.get("label_status") != "name_verified":
                    # 0.82 retains a reviewed set of legible lower-confidence
                    # variants (e.g. 只/需/立/文/图) that were previously sent
                    # to the font fallback despite being usable handwriting.
                    if quality < 0.82:
                        continue
                    # An isolated horizontal dash is often read as 一 by the
                    # recognizer; these candidates are too ambiguous to reuse.
                    if ch == "一":
                        continue
                    if not (0.78 * mh <= v["height"] <= 1.32 * mh):
                        continue
                    if not (0.75 * mw <= v["width"] <= 1.25 * mw):
                        continue
                    if not (0.13 <= f.get("ink_density", 0.25) <= 0.46):
                        continue
                    if not (0.043 <= f.get("stroke_width_ratio", 0.07) <= 0.10):
                        continue
                    if not (0.52 <= f.get("aspect", 0.88) <= 1.35):
                        continue
                    # Bad slices concentrate all ink in the top/bottom band
                    # (e.g. the old source-02-L00-C020 fragment of 的 with
                    # centroid_y=.285). Reject abnormal vertical mass centre.
                    if not (0.37 <= f.get("centroid_y", 0.55) <= 0.73):
                        continue
            elif is_ascii_word_char(ch):
                pass
            else:
                continue  # punctuation is drawn through the style fallback
            pools[ch].append(v)
        for ch in pools:
            pools[ch].sort(key=lambda v: (-float(v.get("selfcheck_score_refined", v.get("selfcheck_score", 0))), -v["height"] * v["width"]))
        self.pools: dict[str, list[dict[str, Any]]] = dict(pools)
        self.allowed_ids: set[str] = {v["glyph_id"] for vs in self.pools.values() for v in vs}
        # The two names were hand-verified; use the cleaner high-resolution
        # source-04 versions whenever available.
        for ch in "彭锂瀚":
            if ch in self.pools:
                hi = [v for v in self.pools[ch] if v["source_id"] == "source-04"]
                if hi:
                    self.pools[ch] = hi
        # Effective reusable pool after the handwritten-name source preference.
        self.allowed_ids = {v["glyph_id"] for vs in self.pools.values() for v in vs}
        self._deques: dict[str, deque] = {}
        self._glyph_uses: Counter = Counter()
        self._last_metrics: dict[str, float] | None = None
        self._last_variant: dict[str, str | None] = {}
        self._alpha_cache: dict[str, np.ndarray] = {}
        self._font_cache: dict[tuple[str, str], np.ndarray] = {}
        self._font_supported: dict[str, set[int]] = {}
        self.phrase_index = self._build_phrase_index()
        self.synth_count = 0
        self.real_count = 0
        self.unresolved: list[str] = []
        self._font_ref_h: dict[str, float] = {}

    def _build_phrase_index(self) -> dict[str, list[tuple[str, ...]]]:
        """Map observed contiguous real phrases (2..6 chars) to their variant ids."""
        line_entries: dict[tuple[str, int], dict[int, dict[str, Any]]] = defaultdict(dict)
        for v in self.accepted:
            if v["glyph_id"] not in self.allowed_ids:
                continue
            # Include all text-verified variants for phrase candidates, not only
            # the top-quality pool; this preserves real co-occurring shapes.
            if v.get("line_index") is not None and v.get("seq_index") is not None:
                line_entries[(v["source_id"], int(v["line_index"]))][int(v["seq_index"])] = v
        idx: dict[str, list[tuple[str, ...]]] = defaultdict(list)
        for lt in self.meta.get("line_texts", []):
            key = (lt["source"], int(lt["line_index"]))
            text = "".join(lt["text"].split())
            emap = line_entries.get(key, {})
            for start in range(len(text)):
                if start not in emap or emap[start]["ch"] != text[start]:
                    continue
                ids: list[str] = []
                chars: list[str] = []
                for j in range(start, min(len(text), start + 6)):
                    v = emap.get(j)
                    if v is None or v["ch"] != text[j]:
                        break
                    ids.append(v["glyph_id"])
                    chars.append(text[j])
                    if len(ids) >= 2:
                        key_s = "".join(chars)
                        idx[key_s].append(tuple(ids))
            # dedupe while keeping order
        for k in list(idx):
            seen: set[tuple[str, ...]] = set()
            uniq = []
            for t in idx[k]:
                if t not in seen:
                    seen.add(t)
                    uniq.append(t)
            # prefer chains whose glyph crops passed the stricter size gate
            uniq.sort(
                key=lambda ids: -sum(
                    float(self.variants[i].get("selfcheck_score_refined", self.variants[i].get("selfcheck_score", 0))) if i in self.variants else -1 for i in ids
                )
            )
            idx[k] = uniq
        return dict(idx)

    def _load_alpha(self, v: dict[str, Any]) -> np.ndarray:
        if v["glyph_id"] not in self._alpha_cache:
            im = cv2.imdecode(
                np.fromfile(str(self.pdir / v.get("png_refined", v["png"])), dtype=np.uint8), cv2.IMREAD_UNCHANGED
            )
            if im is None or im.ndim != 3 or im.shape[2] != 4:
                raise ValueError(f"Cannot read RGBA variant {v['png']}")
            self._alpha_cache[v["glyph_id"]] = im[:, :, 3].astype(np.float32) / 255.0
        return self._alpha_cache[v["glyph_id"]]

    def _next_variant(self, ch: str) -> dict[str, Any]:
        pool = self.pools[ch]
        # Top 10 by isolated OCR confidence are enough variety and less noisy.
        pool = pool[: min(10, len(pool))]
        q = self._deques.get(ch)
        if q is None or len(q) == 0:
            arr = list(range(len(pool)))
            self.rng.shuffle(arr)
            # avoid an exact repeat across cycle boundary
            if len(arr) > 1 and pool[arr[0]]["glyph_id"] == self._last_variant.get(ch):
                arr[0], arr[1] = arr[1], arr[0]
            q = deque(arr)
            self._deques[ch] = q
        ix = q.popleft()
        v = pool[ix]
        self._last_variant[ch] = v["glyph_id"]
        return v

    def _observe_entry(self, entry: dict[str, Any]) -> None:
        """Remember local pen metrics so adjacent real glyphs agree in weight."""
        if entry.get("glyph_id"):
            self._glyph_uses[entry["glyph_id"]] += 1
        self._last_metrics = {
            "h": float(entry["height"]),
            "sw": float(entry.get("rendered_stroke_px", self.stroke_px)),
            "co": float(entry.get("center_offset_ratio", 0.0)),
            "ink": float(entry.get("ink_mean", float(np.mean(self.ink_rgb)))),
        }
        self._last_variant[entry["ch"]] = entry.get("glyph_id")

    def _pick_joint(self, ch: str) -> dict[str, Any]:
        """Joint neighbour scoring: pen width, ink, height, baseline + diversity.

        Candidate pools are small (<=14).  The score uses the previously
        chosen item as a local line context, penalises over-used templates and
        keeps a little stochasticity so the same character is not repeated
        identically.  The actual baseline offset of the chosen real sample is
        preserved by render_document().
        """
        pool = self.pools[ch][: min(14, len(self.pools[ch]))]
        desired_ratio = float(np.clip(self.rng.gauss(1.0, 0.075 * self.variation_scale), 0.86, 1.17))
        scored: list[tuple[float, dict[str, Any]]] = []
        for v in pool:
            sid = v["source_id"]
            scale = self.base_h / max(1.0, self.source_med_h.get(sid, v["height"]))
            h = float(v["height"]) * scale
            f = v.get("features", {})
            sw = float(f.get("stroke_width_px", self.stroke_px)) * scale
            ink = self.ink_by_source.get(sid, float(np.mean(self.ink_rgb)))
            co = float(v.get("cell_center_offset_ratio") or 0.0)
            q = float(v.get("selfcheck_score_refined", v.get("selfcheck_score", 0.0)))
            score = (
                abs(h / self.base_h - desired_ratio) * 1.15
                + abs(sw / max(0.5, self.stroke_px) - 1.0) * 1.15
                + self._glyph_uses.get(v["glyph_id"], 0) * 0.14
                + (0.85 if v["glyph_id"] == self._last_variant.get(ch) else 0.0)
                + max(0.0, 0.95 - q) * 1.1
            )
            if self._last_metrics is not None:
                lm = self._last_metrics
                score += (
                    0.28 * abs(h - lm["h"]) / self.base_h
                    + 0.30 * abs(sw - lm["sw"]) / max(0.5, self.stroke_px)
                    + 0.28 * abs(co - lm["co"])
                    + 0.12 * abs(ink - lm["ink"]) / 30.0
                )
            scored.append((score, v))
        scored.sort(key=lambda x: x[0])
        k = min(3, len(scored))
        # Exponential-ish rank weighting among the top few keeps natural
        # multi-version variety without picking a poor outlier.
        weights = [max(0.05, 1.0 - j * 0.34) for j in range(k)]
        return self.rng.choices([x[1] for x in scored[:k]], weights=weights, k=1)[0]

    def real_entry(self, v: dict[str, Any], stage: str) -> dict[str, Any]:
        ch = v["ch"]
        alpha = self._load_alpha(v).copy()
        mh = self.source_med_h.get(v["source_id"], v["height"])
        s = self.base_h / max(1.0, mh)
        s *= 1.0 + self.rng.gauss(0.012, 0.012) * self.variation_scale
        nw, nh = max(1, int(round(alpha.shape[1] * s))), max(1, int(round(alpha.shape[0] * s)))
        alpha = cv2.resize(alpha, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        alpha = _adjust_stroke(alpha, self.stroke_gain)
        theta = max(-2.0, min(2.0, self.rng.gauss(0.0, 0.50 * self.rotation_scale)))
        alpha = _rotate_alpha(alpha, theta)
        alpha = np.clip(alpha, 0, 1).astype(np.float32)
        self.real_count += 1
        return {
            "ch": ch,
            "alpha": alpha,
            "width": int(alpha.shape[1]),
            "height": int(alpha.shape[0]),
            "provenance": stage,
            "glyph_id": v["glyph_id"],
            "source_id": v["source_id"],
            "label_status": v.get("label_status"),
            "selfcheck_score": v.get("selfcheck_score"),
            "rotation_deg": round(theta, 2),
            "center_offset_ratio": float(v.get("cell_center_offset_ratio") or 0.0),
            "rendered_stroke_px": float(v.get("features", {}).get("stroke_width_px", self.stroke_px)) * (self.base_h / max(1.0, self.source_med_h.get(v["source_id"], v["height"]))),
            "ink_mean": self.ink_by_source.get(v["source_id"], float(np.mean(self.ink_rgb))),
        }

    def synthesize(self, ch: str) -> dict[str, Any]:
        """Draw an unseen glyph with the personal-style conditional stroke model.

        No font is loaded or rasterised for final pages.  Han structure comes
        from public stroke-centreline data; the ink body, pressure/taper,
        slant, height variation and micro-wobble come from the measured peng
        profile.  Digits/Latin/punctuation missing from real samples use small
        built-in pen centre-lines passed through the same renderer.
        """
        if ch == " ":
            raise ValueError("Space is not a visible glyph")
        entry = self.stroke_model.synthesize(
            ch, self.base_h, self.stroke_px, self.rng,
            char_scale=self.char_scale,
            variation_scale=self.variation_scale,
            rotation_scale=self.rotation_scale,
        )
        if entry is None:
            self.unresolved.append(ch)
            raise RuntimeError(
                f"Unresolved glyph U+{ord(ch):04X} {ch!r}: no local stroke structure. "
                "Refusing to silently drop it or substitute a printed font."
            )
        entry["alpha"] = _adjust_stroke(entry["alpha"], self.stroke_gain)
        self.synth_count += 1
        return entry

    def choose_cells(self, cells: list[dict[str, Any]]) -> None:
        chars = [c for c in cells if c["kind"] == "char"]
        i = 0
        while i < len(chars):
            ch = chars[i]["ch"]
            taken: tuple[str, ...] | None = None
            # P1: longest observed real contiguous phrase, never across paragraphs.
            for L in range(6, 1, -1):
                if i + L > len(chars):
                    continue
                if len({c["para"] for c in chars[i : i + L]}) != 1:
                    continue
                key = "".join(c["ch"] for c in chars[i : i + L])
                if key in self.phrase_index:
                    options = self.phrase_index[key]
                    taken = self.rng.choice(options[: min(5, len(options))])
                    break
            if taken:
                for j, gid in enumerate(taken):
                    v = self.variants.get(gid)
                    if v is None or not v.get("accepted_for_reuse"):
                        break
                    chars[i + j]["entry"] = self.real_entry(v, "P1_real_phrase")
                    self._observe_entry(chars[i + j]["entry"])
                else:
                    i += len(taken)
                    continue
            # P2: a real single glyph, cycling variants without an immediate repeat.
            if ch in self.pools and self.pools[ch]:
                v = self._pick_joint(ch)
                chars[i]["entry"] = self.real_entry(v, "P2_real_single")
            else:
                chars[i]["entry"] = self.synthesize(ch)
            self._observe_entry(chars[i]["entry"])
            i += 1
        for c in cells:
            if c["kind"] == "space":
                c["width"] = self.spacing_px * 1.1


def _paper_background(width: int, height: int, base_rgb: list[int], rule_rgb: list[int], ruled: bool, top: float, baseline: float, pitch: float, rng: random.Random) -> np.ndarray:
    base = np.array(base_rgb, dtype=np.float32).reshape(1, 1, 3)
    noise = np.random.default_rng(rng.randint(0, 2**31 - 1)).normal(0, 1.1, (height, width, 1)).astype(np.float32)
    low = cv2.GaussianBlur(noise[:, :, 0], (0, 0), 22.0)
    paper = base + noise * 0.55 + low[:, :, None] * 2.2
    # gentle top-to-bottom illumination drift (far smaller than the real photos)
    yy = np.linspace(-1.2, 1.2, height, dtype=np.float32)[:, None, None]
    paper = paper + yy
    paper = np.clip(paper, 0, 255).astype(np.uint8)
    if ruled:
        pil = Image.fromarray(paper)
        d = ImageDraw.Draw(pil, "RGBA")
        y = baseline + 3.0
        while y < height - 30:
            # Very light ruled guide, visually behind the ink.
            x = 36
            while x < width - 36:
                d.line([(x, int(round(y))), (min(width - 36, x + 4), int(round(y)))], fill=(*rule_rgb, 62), width=1)
                x += 10
            y += pitch
        paper = np.asarray(pil, dtype=np.uint8)
    return paper


def _paste_alpha(dst: np.ndarray, a: np.ndarray, x: int, y: int) -> None:
    h, w = a.shape
    H, W = dst.shape
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    src = a[y0 - y : y1 - y, x0 - x : x1 - x]
    dst[y0:y1, x0:x1] = np.maximum(dst[y0:y1, x0:x1], src)


def _draw_ligature(alpha_canvas: np.ndarray, p1: dict[str, Any], p2: dict[str, Any], stroke_px: float) -> None:
    H, W = alpha_canvas.shape
    x0 = p1["x"] + p1["width"] * 0.84
    y0 = p1["y"] + p1["height"] * 0.79
    x1 = p2["x"] + p2["width"] * 0.16
    y1 = p2["y"] + p2["height"] * 0.43
    dx, dy = x1 - x0, y1 - y0
    cx, cy = x0 + dx * 0.46, y0 + dy * 0.78
    ts = np.linspace(0, 1, 26, dtype=np.float32)
    pts = np.stack(
        [
            (1 - ts) ** 2 * x0 + 2 * (1 - ts) * ts * cx + ts**2 * x1,
            (1 - ts) ** 2 * y0 + 2 * (1 - ts) * ts * cy + ts**2 * y1,
        ],
        axis=1,
    )
    tmp = np.zeros((H, W), dtype=np.uint8)
    cv2.polylines(tmp, [np.round(pts).astype(np.int32)], False, 255, thickness=max(1, int(round(stroke_px * 0.54))), lineType=cv2.LINE_AA)
    # Fade the connector so it reads as a quick pen exit, not a dark wire.
    link = tmp.astype(np.float32) / 255.0 * 0.72
    alpha_canvas[:] = np.maximum(alpha_canvas, link)


def render_document(
    profile: str,
    text: str,
    out_dir: Path,
    *,
    cursive: float = 0.30,
    paper: str = "plain",
    page_mode: str = "auto",
    fixed_height: int = 2300,
    seed: int = 20261217,
    indent_first_paragraph: bool = False,
    task_name: str | None = None,
) -> dict[str, Any]:
    t0 = time.time()
    pdir = profile_dir(profile)
    feedback = read_json(pdir / "feedback.json", {"feedback_history": [], "overrides": {}})
    factory = GlyphFactory(profile, seed, cursive, feedback)
    paragraphs = split_paragraphs(text)
    if not paragraphs:
        raise ValueError("Input text is empty")
    cells = make_cells(paragraphs)
    factory.choose_cells(cells)
    if not cells:
        raise ValueError("Input text is empty")
    cells[0]["_indent_px"] = factory.indent_chars * factory.base_w
    page_width = 1646
    left_margin, right_margin, top_margin, bottom_margin = 130, 90, 145, 145
    layout = layout_pages(
        cells,
        page_width=page_width,
        page_height=None if page_mode == "auto" else fixed_height,
        left_margin=left_margin,
        right_margin=right_margin,
        top_margin=top_margin,
        bottom_margin=bottom_margin,
        base_h=factory.base_h,
        line_pitch=factory.line_pitch,
        spacing_px=factory.spacing_px,
        indent_chars=factory.indent_chars,
        indent_first_paragraph=indent_first_paragraph,
    )
    auto_crop = None
    if page_mode == "auto":
        # Crop unused right-hand whitespace on short notes so the phrase is
        # large in the delivered card, while keeping full pixel scale.
        xs0 = [pc["x"] for pg in layout["pages"] for ln in pg["lines"] for pc in ln["placed"]]
        xs1 = [pc["x"] + pc["width"] for pg in layout["pages"] for ln in pg["lines"] for pc in ln["placed"]]
        if xs0 and xs1:
            crop_left = max(0, int(math.floor(min(xs0))) - 120)
            crop_right = min(page_width, int(math.ceil(max(xs1))) + 120)
            if crop_right > crop_left + 160:
                for pg in layout["pages"]:
                    pg["width"] = crop_right - crop_left
                    for ln in pg["lines"]:
                        for pc in ln["placed"]:
                            pc["x"] = round(pc["x"] - crop_left, 2)
                        ln["x_end"] = round(ln["x_end"] - crop_left, 2)
                auto_crop = {"left": crop_left, "right": crop_right, "new_width": crop_right - crop_left}
                layout["page_width"] = crop_right - crop_left
    out_dir.mkdir(parents=True, exist_ok=True)
    # Only remove previous generated artifacts in this explicit output directory.
    for pat in ("page-*.png", "*.pdf", "manifest.json", "ocr_report.json", "preview.png"):
        for old in out_dir.glob(pat):
            if old.is_file():
                old.unlink()
    all_pages: list[dict[str, Any]] = []
    png_files: list[Path] = []
    rng = random.Random(seed + 101)
    prov_counts = Counter()
    ligatures: list[dict[str, Any]] = []
    stroke_px = factory.stroke_px
    for page in layout["pages"]:
        W, H = page["width"], page["height"]
        ruled = paper == "ruled"
        bg = _paper_background(
            W, H, factory.defaults.get("paper_rgb", [246, 244, 236]),
            factory.defaults.get("rule_rgb", [190, 184, 170]), ruled,
            top_margin, top_margin + factory.base_h, factory.line_pitch, rng,
        )
        ink_a = np.zeros((H, W), dtype=np.float32)
        placements: list[dict[str, Any]] = []
        for line in page["lines"]:
            local_placed = []
            for pc in line["placed"]:
                e = pc["entry"]
                alpha = e["alpha"]
                # A measured small bottom-line scatter; no random glyph flipping.
                dy = float(np.clip(rng.gauss(0.0, 1.5 * factory.variation_scale), -4.2, 4.2)) if factory.variation_scale > 0 else 0.0
                if is_han(pc["ch"]) or pc["ch"].isalnum():
                    # Preserve the original glyph's measured vertical centre
                    # relative to its source line.  This replaces the old
                    # "every glyph bottom = baseline" rule that made naturally
                    # high/small variants look like floating characters.
                    co = float(e.get("center_offset_ratio", 0.0))
                    line_center = line["baseline"] - factory.base_h / 2.0
                    y = int(round(line_center + co * factory.base_h + dy - e["height"] / 2.0))
                else:
                    y = int(round(line["baseline"] + dy - e["height"] * 0.88))
                x = int(round(pc["x"]))
                _paste_alpha(ink_a, alpha, x, y)
                rec = {
                    "ch": pc["ch"], "x": x, "y": y, "width": int(e["width"]), "height": int(e["height"]),
                    "provenance": e["provenance"], "glyph_id": e.get("glyph_id"), "source_id": e.get("source_id"),
                    "font": e.get("font"), "rotation_deg": e.get("rotation_deg"),
                    "stroke_model": e.get("stroke_model"), "structure_source": e.get("structure_source"),
                    "stroke_count": e.get("stroke_count"), "center_offset_ratio": e.get("center_offset_ratio", 0.0),
                }
                placements.append(rec)
                local_placed.append(rec)
                prov_counts[e["provenance"]] += 1
            # Sparse crossing-character hairlines inside a line only.
            if factory.cursive > 0.08 and len(local_placed) > 2:
                candidates = []
                for a, b in zip(local_placed, local_placed[1:]):
                    if not (is_han(a["ch"]) and is_han(b["ch"])):
                        continue
                    gap = b["x"] - (a["x"] + a["width"])
                    if -0.12 * factory.base_w <= gap <= 0.60 * factory.base_w and b["x"] > a["x"]:
                        candidates.append((a, b))
                rng.shuffle(candidates)
                p_join = 0.075 * (factory.cursive / 0.30)
                # Sparse but reliable: for a normal paragraph guarantee at
                # least one hairline when there are enough eligible pairs,
                # rather than letting RNG luck turn the cursive test into 0.
                if len(candidates) >= 8:
                    n_join = max(1, min(len(candidates), int(round(len(candidates) * p_join))))
                    chosen = candidates[:n_join]
                else:
                    chosen = [candidates[0]] if candidates and rng.random() < p_join * len(candidates) else []
                for a, b in chosen:
                    _draw_ligature(ink_a, a, b, stroke_px)
                    ligatures.append({"page": page["page_index"], "from_ch": a["ch"], "to_ch": b["ch"]})
        a = np.clip(ink_a, 0, 1)
        ink = np.array(factory.ink_rgb, dtype=np.float32).reshape(1, 1, 3)
        comp = (bg.astype(np.float32) * (1 - a[:, :, None]) + ink * a[:, :, None]).clip(0, 255).astype(np.uint8)
        png = out_dir / f"page-{page['page_index']:03d}.png"
        cv2.imencode(".png", cv2.cvtColor(comp, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_PNG_COMPRESSION, 6])[1].tofile(str(png))
        png_files.append(png)
        # transparent writing-only PNG (ink alpha on transparent canvas)
        rgba = np.dstack([np.broadcast_to(factory.ink_rgb, (*a.shape, 3)).astype(np.uint8), np.clip(a * 255, 0, 255).astype(np.uint8)])
        cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA), [cv2.IMWRITE_PNG_COMPRESSION, 6])[1].tofile(
            str(out_dir / f"page-{page['page_index']:03d}-ink.png")
        )
        all_pages.append(
            {
                "page_index": page["page_index"],
                "width": W,
                "height": H,
                "png": png.name,
                "ink_png": f"page-{page['page_index']:03d}-ink.png",
                "n_lines": len(page["lines"]),
                "placements": placements,
                "text": "".join(p["ch"] for p in placements),
            }
        )
    if len(all_pages) == 1:
        shutil.copyfile(png_files[0], out_dir / "output.png")
    # A compact preview for reports (not a source sample).
    previews = []
    for p in png_files:
        im = Image.open(p).convert("RGB")
        w = 620
        im = im.resize((w, max(1, int(im.height * w / im.width))), Image.Resampling.LANCZOS)
        previews.append(im)
    if previews:
        gap = 18
        sheet = Image.new("RGB", (sum(im.width for im in previews) + gap * (len(previews) + 1), max(im.height for im in previews) + gap * 2), (230, 228, 222))
        x = gap
        for im in previews:
            sheet.paste(im, (x, gap))
            x += im.width + gap
        sheet.save(out_dir / "preview.png")
    total_chars = sum(prov_counts.values())
    content_chars = [c["ch"] for c in cells if c["kind"] == "char" and not c["ch"].isspace()]
    unique_chars = list(dict.fromkeys(content_chars))
    content_instances = [p["ch"] for pg in all_pages for p in pg["placements"] if is_han(p["ch"]) or p["ch"].isalnum()]
    content_unique = list(dict.fromkeys(content_instances))
    real_tokens = prov_counts.get("P1_real_phrase", 0) + prov_counts.get("P2_real_single", 0)
    real_instances = [p["ch"] for pg in all_pages for p in pg["placements"] if str(p["provenance"]).startswith(("P1_", "P2_"))]
    real_content_instances = [p["ch"] for pg in all_pages for p in pg["placements"] if str(p["provenance"]).startswith(("P1_", "P2_")) and (is_han(p["ch"]) or p["ch"].isalnum())]
    real_unique = set(real_instances)
    real_content_unique = set(real_content_instances)
    normalized = normalize_for_compare(text)
    rendered_norm = normalize_for_compare("".join("".join(pg["text"].split()) for pg in all_pages))
    integrity = rendered_norm == normalized
    expected_exact = "".join(c for c in text.replace("\\", "") if not c.isspace())
    rendered_exact = "".join("".join(pg["text"].split()) for pg in all_pages)
    integrity_exact = expected_exact == rendered_exact
    out_of_bounds = []
    for pg in all_pages:
        for p in pg["placements"]:
            if p["x"] < 0 or p["y"] < 0 or p["x"] + p["width"] > pg["width"] or p["y"] + p["height"] > pg["height"]:
                out_of_bounds.append({"page": pg["page_index"], "ch": p["ch"], "x": p["x"], "y": p["y"], "w": p["width"], "h": p["height"]})
    manifest = {
        "schema_version": 2,
        "profile_id": profile,
        "task_name": task_name or out_dir.name,
        "generated_at": utc_now(),
        "input_text": text,
        "normalized_text": normalized,
        "normalized_text_sha256": hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        "text_integrity": {
            "layout_characters_expected": len(expected_exact),
            "layout_characters_rendered": len(rendered_exact),
            "exact_normalized_match": bool(integrity),
            "exact_with_punctuation_match": bool(integrity_exact),
            "out_of_page_bounds": out_of_bounds,
            "note": "This checks the render manifest against the input; independent OCR readability is in ocr_report.json.",
        },
        "settings": {
            "cursive_requested": cursive,
            "cursive_effective": factory.cursive,
            "seed": seed,
            "paper": paper,
            "page_mode": page_mode,
            "page_width": page_width,
            "auto_crop": auto_crop,
            "fixed_page_height": fixed_height if page_mode != "auto" else None,
            "base_char_height_px": round(factory.base_h, 2),
            "base_char_width_px": round(factory.base_w, 2),
            "line_pitch_px": round(factory.line_pitch, 2),
            "spacing_ratio": round(factory.spacing_ratio, 4),
            "indent_chars": factory.indent_chars,
            "stroke_gain": factory.stroke_gain,
            "feedback_overrides": factory.overrides,
        },
        "glyph_coverage": {
            "total_non_space_glyph_instances": total_chars,
            "unique_non_space_characters": len(unique_chars),
            "real_instances": real_tokens,
            "real_instance_coverage": round(real_tokens / max(1, total_chars), 4),
            "real_unique_characters": len(real_unique),
            "real_unique_coverage": round(len(real_unique) / max(1, len(unique_chars)), 4),
            "content_instances_han_alnum": len(content_instances),
            "real_content_instances": len(real_content_instances),
            "real_content_instance_coverage": round(len(real_content_instances) / max(1, len(content_instances)), 4),
            "unique_content_characters_han_alnum": len(content_unique),
            "real_unique_content_characters": len(real_content_unique),
            "real_unique_content_coverage": round(len(real_content_unique) / max(1, len(content_unique)), 4),
            "fallback_content_instances": len(content_instances) - len(real_content_instances),
            "fallback_content_unique_characters": len([c for c in content_unique if c not in real_content_unique]),
            "provenance_counts": dict(prov_counts),
            "unseen_unique_characters": [c for c in unique_chars if c not in real_unique],
            "unseen_unique_content_characters": [c for c in content_unique if c not in real_content_unique],
        },
        "style": {
            "ligature_count": len(ligatures),
            "ligature_edges": ligatures,
            "cursive_realization": "real semi-cursive variants + personal-style conditional pen-stroke model (no font rasterization) + sparse ligatures",
        },
        "pages": all_pages,
        "outputs": {"pdf": "handwriting.pdf", "preview": "preview.png"},
        "timing_s": None,
    }
    # PDF (pages embedded losslessly as PNG).
    if build_pdf is not None:
        build_pdf(out_dir / "handwriting.pdf", png_files)
    else:
        manifest["outputs"]["pdf"] = None
    manifest["timing_s"] = {"generation": round(time.time() - t0, 2)}
    write_json(out_dir / "manifest.json", manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate natural Chinese handwriting pages from a personal profile.")
    ap.add_argument("--profile", default="peng")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--text")
    src.add_argument("--text-file")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cursive", type=float, default=0.30)
    ap.add_argument("--paper", choices=["plain", "ruled"], default="plain")
    ap.add_argument("--page-mode", choices=["auto", "fixed"], default="auto")
    ap.add_argument("--page-height", type=int, default=2300)
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--indent-first", action="store_true")
    ap.add_argument("--task-name")
    args = ap.parse_args(argv)
    text = args.text if args.text is not None else Path(args.text_file).read_text(encoding="utf-8")
    manifest = render_document(
        args.profile, text, Path(args.out).resolve(),
        cursive=args.cursive, paper=args.paper, page_mode=args.page_mode,
        fixed_height=args.page_height, seed=args.seed,
        indent_first_paragraph=args.indent_first, task_name=args.task_name,
    )
    cov = manifest["glyph_coverage"]
    print(json.dumps({
        "out": str(Path(args.out).resolve()),
        "pages": len(manifest["pages"]),
        "integrity": manifest["text_integrity"]["exact_normalized_match"],
        "coverage": cov,
        "ligatures": manifest["style"]["ligature_count"],
    }, ensure_ascii=False, indent=2))
    ok = (
        manifest["text_integrity"]["exact_normalized_match"]
        and manifest["text_integrity"]["exact_with_punctuation_match"]
        and not manifest["text_integrity"].get("out_of_page_bounds")
    )
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
