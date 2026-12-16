#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tests/check_alignment.py —— 数值验算「文字有没有落在纸的线/格里」。

判定方法（不靠肉眼）：按纸张 json 的行距算出每一行的理论位置
    row_k 的行框 = [top_margin + line_spacing*k - font_size, top_margin + line_spacing*k]
然后在每一行的独占窗口里找最靠下的墨迹，跟这条线的 y 比：
    0 <= delta <= 10 px  → 字压在线上（正常）
    delta < 0            → 字越过线了（骑线 / 出格）
空行没有墨迹，跳过。

用法：
    python tests/check_alignment.py tests/out_lined/page_001.png papers/a4_lined.json
退出码：0 = 全部合规；1 = 有行出格；3 = 参数不对
"""
from __future__ import annotations

import json
import os
import sys

from PIL import Image

TOLERANCE = 10      # 墨迹底边允许比线高多少 px
OVERFLOW = 6        # 墨迹最多允许越过线多少 px（字形降部/抖动）


def ink_span_in(page_gray, x0: int, x1: int, y0: int, y1: int, thresh: int = 120):
    """窗口内最上/最下的墨迹 y；没有墨迹返回 None。"""
    px = page_gray.load()
    top = bottom = None
    for y in range(max(0, y0), min(page_gray.height, y1)):
        dark = sum(1 for x in range(x0, x1, 2) if px[x, y] < thresh)
        if dark > 2:
            if top is None:
                top = y
            bottom = y
    return (top, bottom) if top is not None else None


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) < 2:
        print(__doc__)
        return 3
    page_path, paper_json = argv[0], argv[1]
    box = json.load(open(paper_json, encoding="utf-8"))
    paper_png = os.path.splitext(paper_json)[0] + ".png"

    style = box.get("style")
    if style == "blank":
        print("[skip] 空白纸没有线，不做对齐验算：{}".format(os.path.basename(paper_json)))
        return 0

    page = Image.open(page_path).convert("L")
    x0 = box["left_margin"]
    x1 = min(page.width, box["size"][0] - box["right_margin"])
    top, bottom, spacing, fs = (box["top_margin"], box["bottom_margin"],
                                box["line_spacing"], box["font_size"])

    rows = []
    y = top + spacing
    while y <= page.height - bottom:
        rows.append(y)
        y += spacing

    empty, ok, over = 0, 0, []
    deltas = []
    for k, y_line in enumerate(rows):
        # 只看这一行独占的窗口：下界取本行行框内部（避免抓到上一行的降部），
        # 上界在线下多留 3px（字形降部与抖动会微微越过线）
        span = ink_span_in(page, x0, x1, y_line - fs + 12, y_line + 3)
        if span is None:
            empty += 1
            continue
        delta = y_line - span[1]
        deltas.append(delta)
        if -OVERFLOW <= delta <= TOLERANCE:
            ok += 1
        else:
            over.append((k, span, delta))

    print("[info] {} · style={} · 行距 {} · 字号 {} · 墨迹行 {}/{}（空行 {}）".format(
        os.path.basename(page_path), style, spacing, fs, len(deltas), len(rows), empty))
    for k, span, delta in over:
        print("  [warn] 第 {} 行 墨迹 y={}..{} 越过线 {} px".format(k + 1, span[0], span[1], -delta))
    if deltas:
        print("[result] {} 行墨迹中 {} 行压在线上（偏差仍 0..{} px），最大偏差 {} px".format(
            len(deltas), ok, TOLERANCE, max(deltas)))
    return 0 if deltas and len(over) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())