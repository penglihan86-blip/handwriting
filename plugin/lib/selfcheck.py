#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上交前自检（几何 + 字体）

检查项：
  1. 字压横线 / 离横线太远：用与渲染校准同一套 page_gaps 量「字底 − 横线」，
     中位数应在 -8 px 左右（字浮在线上方）；中位 > -1 判为压线。
  2. 空白页：去掉横线后找不到成条的文字带。
  3. 字体缺字：正文里有字不在主字体 / 回退字体 cmap 里。
  4. 页数 / 横线数量异常。

返回 {"ok": bool, "issues": [...], "blank_pages": [...], "pages": [...]}
"""
import os
import numpy as np
from PIL import Image

try:
    from fontTools.ttLib import TTFont
except Exception:  # pragma: no cover
    TTFont = None


def _line_rows_local(img):
    """与 pipeline._line_rows 同款，返回横线 y 列表。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w, _ = a.shape
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    red = (R - G > 16) & (R - B > 16) & (R > 70)
    gray = (R < 165) & (G < 165) & (B < 175) & (abs(R - G) < 30) & (abs(G - B) < 30)
    mask = (red | gray)[:, int(w * 0.18):int(w * 0.85)]
    rows = mask.mean(axis=1)
    if rows.max() <= 0.002:
        return []
    th = rows.max() * 0.22
    ys = [y for y in range(h) if rows[y] > th]
    groups = []
    for y in ys:
        if groups and y - groups[-1][-1] <= max(3, h // 900):
            groups[-1].append(y)
        else:
            groups.append([y])
    return [int(np.mean(g)) for g in groups]


def _text_bands(img):
    """去掉横线后返回文字带 [(y0,y1)]；空页返回 []。"""
    import cv2
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    g = np.asarray(img.convert("L")).astype(np.int16)
    neutral = (abs(R - G) < 42) & (abs(R - B) < 42) & (abs(G - B) < 42)
    ink = ((g < 150) & neutral).astype(np.uint8)
    closed = cv2.morphologyEx(ink, cv2.MORPH_CLOSE,
                              cv2.getStructuringElement(cv2.MORPH_RECT, (25, 1)))
    linem = cv2.morphologyEx(closed, cv2.MORPH_OPEN,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (25, 1)))
    text = (ink > 0) & (linem == 0)
    rows = [y for y in range(ink.shape[0]) if text[y].sum() > 8]
    bands = []
    for y in rows:
        if bands and y - bands[-1][-1] <= 12:
            bands[-1].append(y)
        else:
            bands.append([y])
    bands = [b for b in bands if b[-1] - b[0] > 25]
    keep = []
    for b in bands:
        sub = text[b[0]:b[-1] + 1]
        xs = np.where(sub.any(axis=0))[0]
        if not xs.size:
            continue
        width = max(1, int(xs.max() - xs.min() + 1))
        if sub.sum() / width > 0.6:      # 线残留又宽又薄（<0.3），字带更密
            keep.append((b[0], b[-1]))
    return keep


def _gaps(img_path):
    """字底 − 最近横线的差值（与 pipeline.page_gaps 同一算法）。"""
    sys_path = os.path.dirname(os.path.abspath(__file__))
    import sys
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    try:
        from pipeline import page_gaps
        return page_gaps(img_path)
    except Exception:
        return []


def analyze_page(png_path, idx):
    img = Image.open(png_path).convert("RGB")
    lines = _line_rows_local(img)
    issues = []
    stats = {"page": idx, "lines": len(lines), "bands": 0}
    if len(lines) < 3:
        issues.append("第 %d 页：几乎找不到横线（%d 条），纸张识别可能失败" % (idx, len(lines)))
        return stats, issues, False

    bands = _text_bands(img)
    stats["bands"] = len(bands)
    if not bands:
        return stats, issues, True

    diffs = sorted(b - a for a, b in zip(lines, lines[1:]))
    spacing = diffs[len(diffs) // 2] if diffs else 0

    gaps = _gaps(png_path)
    good = [g for g in gaps if -spacing <= g <= spacing] if spacing else list(gaps)
    if good:
        med = sorted(good)[len(good) // 2]
        stats["median_gap"] = int(med)
        stats["crossing"] = sum(1 for g in good if g > -1)
        if med > -1:
            issues.append("第 %d 页：字底贴/压横线（中位 gap=%+d px，目标 ≈ -8）" % (idx, med))
        elif spacing and med < -spacing * 0.65:
            issues.append("第 %d 页：字离横线太远（中位 gap=%+d px）" % (idx, med))
        if stats["crossing"] > max(2, len(good) // 5):
            issues.append("第 %d 页：%d/%d 行字底压线或贴线" % (idx, stats["crossing"], len(good)))

    return stats, issues, False


def _glyph_check(text_path, font_path, fallback_path=""):
    if TTFont is None or not text_path or not os.path.exists(text_path):
        return []
    try:
        txt = open(text_path, encoding="utf-8").read()
    except Exception:
        return []
    covered = set()
    for p in (font_path, fallback_path):
        if not p or not os.path.exists(p):
            continue
        try:
            t = TTFont(p)
            covered |= set(t.getBestCmap().keys())
        except Exception:
            pass
    if not covered:
        return []
    return sorted({c for c in txt if not c.isspace() and ord(c) not in covered})


def check_pages(pages, text_path="", font_path="", fallback_path=""):
    all_issues, blank_pages, stats = [], [], []
    for i, p in enumerate(pages, 1):
        try:
            st, issues, blank = analyze_page(p, i)
            stats.append(st)
            all_issues += issues
            if blank:
                blank_pages.append(i)
        except Exception as e:
            all_issues.append("第 %d 页自检异常：%s" % (i, e))

    if blank_pages:
        all_issues.append("空白页：%s（应从交付里去掉）" % ",".join(map(str, blank_pages)))

    missing = _glyph_check(text_path, font_path, fallback_path)
    if missing:
        all_issues.append("字体缺字：%s" % "".join(missing[:20]))

    return {"ok": not all_issues, "issues": all_issues,
            "blank_pages": blank_pages, "pages": stats}
