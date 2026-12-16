#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""make_papers.py —— 用 Pillow 程序化生成手写纸张（不打包任何图片素材）。

产物：指定目录下的 ``<basename>_<style>.png`` + 同名 ``.json``。
json 里的边距 / 行距就是「这张纸配多少参数才落在线里」，render.py 会读它。

纸张尺寸默认 2480×3508（A4 @300dpi）。横线画在
``y = top_margin + line_spacing * k`` (k = 1, 2, ...)，
正好等于 handright 每一行字框的下边缘，所以字形压在线上。

用法：
    python scripts/make_papers.py
    python scripts/make_papers.py --out-dir tests --basename paper_3024x3342 \
        --size 3024x3342 --line-spacing 143 --font-size 100 --margins "180,140,100,70" --style lined
"""
from __future__ import annotations

import sys as _sys

try:  # Windows 控制台/管道统一走 UTF-8，避免中文统计输出乱码
    _sys.stdout.reconfigure(encoding="utf-8")
    _sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import argparse
import json
import os
import sys

from PIL import Image, ImageDraw

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PRESET = os.path.join(SKILL_DIR, "presets", "default.json")

A4_300DPI = (2480, 3508)

# 纸张底色（米白 / 纯白 / 浅米）；线条浅灰，不用纯黑
PAPER_TINTS = {
    "lined": (252, 251, 246),
    "grid": (255, 255, 255),
    "blank": (253, 252, 247),
}
RULE_COLOR = (200, 200, 200)
GRID_COLOR = (205, 205, 205)
RULE_WIDTH = 2


def _load_preset(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fp:
        return json.load(fp)


def _parse_size(text: str) -> tuple[int, int]:
    sep = "x" if "x" in text.lower() else ","
    w, h = text.lower().split(sep, 1)
    return int(w), int(h)


def _parse_margins(text: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in text.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError('--margins 需要 "左,上,右,下" 四个整数')
    return parts[0], parts[1], parts[2], parts[3]


def draw_lined(img: Image.Image, box: dict) -> None:
    """横线纸：线间距 = line_spacing，首条线在 top_margin + line_spacing。"""
    draw = ImageDraw.Draw(img)
    w, h = img.size
    left, top = box["left_margin"], box["top_margin"]
    right, bottom = box["right_margin"], box["bottom_margin"]
    spacing = box["line_spacing"]
    x0, x1 = left, w - right
    y = top + spacing
    while y <= h - bottom:
        draw.line([(x0, y), (x1, y)], fill=RULE_COLOR, width=RULE_WIDTH)
        y += spacing


def grid_extent(size: tuple[int, int], box: dict) -> tuple[int, int, int, int]:
    """方格纸的格网必须落在整格边界上，否则右边/下边会留一条窄缝。
    返回收边后的 (x0, y0, x1, y1)，并同步修正 box 的右/下边距。"""
    w, h = size
    cell = int(box["font_size"])
    x0, y0 = int(box["left_margin"]), int(box["top_margin"])
    nx = max(1, (w - int(box["right_margin"]) - x0) // cell)
    ny = max(1, (h - int(box["bottom_margin"]) - y0) // cell)
    x1, y1 = x0 + nx * cell, y0 + ny * cell
    box["right_margin"] = w - x1
    box["bottom_margin"] = h - y1
    return x0, y0, x1, y1


def draw_grid(img: Image.Image, box: dict) -> None:
    """方格纸：格子边长 = font_size，网格原点在 (left_margin, top_margin)。"""
    draw = ImageDraw.Draw(img)
    cell = int(box["font_size"])
    x0, y0, x1, y1 = grid_extent(img.size, box)
    # 竖线（含右边界）
    for i in range((x1 - x0) // cell + 1):
        x = x0 + i * cell
        draw.line([(x, y0), (x, y1)], fill=GRID_COLOR, width=RULE_WIDTH)
    # 横线（含下边界）
    for j in range((y1 - y0) // cell + 1):
        y = y0 + j * cell
        draw.line([(x0, y), (x1, y)], fill=GRID_COLOR, width=RULE_WIDTH)


def draw_blank(img: Image.Image, box: dict) -> None:
    """空白纸：只上底色。"""
    return None


DRAWERS = {"lined": draw_lined, "grid": draw_grid, "blank": draw_blank}


def make_one(out_dir: str, basename: str, style: str, size: tuple[int, int],
             box_in: dict, verbose: bool = True) -> dict:
    w, h = size
    box = dict(box_in)
    # 方格纸：一行字就是一个格高，一格一个字
    if style == "grid":
        box["line_spacing"] = int(box["font_size"])
        box["word_spacing"] = 0

    img = Image.new("RGB", (w, h), PAPER_TINTS[style])
    DRAWERS[style](img, box)   # 方格纸会在这里把手写区收边到整格

    png_path = os.path.join(out_dir, "{}_{}.png".format(basename, style))
    img.save(png_path, format="PNG", optimize=True)

    meta = {
        "size": [w, h],
        "line_spacing": int(box["line_spacing"]),
        "top_margin": int(box["top_margin"]),
        "left_margin": int(box["left_margin"]),
        "right_margin": int(box["right_margin"]),
        "bottom_margin": int(box["bottom_margin"]),
        "style": style,
        # 以下为「推荐参数」，render.py 在没有 --param-json / CLI 覆盖时采用
        "font_size": int(box["font_size"]),
        "word_spacing": int(box["word_spacing"]),
        # 第一条线的 y 坐标（lined/grid 有效），文字行框底边正压在这里
        "first_line_y": int(box["top_margin"] + (int(box["line_spacing"]) if style == "lined" else 0)),
    }
    if style == "grid":
        # 格子边长 = font_size，一行字就是一格高。若字也正好等于格子，
        # 拉丁字母的降部会顶到下一格，所以推荐「字小一点 + 字距补满一格」：
        # advance = word_spacing + font_size 仍等于格宽 → 一格一个字，且格内留白。
        cell = int(box["font_size"])
        fit = int(round(cell * 0.86))
        meta["cell"] = cell
        meta["recommended"] = {"font_size": fit, "word_spacing": cell - fit}
    json_path = os.path.join(out_dir, "{}_{}.json".format(basename, style))
    with open(json_path, "w", encoding="utf-8") as fp:
        json.dump(meta, fp, ensure_ascii=False, indent=2)
        fp.write("\n")

    if verbose:
        nbytes = os.path.getsize(png_path)
        print("[paper] {:<26} {:>5}x{:<5} {:>9} bytes  style={:<5} line_spacing={} margins={},{},{},{}".format(
            os.path.basename(png_path), w, h, nbytes, style,
            meta["line_spacing"], meta["left_margin"], meta["top_margin"],
            meta["right_margin"], meta["bottom_margin"]))
        print("        -> {}".format(json_path))
    return meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="程序化生成手写纸张（PNG + 同名 json）")
    ap.add_argument("--out-dir", "--out", dest="out_dir",
                    default=os.path.join(SKILL_DIR, "papers"),
                    help="输出目录（默认 <skill>/papers；--out 是同一个开关的别名）")
    ap.add_argument("--basename", default="a4", help="文件名前缀（默认 a4）")
    ap.add_argument("--size", default=None, help="尺寸 WxH，默认 2480x3508（A4@300dpi）")
    ap.add_argument("--preset", default=DEFAULT_PRESET, help="读取 font_size/line_spacing/margins 的预设 json")
    ap.add_argument("--style", default="lined,grid,blank", help="要生成哪些纸，逗号分隔")
    ap.add_argument("--line-spacing", type=int, default=None, help="覆盖预设行距（px）")
    ap.add_argument("--font-size", type=int, default=None, help="覆盖预设字号（px，同时是方格边长）")
    ap.add_argument("--word-spacing", type=int, default=None, help="覆盖预设字间距（px，写进纸张推荐参数）")
    ap.add_argument("--margins", default=None, help='覆盖预设边距 "左,上,右,下"（px）')
    args = ap.parse_args(argv)

    preset = _load_preset(args.preset)
    box = {
        "font_size": int(preset["font_size"]),
        "line_spacing": int(preset["line_spacing"]),
        "left_margin": int(preset["left_margin"]),
        "top_margin": int(preset["top_margin"]),
        "right_margin": int(preset["right_margin"]),
        "bottom_margin": int(preset["bottom_margin"]),
        "word_spacing": int(preset["word_spacing"]),
    }
    if args.font_size:
        box["font_size"] = args.font_size
    if args.line_spacing:
        box["line_spacing"] = args.line_spacing
    if args.word_spacing is not None:
        box["word_spacing"] = args.word_spacing
    if args.margins:
        box["left_margin"], box["top_margin"], box["right_margin"], box["bottom_margin"] = \
            _parse_margins(args.margins)

    size = _parse_size(args.size) if args.size else A4_300DPI
    styles = [s.strip() for s in args.style.split(",") if s.strip()]
    unknown = [s for s in styles if s not in DRAWERS]
    if unknown:
        print("[error] 不认识的纸张样式：{}（可选 lined/grid/blank）".format(", ".join(unknown)),
              file=sys.stderr)
        return 3

    # 自检：生成的纸张必须能让 handright 排得下
    w, h = size
    problems = []
    if box["font_size"] > box["line_spacing"]:
        problems.append("font_size({}) > line_spacing({})：字会压到下一行".format(
            box["font_size"], box["line_spacing"]))
    if h < box["top_margin"] + box["line_spacing"] + box["bottom_margin"]:
        problems.append("页高({}) < top_margin + line_spacing + bottom_margin({})".format(
            h, box["top_margin"] + box["line_spacing"] + box["bottom_margin"]))
    if w <= box["left_margin"] + box["font_size"] + box["right_margin"]:
        problems.append("页宽({}) <= left_margin + font_size + right_margin({})".format(
            w, box["left_margin"] + box["font_size"] + box["right_margin"]))
    if problems:
        for p in problems:
            print("[error] {}".format(p), file=sys.stderr)
        print("[error] 这组尺寸/参数排不出可写区域，先改参数再生成。", file=sys.stderr)
        return 2

    os.makedirs(args.out_dir, exist_ok=True)
    for style in styles:
        make_one(args.out_dir, args.basename, style, size, box)

    print("[paper] 完成：{} 个文件组 -> {}".format(len(styles), args.out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())