#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tests/make_contact_sheet.py —— 把三组渲染产物缩到同宽拼成一张预览图。

用法：
    python tests/make_contact_sheet.py
产物：tests/preview_contact_sheet.png
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(SKILL_DIR, "tests")
OUT = os.path.join(TESTS_DIR, "preview_contact_sheet.png")

TILES = [
    ("1) a4_lined + Jason Handwriting 9  seed=42", os.path.join(TESTS_DIR, "out_lined", "page_001.png")),
    ("2) a4_grid  + Yozai  seed=42", os.path.join(TESTS_DIR, "out_grid", "page_001.png")),
    ("3) a4_blank + Jason Handwriting 8  seed=42", os.path.join(TESTS_DIR, "out_blank", "page_001.png")),
]

TILE_W = 620
CAPTION_H = 34
GAP = 24
PADDING = 24
BG = (245, 245, 245)


def main() -> int:
    missing = [p for _, p in TILES if not os.path.exists(p)]
    if missing:
        for p in missing:
            print("[error] 缺产物：{}（先跑 render.py）".format(p))
        return 3

    try:
        font = ImageFont.load_default(size=18)
    except TypeError:            # Pillow < 10.1 的 load_default() 不吃 size
        font = ImageFont.load_default()

    tiles = []
    for caption, path in TILES:
        with Image.open(path) as im:
            im = im.convert("RGB")
            h = int(round(im.height * TILE_W / im.width))
            tiles.append((caption, im.resize((TILE_W, h), Image.LANCZOS)))

    tile_h = max(t[1].height for t in tiles)
    width = PADDING * 2 + TILE_W * len(tiles) + GAP * (len(tiles) - 1)
    height = PADDING * 2 + CAPTION_H + tile_h
    sheet = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(sheet)

    x = PADDING
    for caption, im in tiles:
        draw.text((x, PADDING + 6), caption, fill=(20, 20, 20), font=font)
        sheet.paste(im, (x, PADDING + CAPTION_H))
        draw.rectangle([x - 1, PADDING + CAPTION_H - 1,
                        x + TILE_W, PADDING + CAPTION_H + tile_h], outline=(190, 190, 190))
        x += TILE_W + GAP

    sheet.save(OUT, format="PNG", optimize=True)
    print("[sheet] {} {}×{} {} bytes".format(OUT, sheet.width, sheet.height,
                                             os.path.getsize(OUT)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
