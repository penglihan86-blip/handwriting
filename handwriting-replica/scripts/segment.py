#!/usr/bin/env python3
"""Stage 2: align curated OCR lines to word boxes and cut real glyph variants.

PP-OCRv5-Server returns a box per OCR character.  Its raw output contains a
small number of recognition errors, so the supervised lines were reviewed once
against the photographs (annotations/curated_transcripts.json).  We align that
correct text back to the original boxes with edit distance; we never invent a
glyph image for a character that has no detected box.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from common import (
    char_dir_name,
    file_manifest,
    profile_dir,
    read_json,
    sha256_file,
    utc_now,
    write_json,
)


def edit_alignment(a: str, b: str) -> list[tuple[str | None, str | None]]:
    """Needleman-Wunsch alignment; returns paired (curated, ocr) characters."""
    a = "".join(a.split())
    b = "".join(b.split())
    n, m = len(a), len(b)
    dp = np.zeros((n + 1, m + 1), dtype=np.int32)
    dp[:, 0] = np.arange(n + 1)
    dp[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        ai = a[i - 1]
        for j in range(1, m + 1):
            sub = dp[i - 1, j - 1] + (0 if ai == b[j - 1] else 1)
            dp[i, j] = min(sub, dp[i - 1, j] + 1, dp[i, j - 1] + 1)
    pairs: list[tuple[str | None, str | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i, j] == dp[i - 1, j - 1] + (0 if a[i - 1] == b[j - 1] else 1):
            pairs.append((a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif i > 0 and dp[i, j] == dp[i - 1, j] + 1:
            pairs.append((a[i - 1], None))
            i -= 1
        else:
            pairs.append((None, b[j - 1]))
            j -= 1
    pairs.reverse()
    return pairs


def _keep_row_support(soft: np.ndarray, typical_height: float) -> np.ndarray:
    """Drop ink runs from neighbouring lines that leaked into an OCR box.

    The recognizer returns a full-height column for each character, so on
    slanted/photographed pages a column can contain pieces of the line above
    or below.  A real glyph is normally one vertical ink cluster.  If the
    complete span fits 1.48x the measured typical glyph height (``二`` with a
    large gap between its two strokes is the canonical case), all of it is
    kept.  Otherwise only the cluster nearest the box's centre is retained.
    Small gaps inside a cluster are bridged before this choice.
    """
    row = soft.sum(axis=1)
    support = row > max(0.015, float(row.max()) * 0.018)
    ids = np.where(support)[0]
    if ids.size == 0:
        return np.zeros_like(soft)
    if ids[-1] - ids[0] + 1 <= typical_height * 1.48:
        mask = np.zeros(len(row), dtype=bool)
        mask[ids[0] : ids[-1] + 1] = True
        return soft * mask[:, None]
    merge_gap = max(2, int(round(typical_height * 0.10)))
    groups: list[tuple[int, int]] = []
    a = b = int(ids[0])
    for k in ids[1:]:
        k = int(k)
        if k - b - 1 <= merge_gap:
            b = k
        else:
            groups.append((a, b))
            a = b = k
    groups.append((a, b))
    centre = (soft.shape[0] - 1) / 2.0
    score = []
    for a, b in groups:
        mass = float(row[a : b + 1].sum())
        dist = abs((a + b) / 2.0 - centre)
        score.append(mass / (1.0 + (dist / max(1.0, typical_height * 0.25)) ** 2))
    a, b = groups[int(np.argmax(score))]
    return soft * (np.arange(len(row)) >= max(0, a - 1))[:, None] * (np.arange(len(row)) <= min(len(row) - 1, b + 1))[:, None]


def cut_quad(
    alpha: np.ndarray,
    poly_global: list[list[float]],
    offset: tuple[int, int],
    typical_height: float | None = None,
) -> tuple[np.ndarray, list[int]] | None:
    """Mask alpha with the OCR quadrilateral and return tight native alpha + bbox."""
    ox, oy = offset
    pts = np.array([[float(x) - ox, float(y) - oy] for x, y in poly_global], dtype=np.float32)
    h, w = alpha.shape
    x0 = max(0, int(np.floor(pts[:, 0].min())) - 2)
    y0 = max(0, int(np.floor(pts[:, 1].min())) - 2)
    x1 = min(w, int(np.ceil(pts[:, 0].max())) + 2)
    y1 = min(h, int(np.ceil(pts[:, 1].max())) + 2)
    if x1 <= x0 or y1 <= y0:
        return None
    local = pts - np.array([x0, y0], dtype=np.float32)
    poly_mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
    cv2.fillPoly(poly_mask, [np.round(local).astype(np.int32)], 255)
    crop = alpha[y0:y1, x0:x1].astype(np.float32) / 255.0
    crop *= poly_mask.astype(np.float32) / 255.0
    # Slight enlargement of the OCR quadrilateral captures antialiasing that
    # sits on the polygon edge, without accepting ink from the next character.
    edge = cv2.dilate(poly_mask, np.ones((3, 3), np.uint8), iterations=1) > 0
    base = alpha[y0:y1, x0:x1].astype(np.float32) / 255.0
    soft = np.where(crop > 0, crop, np.where(edge & (base > 0.42), base, 0.0))
    if typical_height is not None and typical_height > 10:
        soft = _keep_row_support(soft, typical_height)
    ys, xs = np.where(soft > 0.30)
    if xs.size == 0:
        return None
    tx0, tx1 = max(0, xs.min() - 1), min(soft.shape[1], xs.max() + 2)
    ty0, ty1 = max(0, ys.min() - 1), min(soft.shape[0], ys.max() + 2)
    tight = soft[ty0:ty1, tx0:tx1]
    if tight.shape[0] < 4 or tight.shape[1] < 2:
        return None
    return tight, [int(x0 + tx0 + ox), int(y0 + ty0 + oy), int(x0 + tx1 + ox), int(y0 + ty1 + oy)]


def save_glyph(path: Path, alpha: np.ndarray, ink_rgb: list[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = np.broadcast_to(np.array(ink_rgb, dtype=np.float32).reshape(1, 1, 3), (*alpha.shape, 3))
    rgba = np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), np.clip(alpha * 255, 0, 255).astype(np.uint8)])
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA))
    if not ok:
        raise RuntimeError(f"failed to encode {path}")
    buf.tofile(str(path))


def _width_weight(ch: str) -> float:
    if ch == " ":
        return 0.05
    if ch in "，。；：、,.!?;:'\"“”‘’（）()《》〈〉【】[]-—–…":
        return 0.42
    if ch.isascii() and ch.isalnum():
        return 0.72
    return 1.0


def segment_line_strip(strip_u8: np.ndarray, tokens: list[str], typical_height: float) -> list[tuple[int, int, np.ndarray, int, int] | None]:
    """Partition a deskewed single-line alpha strip into len(tokens) cells.

    A Viterbi pass chooses low-ink cut columns while preferring measured-like
    character widths.  This is independent of the recognizer's crude
    axis-aligned word rectangles and is what makes the cut-outs usable.
    """
    n_tok = len(tokens)
    if n_tok == 0:
        return []
    a = strip_u8.astype(np.float32) / 255.0
    # The detector's quad is deliberately generous vertically and, on dense
    # pages, contains fragments of the next line.  After deskewing, the
    # recognised line is centred in the strip; retain a band of ~1.46x the
    # measured typical glyph height around that centre.
    H = a.shape[0]
    half = 0.73 * float(typical_height)
    cy = (H - 1) / 2.0
    y0 = max(0, int(np.floor(cy - half)))
    y1 = min(H, int(np.ceil(cy + half)) + 1)
    a = a[y0:y1]
    if float(a.sum()) <= 0:
        return [None] * n_tok
    col = a.sum(axis=0).astype(np.float64)
    xs = np.where(col > 0.025)[0]
    if xs.size < 2:
        return [None] * n_tok
    x_start, x_stop = int(xs[0]), int(xs[-1]) + 1  # exclusive stop
    total_w = x_stop - x_start
    weights = np.array([_width_weight(c) for c in tokens], dtype=np.float64)
    scale = total_w / float(weights.sum())
    w_i = weights * scale
    if n_tok == 1:
        cell = a[:, x_start:x_stop]
        yy, xx = np.where(cell > 0.30)
        if xx.size < 2:
            return [None]
        cx0, cx1 = max(0, int(xx.min()) - 1), min(cell.shape[1], int(xx.max()) + 2)
        cy0, cy1 = max(0, int(yy.min()) - 1), min(cell.shape[0], int(yy.max()) + 2)
        return [(x_start + cx0, x_start + cx1, cell[cy0:cy1, cx0:cx1].copy(), int(y0 + cy0), int(y0 + cy1))]

    # Candidate end positions for token k around its expected cumulative end.
    cum = np.cumsum(w_i)
    mean_w = total_w / n_tok
    candidates: list[np.ndarray] = [np.array([x_start], dtype=np.int32)]
    for k in range(1, n_tok):
        exp = x_start + cum[k - 1]
        radius = max(5.0, mean_w * 0.62)
        lo = max(x_start + 2, int(round(exp - radius)))
        hi = min(x_stop - 2, int(round(exp + radius)))
        candidates.append(np.arange(lo, hi + 1, dtype=np.int32))
    candidates.append(np.array([x_stop], dtype=np.int32))

    mean_col = max(1.0, float(col.sum()) / total_w)
    boundary_ink = np.zeros(len(col) + 1, dtype=np.float64)
    boundary_ink[1 : len(col)] = (col[:-1] + col[1:]) * 0.5
    boundary_ink[0] = col[0]
    boundary_ink[len(col)] = col[-1]
    # Work in a compact range around each expected boundary; O(N * ~60^2).
    prev_pos = candidates[0]
    prev_cost = np.zeros(1, dtype=np.float64)
    back: list[np.ndarray] = []
    for k in range(1, n_tok + 1):
        cur_pos = candidates[k]
        target = w_i[k - 1]
        dp = np.full(len(cur_pos), np.inf, dtype=np.float64)
        parent = np.full(len(cur_pos), -1, dtype=np.int32)
        for ci, x in enumerate(cur_pos):
            widths = x - prev_pos
            valid = (widths >= max(2.0, target * 0.24)) & (widths <= max(target * 2.15, target + mean_w * 0.9))
            if not np.any(valid):
                continue
            penalty = ((widths - target) / max(2.0, target * 0.23 + mean_w * 0.035)) ** 2
            ink_at_cut = boundary_ink[np.clip(prev_pos, 0, len(col))] / mean_col * 0.65
            # A cut at x must also fall in a low-ink column.
            ink_here = (boundary_ink[min(x, len(col))] / mean_col * 0.32) if k < n_tok else 0.0
            cost = prev_cost + penalty + ink_at_cut + ink_here
            cost[~valid] = np.inf
            pi = int(np.argmin(cost))
            if np.isfinite(cost[pi]):
                dp[ci] = cost[pi]
                parent[ci] = pi
        if not np.isfinite(dp).any():
            return [None] * n_tok
        back.append(parent)
        prev_pos, prev_cost = cur_pos, dp

    # Backtrack: index chosen in each candidate array, from token N down to 1.
    cuts = [x_stop]
    which = int(np.argmin(prev_cost))
    for k in range(n_tok, 0, -1):
        p = int(back[k - 1][which])
        cuts.append(int(candidates[k - 1][p]))
        which = p
    cuts = list(reversed(cuts))
    out: list[tuple[int, int, np.ndarray, int, int] | None] = []
    for k in range(n_tok):
        x0, x1 = cuts[k], cuts[k + 1]
        cell = a[:, x0:x1]
        yy, xx = np.where(cell > 0.30)
        if xx.size < 2:
            out.append(None)
            continue
        cx0, cx1 = max(0, xx.min() - 1), min(cell.shape[1], xx.max() + 2)
        cy0, cy1 = max(0, yy.min() - 1), min(cell.shape[0], yy.max() + 2)
        out.append((int(x0 + cx0), int(x0 + cx1), cell[cy0:cy1, cx0:cx1].copy(), int(y0 + cy0), int(y0 + cy1)))
    return out


def extract_line_glyphs(alpha_global_roi: np.ndarray, roi_offset: tuple[int, int], poly_global: list[list[float]], tokens: list[str], typical_height: float) -> list[tuple[np.ndarray, list[int], float] | None]:
    """Warp one OCR line quad to horizontal, segment, and return alpha crops."""
    ox, oy = roi_offset
    pts = np.array([[float(x) - ox, float(y) - oy] for x, y in poly_global], dtype=np.float32)
    # Ordered TL, TR, BR, BL by the OCR result.  Guard degenerate boxes.
    tl, tr, br, bl = pts
    top_w = np.linalg.norm(tr - tl)
    bottom_w = np.linalg.norm(br - bl)
    left_h = np.linalg.norm(bl - tl)
    right_h = np.linalg.norm(br - tr)
    width = int(max(8, round(max(top_w, bottom_w))))
    height = int(max(8, round(max(left_h, right_h))))
    # Pad a few pixels around the quad: the polygon is slightly inside the
    # antialiased text extents in some detections.
    dst = np.array([[4, 4], [width + 3, 4], [width + 3, height + 3], [4, height + 3]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(pts.astype(np.float32), dst)
    warped = cv2.warpPerspective(
        alpha_global_roi,
        M,
        (width + 8, height + 8),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    parts = segment_line_strip(warped, tokens, typical_height)
    out: list[tuple[np.ndarray, list[int], float] | None] = []
    # Convert tight bbox back to global only approximately (we use axis-aligned
    # deskewed coordinates for manifests and record the source quad).
    for part in parts:
        if part is None:
            out.append(None)
        else:
            x0, x1, crop, cy0, cy1 = part
            centre_offset = ((cy0 + cy1) / 2.0 - (height + 7) / 2.0) / max(1.0, typical_height)
            out.append((crop, [x0, cy0, x1, cy1], round(float(centre_offset), 4)))
    return out


def run_segment(profile: str = "peng", clean: bool = False) -> dict[str, Any]:
    pdir = profile_dir(profile)
    cfg = read_json(pdir / "config.json")
    curated = read_json(pdir / cfg["ocr_sources"]["curated_transcripts"])
    pre = read_json(pdir / "processed" / "preprocess_summary.json", {})
    pre_by_id = {x["id"]: x for x in pre.get("samples", [])}
    chars_dir = pdir / "characters"
    if clean and chars_dir.exists():
        # Only generated glyph variants live here.  Never touch raw/.
        if chars_dir.resolve().parent != pdir.resolve():
            raise RuntimeError("Refusing to clean outside the profile directory")
        shutil.rmtree(chars_dir)
    chars_dir.mkdir(parents=True, exist_ok=True)

    variants: list[dict[str, Any]] = []
    line_records: list[dict[str, Any]] = []
    per_char_seq: dict[str, list[str]] = defaultdict(list)
    # Measured from the first pass of the five photographs; refined by
    # extract_features.py.  Used only as a vertical-cluster prior here.
    typical_heights = {
        "source-01": 59.0,
        "source-02": 58.0,
        "source-03": 62.0,
        "source-04": 82.0,
        "source-05": 80.0,
        "source-06": 82.0,
        "source-07": 82.0,
        "source-08": 82.0,
        "source-09": 82.0,
    }

    def script_role(ns: str, idx: int) -> str:
        """Mark sub/superscript tokens from the curated ^ / _ notation."""
        k = idx - 1
        role = "normal"
        # allow multi-letter subscript/superscript runs
        while k >= 0 and (ns[k].isascii() and (ns[k].isalnum() or ns[k] in "+-−")):
            k -= 1
        if k >= 0 and ns[k] in "_^":
            role = "sub" if ns[k] == "_" else "super"
        return role

    for sample in cfg["samples"]:
        sid = sample["id"]
        alpha_u8 = cv2.imdecode(
            np.fromfile(str(pdir / "processed" / f"{sid}.alpha.png"), dtype=np.uint8),
            cv2.IMREAD_GRAYSCALE,
        )
        if alpha_u8 is None:
            raise FileNotFoundError(f"Missing processed alpha for {sid}; run extract first")
        x0, y0, x1, y1 = [int(v) for v in sample["roi"]]
        off = (x0, y0)
        ocr_doc = read_json(pdir / cfg["ocr_sources"]["supervised_lines"] / f"{sid}.json")
        ocr_lines = ocr_doc["lines"]
        sample_cur = curated["sources"].get(sid, {})
        line_map: dict[str, str] = sample_cur.get("lines", {})
        source_count = 0
        for idx_s, corrected in line_map.items():
            idx = int(idx_s)
            if idx >= len(ocr_lines):
                continue
            ol = ocr_lines[idx]
            ocr_text = ol["text"]
            ocr_chars = ol["chars"]
            # PP-OCR sometimes leaves spaces between a Latin heading prefix and
            # the Chinese text; those spaces have no separate character boxes.
            ocr_text_ns = "".join(ocr_text.split())
            if len(ocr_text_ns) != len(ocr_chars):
                # The server usually keeps this invariant; skip a broken row.
                line_records.append({"source": sid, "line_index": idx, "status": "length_invariant_failed"})
                continue
            pairs = edit_alignment(corrected, ocr_text_ns)
            # Map each recognizer token position to the curated label.  None
            # means the curated text had no character there (recognition noise).
            labels_by_token: list[tuple[str | None, int | None]] = []
            curated_ns = "".join(corrected.split())
            bi = 0
            ai = 0
            for cur_ch, ocr_ch in pairs:
                if ocr_ch is None:
                    if cur_ch is not None:
                        ai += 1
                    continue
                labels_by_token.append((cur_ch, ai if cur_ch is not None else None))
                if cur_ch is not None:
                    ai += 1
                bi += 1
            tokens = [c["ch"] for c in ocr_chars]
            if len(tokens) != len(ocr_text_ns):
                line_records.append({"source": sid, "line_index": idx, "status": "token_invariant_failed"})
                continue
            parts = extract_line_glyphs(alpha_u8, off, ol["box"], tokens, typical_heights.get(sid, 60.0))
            domain = "math" if sample.get("kind") == "physics_notes" else "humanities"
            formula = domain == "math" and any(x in corrected for x in "=×^_√∫/+-")
            kept_here = 0
            for tok_i, part in enumerate(parts):
                ch, actual_seq_index = labels_by_token[tok_i] if tok_i < len(labels_by_token) else (None, None)
                if ch is None or ch.isspace():
                    continue
                if part is None:
                    continue
                tight, bbox, cell_centre_offset = part
                # Discard sub-pixel dust but keep punctuation dots, which can
                # be small at the 1600 px source scale.
                if float((tight > 0.45).sum()) < 3 or tight.shape[0] < 2:
                    continue
                gid = f"{sid}-L{idx:02d}-C{kept_here:03d}"
                rel = Path("characters") / char_dir_name(ch) / f"{len(variants) + 1:05d}.png"
                save_glyph(pdir / rel, tight, pre_by_id[sid]["ink_rgb"])
                variants.append(
                    {
                        "glyph_id": gid,
                        "ch": ch,
                        "png": rel.as_posix(),
                        "source_id": sid,
                        "line_index": idx,
                        "char_index": kept_here,
                        "seq_index": actual_seq_index,
                        "ocr_box": ocr_chars[tok_i]["box"],
                        "line_quad": ol["box"],
                        "bbox_deskewed": bbox,
                        "cell_center_offset_ratio": cell_centre_offset,
                        "width": int(tight.shape[1]),
                        "height": int(tight.shape[0]),
                        "ocr_confidence": float(ocr_chars[tok_i]["score"]),
                        "line_ocr_score": float(ol["score"]),
                        "label_status": "curated_against_image",
                        "label_was_corrected": ch != tokens[tok_i],
                        "provenance": "real_handwriting",
                        "domain": domain,
                        "formula_line": bool(formula),
                        "script_role": script_role(curated_ns, actual_seq_index) if actual_seq_index is not None else "normal",
                        "cut_method": "line_quad_deskew_viterbi_projection",
                    }
                )
                per_char_seq[sid].append(ch)
                kept_here += 1
                source_count += 1
            line_records.append(
                {
                    "source": sid,
                    "line_index": idx,
                    "ocr_text_raw": ocr_text,
                    "text_curated": corrected,
                    "ocr_score": float(ol["score"]),
                    "glyphs_kept": kept_here,
                    "edit_pairs": [list(p) for p in pairs if p[0] is not None],
                    "domain": domain,
                    "formula_line": bool(formula),
                }
            )
        # Manually verified handwritten names (three glyphs in each of two images).
        name_alpha = None
        name_off = None
        name_path = pdir / "processed" / f"{sid}.names.alpha.png"
        if name_path.exists():
            name_alpha = cv2.imdecode(np.fromfile(str(name_path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            name_off = pre_by_id.get(sid, {}).get("name_alpha_offset")
        for region in sample.get("name_regions", []):
            for k, item in enumerate(region["chars"]):
                ch = item["ch"]
                if name_alpha is None or name_off is None:
                    continue
                cut = cut_quad(name_alpha, item["box"], tuple(name_off), typical_heights.get(sid))
                if cut is None:
                    continue
                tight, bbox = cut
                gid = f"{sid}-NAME-{k}"
                rel = Path("characters") / char_dir_name(ch) / f"{len(variants) + 1:05d}.png"
                save_glyph(pdir / rel, tight, pre_by_id[sid]["ink_rgb"])
                variants.append(
                    {
                        "glyph_id": gid,
                        "ch": ch,
                        "png": rel.as_posix(),
                        "source_id": sid,
                        "line_index": None,
                        "char_index": k,
                        "seq_index": None,
                        "ocr_box": item["box"],
                        "bbox_global": bbox,
                        "width": int(tight.shape[1]),
                        "height": int(tight.shape[0]),
                        "ocr_confidence": None,
                        "line_ocr_score": None,
                        "label_status": "name_verified",
                        "label_was_corrected": False,
                        "name_region": region.get("label"),
                        "orientation": region.get("orientation"),
                        "provenance": "real_handwriting",
                    }
                )
                per_char_seq[sid].append(ch)
                source_count += 1
        print(f"{sid}: kept {source_count} supervised real glyphs")

    # Phrase/text assets: one continuous string per curated line.
    line_text_index = []
    for r in line_records:
        if "text_curated" in r:
            line_text_index.append(
                {
                    "source": r["source"],
                    "line_index": r["line_index"],
                    "text": "".join(r["text_curated"].split()),
                    "glyphs_kept": r["glyphs_kept"],
                }
            )
    counts = Counter(v["ch"] for v in variants)
    metadata = {
        "schema_version": 1,
        "profile_id": profile,
        "generated_at": utc_now(),
        "method": "OCR-box guided masked alpha cut-out; curated labels; names manually verified",
        "counts": {
            "variants": len(variants),
            "unique_characters": len(counts),
            "han_variants": sum(1 for v in variants if "\u4e00" <= v["ch"] <= "\u9fff"),
            "han_unique": sum(1 for ch in counts if "\u4e00" <= ch <= "\u9fff"),
            "sources_with_glyphs": sorted(set(v["source_id"] for v in variants)),
            "name_verified_variants": sum(v["label_status"] == "name_verified" for v in variants),
            "curated_corrected_labels": sum(bool(v["label_was_corrected"]) for v in variants),
        },
        "top_characters": [{"ch": ch, "count": n} for ch, n in counts.most_common(30)],
        "line_texts": line_text_index,
        "lines": line_records,
        "variants": variants,
    }
    write_json(pdir / "characters" / "metadata.json", metadata)
    return metadata


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cut real multi-version glyph images from verified OCR boxes.")
    ap.add_argument("--profile", default="peng")
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args(argv)
    m = run_segment(args.profile, args.clean)
    print(json.dumps(m["counts"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
