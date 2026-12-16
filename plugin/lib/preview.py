#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成字体示例图：用该字体写它自己的名字，得到一张柔和的白底小图。"""
import sys
from PIL import Image, ImageDraw, ImageFont

FONT, OUT = sys.argv[1], sys.argv[2]
NAME = sys.argv[3] if len(sys.argv) > 3 else None

image = Image.new("RGB", (720, 200), (252, 251, 248))
draw = ImageDraw.Draw(image)

try:
    font = ImageFont.truetype(FONT, 64)
except Exception:
    sys.exit(1)

if NAME is None:
    from fontTools.ttLib import TTFont  # 可选，取不到就退回文件名

    try:
        f = TTFont(FONT, fontNumber=0)
        for rec in f["name"].names:
            if rec.nameID in (1, 4) and rec.platformID == 3:
                NAME = rec.toUnicode().strip()
                break
    except Exception:
        NAME = None

if not NAME:
    import os

    NAME = os.path.splitext(os.path.basename(FONT))[0]

x, y = 36, 56
for ch in NAME:
    draw.text((x, y), ch, font=font, fill=(38, 38, 40))
    x += int(round(font.getlength(ch))) + 2

image.save(OUT, optimize=True)
print(OUT)
