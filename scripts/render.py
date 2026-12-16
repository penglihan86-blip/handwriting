#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""render.py —— 文本 / 文档 -> 手写风格 PNG 序列，可再合成 PDF。

默认用 handright 渲染。命名预设或显式效果选项启用分层排版与拍摄管线。

典型用法：
    python scripts/render.py --input tests/sample.md --paper papers/a4_lined.json \
        --font "D:/Fonts/义启手写体.ttf" --seed 42 --out tests/out_lined

参数优先级（后者覆盖前者）：
    presets/default.json  <  纸张 json 的几何/推荐值  <  --param-json  <  显式 CLI
"""
from __future__ import annotations

import sys as _sys

try:  # Windows 控制台/管道统一走 UTF-8，避免中文统计输出乱码
    _sys.stdout.reconfigure(encoding="utf-8")
    _sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import re
import secrets
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict
from functools import partial

from PIL import Image, ImageDraw, ImageFont

if __package__:
    from . import handwriting_layout, page_effects, render_profiles
else:
    import handwriting_layout
    import page_effects
    import render_profiles

try:
    import handright
except ImportError:  # the opt-in layout engine does not use handright
    handright = None


def _install_getsize_shim() -> str | None:
    """handright 8.0.0 里用到了 Pillow 9 时代的 ``font.getsize()``，Pillow >= 10 已移除。
    这里补一个等价实现（advance 宽度 + 墨迹高度），不去改 handright 的源码。

    为什么要 Pillow >= 10：handright 声明的 ``pillow<10`` 在 Python 3.12 上装到 9.5.0，
    而 9.5.0 的 cp312 wheel 渲染 CJK 字形会直接段错误（0xC0000005），
    见 REPORT.md「环境适配」一节。
    """
    if hasattr(ImageFont.FreeTypeFont, "getsize"):
        return None

    def getsize(self, text, *args, **kwargs):          # noqa: N802  (模拟旧 API 名)
        left, top, right, bottom = self.getbbox(text, *args, **kwargs)
        return (int(round(self.getlength(text))), bottom - top)

    ImageFont.FreeTypeFont.getsize = getsize
    return "Pillow {} 没有 font.getsize()，已注入等价 shim（handright 8.0.0 仍能正常排版）".format(
        __import__("PIL").__version__)


GETSIZE_SHIM_NOTE = _install_getsize_shim() if handright is not None else None


def _glyph_bitmap(font, ch: str, box: int) -> bytes:
    im = Image.new("L", (box, box), 255)
    d = ImageDraw.Draw(im)
    try:
        d.text((4, 4), ch, font=font, fill=0)
    except Exception:
        return b""
    return im.tobytes()


def _glyph_usable(font, ch: str, box: int, notdef: bytes) -> bool:
    """该字在这款字体里是否真的画出了东西。

    两种缺字表现都要排除：
      · 纯白（空白字形：有 bbox 但没墨，如李国夫/义启的 ∂ ² ³ ⁰ ·）
      · 与 .notdef 渲染像素完全相同（豆腐块方框，如清松 8 的 ² ∂）
    """
    bm = _glyph_bitmap(font, ch, box)
    if not bm:
        return False
    if notdef and bm == notdef:
        return False
    return any(v < 200 for v in bm)


def _find_font_fallbacks(text, main_font, fallback_paths, font_size):
    """Find the first fallback with ink for each uncovered glyph."""
    box = max(int(font_size) * 2, 48)
    nd_main = _glyph_bitmap(main_font, "\ue000", box)

    fallbacks = []
    for p in fallback_paths:
        try:
            fb = ImageFont.truetype(os.path.abspath(p), size=int(font_size))
        except OSError:
            continue
        fallbacks.append((fb, _glyph_bitmap(fb, "\ue000", box)))
    if not fallbacks:
        return {}, "缺字回退：回退字体都打不开，已跳过"

    missing = {}
    seen = set()
    for ch in text:
        if ch in seen or ch in ("\n", "\r", " ", "\u3000"):
            continue
        seen.add(ch)
        if _glyph_usable(main_font, ch, box, nd_main):
            continue
        for fb, nd in fallbacks:
            if _glyph_usable(fb, ch, box, nd):
                missing[ch] = fb
                break
    if not missing:
        return {}, "缺字回退：主字体覆盖完整，无需回退（检测 {} 个不同字符）".format(len(seen))
    return missing, "缺字回退：{} 个字符走回退字体（{}）".format(len(missing), "".join(sorted(missing)))


def _install_font_fallback(missing, cleanup):
    import handright._core as core

    orig = core._draw_char

    def _draw_char_fallback(draw, char, xy, font):
        fb = missing.get(char)
        if fb is not None:
            draw.text(xy, char, fill=core._WHITE, font=fb)
            return int(round(fb.getlength(char)))
        return orig(draw, char, xy, font)

    core._draw_char = _draw_char_fallback
    cleanup.callback(setattr, core, "_draw_char", orig)

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PRESET = os.path.join(SKILL_DIR, "presets", "default.json")
NAMED_PRESETS = os.path.join(SKILL_DIR, "presets", "profiles.json")
DEFAULT_PAPER = os.path.join(SKILL_DIR, "papers", "a4_lined.json")

# 原工具固定的两个值（跟 handright 的默认值不同，这里保持原工具行为）
DEFAULT_END_CHARS = "，。？、,.?；;"
MAX_BACKGROUND = 65534

PARAM_KEYS = (
    "font_size", "line_spacing", "left_margin", "top_margin", "right_margin",
    "bottom_margin", "word_spacing", "line_spacing_sigma", "font_size_sigma",
    "word_spacing_sigma", "perturb_x_sigma", "perturb_y_sigma",
    "perturb_theta_sigma",
)
PX_KEYS = {"font_size", "line_spacing", "left_margin", "top_margin",
           "right_margin", "bottom_margin", "word_spacing"}
SIGMA_KEYS = {"line_spacing_sigma", "font_size_sigma", "word_spacing_sigma",
              "perturb_x_sigma", "perturb_y_sigma", "perturb_theta_sigma"}
PAPER_GEOMETRY_KEYS = ("line_spacing", "left_margin", "top_margin",
                       "right_margin", "bottom_margin", "font_size", "word_spacing")
IMG_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff")
DOC_EXTS = (".docx", ".pdf")
TEXT_EXTS = (".md", ".markdown", ".txt", ".text", ".rst", ".csv", ".log")

# Template 接受的字段（font_size 不在其中——它属于 ImageFont.truetype）
TEMPLATE_FIELDS = ({name.lstrip("_") for name in handright.Template.__slots__} - {"background", "font"}
                   if handright is not None else set())


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8-sig") as fp:
        return json.load(fp)


def parse_margins(text: str) -> dict:
    parts = [int(p) for p in text.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise ValueError('--margins 需要 "左,上,右,下" 四个整数（px）')
    return {"left_margin": parts[0], "top_margin": parts[1],
            "right_margin": parts[2], "bottom_margin": parts[3]}


def parse_size(text: str) -> tuple[int, int]:
    sep = "x" if "x" in text.lower() else ","
    w, h = text.lower().split(sep, 1)
    return int(w), int(h)


def parse_fill(text: str):
    t = text.strip().lower()
    if t in ("black", "0", "0,0,0"):
        return (0, 0, 0)
    if t in ("white", "255"):
        return (255, 255, 255)
    parts = [int(p) for p in t.replace(" ", "").split(",")]
    if len(parts) == 1:
        return parts[0]
    return tuple(parts)


MARK_PATTERNS = (
    re.compile(r"^#{1,6}\s+"),          # markdown 标题
    re.compile(r"^>\s?"),               # 引用
    re.compile(r"^[-*+]\s+"),           # 无序列表
    re.compile(r"^\d+[.)]\s+"),         # 有序列表
)


def strip_marks(text: str) -> str:
    """去掉 markdown / 标题记号：手写稿上不该出现 '#'、'-'、'1.' 这种排版符。"""
    out = []
    for line in text.split("\n"):
        for pat in MARK_PATTERNS:
            line = pat.sub("", line, count=1)
        out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# 纸张：路径解析 / 配对 json / 绑定尺寸探测
# --------------------------------------------------------------------------- #
def resolve_paper_paths(paper_arg: str) -> tuple[str, str | None]:
    """接受 .json 或 .png；返回 (图片路径, json 路径或 None)。"""
    p = os.path.abspath(paper_arg)
    ext = os.path.splitext(p)[1].lower()
    if ext == ".json":
        img = os.path.splitext(p)[0] + ".png"
        return (img if os.path.exists(img) else None), p
    if ext in IMG_EXTS:
        js = os.path.splitext(p)[0] + ".json"
        return p, (js if os.path.exists(js) else None)
    raise ValueError("--paper 需要 .json 或图片路径：{}".format(paper_arg))


def _paired_background_image(param_json_path: str) -> str | None:
    """原工具的参数文件与背景图同名（背景1.json <-> Background/背景1.jpg）。
    找得到就把它的像素尺寸当成该参数集「绑定的纸张尺寸」，用于尺寸匹配预检。"""
    d = os.path.dirname(os.path.abspath(param_json_path))
    stem = os.path.splitext(os.path.basename(param_json_path))[0].lower()
    search_dirs = [d] + [os.path.join(d, "..", n) for n in
                         ("Background", "background", "Backgrounds", "backgrounds",
                          "Images", "images", "img", "papers")]
    for sd in search_dirs:
        if not os.path.isdir(sd):
            continue
        for name in sorted(os.listdir(sd)):
            base, ext = os.path.splitext(name)
            if ext.lower() in IMG_EXTS and base.lower() == stem:
                return os.path.join(sd, name)
    return None


def declared_paper_size(param_json_path: str, data: dict) -> tuple[tuple[int, int] | None, str]:
    """参数文件「声明」的纸张尺寸：显式键 > 同名背景图。"""
    for key in ("paper_size", "background_size", "size"):
        if key in data:
            val = data[key]
            if isinstance(val, str):
                return parse_size(val), "{} 的 {} 字段".format(os.path.basename(param_json_path), key)
            if isinstance(val, (list, tuple)) and len(val) == 2:
                return (int(val[0]), int(val[1])), "{} 的 {} 字段".format(os.path.basename(param_json_path), key)
    if "background" in data and isinstance(data["background"], str):
        cand = data["background"]
        if not os.path.isabs(cand):
            cand = os.path.join(os.path.dirname(os.path.abspath(param_json_path)), cand)
        if os.path.exists(cand):
            with Image.open(cand) as im:
                return im.size, "{} 的 background 字段".format(os.path.basename(param_json_path))
    img = _paired_background_image(param_json_path)
    if img:
        with Image.open(img) as im:
            return im.size, "同名背景图 {}".format(os.path.basename(img))
    return None, ""


# --------------------------------------------------------------------------- #
# 参数合并
# --------------------------------------------------------------------------- #
def merge_params(args, paper_meta: dict, param_json: dict | None,
                 preset: dict | None = None) -> tuple[dict, dict]:
    if preset is None:
        preset = load_json(args.preset)
    params: dict = {k: preset[k] for k in PARAM_KEYS if k in preset}
    origin = {k: "preset" for k in params}

    for key in PAPER_GEOMETRY_KEYS:
        if key in paper_meta and paper_meta[key] is not None:
            params[key] = paper_meta[key]
            origin[key] = "paper"

    # 纸张可以带一组「推荐渲染参数」（比如方格纸建议字比格小一点、字距补满一格）
    recommended = paper_meta.get("recommended") or {}
    for key in ("font_size", "word_spacing"):
        if key in recommended:
            params[key] = recommended[key]
            origin[key] = "paper-recommend"

    if param_json:
        for key in PARAM_KEYS:
            if key in param_json and param_json[key] is not None:
                params[key] = param_json[key]
                origin[key] = "param-json"
    if args.font_size is not None:
        params["font_size"] = args.font_size
        origin["font_size"] = "cli"
    if args.line_spacing is not None:
        params["line_spacing"] = args.line_spacing
        origin["line_spacing"] = "cli"
    if args.word_spacing is not None:
        params["word_spacing"] = args.word_spacing
        origin["word_spacing"] = "cli"
    if args.margins:
        params.update(parse_margins(args.margins))
        for k in ("left_margin", "top_margin", "right_margin", "bottom_margin"):
            origin[k] = "cli"
    if getattr(args, "sigma", None):
        vals = [float(v) for v in args.sigma.replace(" ", "").split(",")]
        if len(vals) != 6:
            raise ValueError('--sigma 需要 6 个数："line,font_size,word,x,y,theta"')
        for key, value in zip(PARAM_KEYS[-6:], vals):
            params[key] = value
            origin[key] = "cli"

    # 单位规整：px 取整，sigma 用浮点
    for key in list(params):
        if key in PX_KEYS:
            params[key] = int(round(float(params[key])))
        elif key in SIGMA_KEYS:
            params[key] = float(params[key])
    return params, origin


# --------------------------------------------------------------------------- #
# 预检（handright 会抛 LayoutError 的四条 + 页面尺寸上限 + 纸张尺寸匹配）
# --------------------------------------------------------------------------- #
def precheck(page_w: int, page_h: int, p: dict, paper_meta: dict,
             paper_label: str, declared: tuple[tuple[int, int] | None, str],
             allow_mismatch: bool) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    fs = p["font_size"]
    ls = p["line_spacing"]
    tm, bm = p["top_margin"], p["bottom_margin"]
    lm, rm = p["left_margin"], p["right_margin"]
    ws = p["word_spacing"]

    if page_w > MAX_BACKGROUND or page_h > MAX_BACKGROUND:
        errors.append(
            "页面尺寸超限：{}×{} 超过 {}。handright 的笔画索引按 16 位打包，"
            "纸不能这么大；请用 make_papers.py 生成更小的纸。".format(
                page_w, page_h, MAX_BACKGROUND))

    if fs > ls:
        errors.append(
            "字号大于行距：font_size={} > line_spacing={}（handright 要求 font_size <= line_spacing，"
            "否则字形会压到下一行）。建议 line_spacing 提到 >= {}，或把 font_size 降到 <= {}。".format(
                fs, ls, fs, ls))

    need_h = tm + ls + bm
    if page_h < need_h:
        errors.append(
            "页高不够：需要 top_margin({}) + line_spacing({}) + bottom_margin({}) = {} px，"
            "当前页高只有 {} px。建议把 top/bottom margin 或 line_spacing 减到总和 <= {}，"
            "换更大的纸，或减小字号后同步减小行距。".format(tm, ls, bm, need_h, page_h, page_h))

    need_w = lm + fs + rm
    if page_w <= need_w:
        errors.append(
            "页宽不够：left_margin({}) + font_size({}) + right_margin({}) = {} px，"
            "页宽必须严格大于这个值，当前只有 {} px。建议把左右边距或字号减小，"
            "总和 <= {} px。".format(lm, fs, rm, need_w, page_w, page_w - 1))

    if ws <= -(fs // 2):
        errors.append(
            "字间距过小：word_spacing={} 必须大于 -font_size//2 = {}（负值可以，但不能小到字叠在一起）。"
            "建议 word_spacing >= {}。".format(ws, -(fs // 2), -(fs // 2) + 1))

    size, source = declared
    if size and tuple(size) != (page_w, page_h) and not allow_mismatch:
        errors.append(
            "纸张尺寸不匹配：参数文件绑定的纸张是 {}×{}（来自{}），当前纸张 {} 是 {}×{}。"
            "这组参数是按那张纸的像素尺寸量的边距，换纸会让行距和横线对不上。"
            "解决：用 make_papers.py 生成同尺寸纸张"
            "（python scripts/make_papers.py --size {}x{} --line-spacing {} --font-size {} "
            "--margins \"{},{},{},{}\"），"
            "或加 --allow-paper-mismatch 强制按当前纸重排。".format(
                size[0], size[1], source, paper_label, page_w, page_h,
                size[0], size[1], ls, fs, lm, tm, rm, bm))

    paper_style = paper_meta.get("style")
    paper_ls = paper_meta.get("line_spacing")
    if paper_style in ("lined", "grid") and paper_ls and int(paper_ls) != int(ls):
        warnings.append(
            "行距与纸张物理线距不一致：line_spacing={}，但 {} 的线距/格高是 {} px。"
            "字不会稳落在线上（横线纸会「骑线」）。想对齐就把 line_spacing 设成 {}。".format(
                ls, paper_label, int(paper_ls), int(paper_ls)))
    return errors, warnings


def capacity(p: dict, page_w: int, page_h: int, grid_layout: bool) -> tuple[int, int, int]:
    """粗算每行字数 / 每页行数 / 每页容量（按等宽汉字估）。"""
    step = p["word_spacing"] + p["font_size"]
    per_line = max(1, (page_w - p["left_margin"] - p["right_margin"]) // max(1, step))
    lines = max(1, (page_h - p["top_margin"] - p["bottom_margin"]) // p["line_spacing"])
    return per_line, lines, per_line * lines


# --------------------------------------------------------------------------- #
# 文本来源
# --------------------------------------------------------------------------- #
def read_input(args) -> tuple[str, str]:
    if args.text is not None:
        return args.text, "<--text>"
    if args.input is None:
        raise ValueError("需要 --input <文件|-> 或 --text <字符串>")
    if args.input == "-":
        return sys.stdin.read(), "<stdin>"

    path = os.path.abspath(args.input)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    ext = os.path.splitext(path)[1].lower()

    if ext in DOC_EXTS:
        sys.path.insert(0, SCRIPT_DIR)
        import extract as extract_mod
        extracted = extract_mod.extract(path, heading_marks=True)
        return extracted.text, os.path.basename(path)
    if ext in TEXT_EXTS or ext == "":
        sys.path.insert(0, SCRIPT_DIR)
        import extract as extract_mod
        return extract_mod.normalize_newlines(extract_mod.read_text_file(path)).strip("\n"), os.path.basename(path)

    log("[warn] 未知扩展名 {}，按纯文本读".format(ext))
    sys.path.insert(0, SCRIPT_DIR)
    import extract as extract_mod
    return extract_mod.normalize_newlines(extract_mod.read_text_file(path)).strip("\n"), os.path.basename(path)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def build_template(paper_img_path: str, params: dict, font, geometry: dict) -> handright.Template:
    with Image.open(paper_img_path) as im:
        background = im.convert("RGB")
    kwargs = {}
    for key in TEMPLATE_FIELDS:
        if key in params:
            kwargs[key] = params[key]
    kwargs["end_chars"] = geometry["end_chars"]
    if geometry["fill"] is not None:
        kwargs["fill"] = geometry["fill"]
    if geometry["grid_layout"]:
        kwargs["features"] = frozenset({handright.Feature.GRID_LAYOUT})
    return handright.Template(background=background, font=font, **kwargs)


def _page_pairs(pages, bleed_through):
    previous = None
    for page in pages:
        yield page, previous
        if bleed_through:
            previous = page


def main(argv=None, *, preset=None) -> int:
    ap = argparse.ArgumentParser(
        description="文本/文档 -> 手写风格 PNG / PDF（handright 驱动）")
    src = ap.add_argument_group("输入")
    src.add_argument("--input", default=None, help="输入文件（.docx/.pdf/.md/.txt）或 - 表示 stdin")
    src.add_argument("--text", default=None, help="直接给一段文字（优先于 --input）")

    ap.add_argument("--paper", action="append", default=None,
                    help="纸张 json（或 png）；可重复给多张，按页循环使用。默认 papers/a4_lined.json")
    ap.add_argument("--font", help="字体文件 .ttf/.otf/.ttc 路径（命名预设可省略）")
    ap.add_argument("--fallback-font", action="append", default=None, metavar="PATH",
                    help="缺字回退字体（可重复）。主字体画出来是空白的字（如 ∂ ² ³ ⁰ ·）"
                         "自动改用该字体渲染，其余字仍用 --font")

    ap.add_argument("--font-size", type=int, default=None, help="字号 px（= ImageFont.truetype 的 size）")
    ap.add_argument("--line-spacing", type=int, default=None, help="行距 px")
    ap.add_argument("--margins", default=None, help='边距 "左,上,右,下" px')
    ap.add_argument("--word-spacing", type=int, default=None, help="字间距 px（可为负）")
    ap.add_argument("--sigma", default=None,
                    help='高斯抖动 σ："line,font_size,word,x,y,theta"，theta 单位弧度')
    ap.add_argument("--param-json", default=None,
                    help="原工具风格的 13 键参数 json（缺项由 presets/default.json 与纸张补充）")
    ap.add_argument("--preset", default=preset or DEFAULT_PRESET,
                    help="预设 JSON 路径，或 careful_student / rush_ddl / normal_homework")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（固定后输出可复现）")
    ap.add_argument("--out", default=os.path.join(os.getcwd(), "render_out"), help="PNG 输出目录")
    ap.add_argument("--pdf", default=None, help="同时合成 PDF 到该路径")
    ap.add_argument("--dpi", type=int, default=300, help="PDF 的分辨率字段（默认 300，对应 A4 2480×3508）")
    ap.add_argument("--jobs", type=int, default=1, help="并行渲染页的进程数（默认 1）")
    ap.add_argument("--layout", choices=("auto", "flow", "grid"), default="auto",
                    help="排版方式：flow=按字宽流动；grid=按方格排；auto=flow")
    ap.add_argument("--end-chars", default=DEFAULT_END_CHARS, help="行尾禁则字符")
    ap.add_argument("--fill", default=None, help='字色，如 "0,0,0" 或 black（默认按纸张色彩模式取黑）')
    ap.add_argument("--strip-marks", action="store_true",
                    help="去掉行首 markdown 记号（# / - / 1. / >），手写稿更干净")
    ap.add_argument("--max-chars", type=int, default=None,
                    help="只渲染前 N 个字（先出 1 页预览、确认后再批量，用这个）")
    ap.add_argument("--allow-paper-mismatch", action="store_true",
                    help="忽略「参数文件绑定的纸张尺寸」与当前纸张不一致的报错")
    ap.add_argument("--check-only", action="store_true", help="只跑预检，不渲染")
    render_profiles.add_effect_arguments(ap)
    args = ap.parse_args(argv)
    profile = args.preset if args.preset in render_profiles.PROFILE_NAMES else None
    if not args.font and not profile:
        ap.error("需要 --font <字体文件> 或选择一个内置命名预设")
    try:
        preset_data = load_json(DEFAULT_PRESET)
        named_config = {}
        if profile:
            named_config = load_json(NAMED_PRESETS)
            overrides = named_config[profile]
        else:
            overrides = {} if os.path.abspath(args.preset) == DEFAULT_PRESET else load_json(args.preset)
        if not isinstance(overrides, dict):
            raise ValueError("预设 JSON 必须是对象")
        preset_data.update(overrides)
    except (OSError, ValueError, KeyError) as exc:
        log("[error] 无法读取预设：{}".format(exc))
        return 3
    if profile and args.fallback_font is None:
        args.fallback_font = [os.path.join(SKILL_DIR, "fonts", "LXGWWenKai-Regular.ttf")]

    t_start = time.perf_counter()
    log("[env] Python {} · Pillow {} · handright {}".format(
        ".".join(str(v) for v in sys.version_info[:3]),
        __import__("PIL").__version__, handright.__version__ if handright else "未安装"))
    if GETSIZE_SHIM_NOTE:
        log("[env] {}".format(GETSIZE_SHIM_NOTE))

    # ---- 纸张 -------------------------------------------------------------
    paper_args = args.paper or [DEFAULT_PAPER]
    papers = []
    for pa in paper_args:
        try:
            img_path, json_path = resolve_paper_paths(pa)
        except ValueError as exc:
            log("[error] {}".format(exc))
            return 3
        if img_path is None:
            log("[error] 找不到纸张图片：{}".format(os.path.abspath(pa)))
            return 3
        meta = load_json(json_path) if json_path else {}
        if not json_path:
            log("[warn] {} 没有配对 json，边距/行距只用预设值".format(os.path.basename(img_path)))
        papers.append({"img": img_path, "meta": meta, "json": json_path})

    # ---- 参数 -------------------------------------------------------------
    param_json = None
    declared = (None, "")
    try:
        if args.param_json:
            pj_path = os.path.abspath(args.param_json)
            param_json = load_json(pj_path)
            if not isinstance(param_json, dict):
                raise ValueError("参数 JSON 必须是对象")
            declared = declared_paper_size(pj_path, param_json)
            for key in param_json:
                if key not in (*PARAM_KEYS, *render_profiles.EFFECT_KEYS, "paper_size",
                               "background_size", "size", "background", "end_chars", "fill"):
                    log("[warn] 参数文件里的未知键 {}（已忽略）".format(key))
        params, origin = merge_params(args, papers[0]["meta"], param_json, preset_data)
        effects = render_profiles.resolve_effects(args, preset_data, param_json)
        if profile and not args.font:
            profile_font = preset_data.get("font")
            if not isinstance(profile_font, str) or not profile_font:
                raise ValueError("命名预设缺少有效的默认字体")
            font_dir = os.path.join(SKILL_DIR, "fonts")
            args.font = os.path.join(font_dir, profile_font)
            if effects.capture_style == "dorm_photo":
                pool = named_config.get("photo_font_pool", {}).get("S", [])
                candidates = (os.path.join(font_dir, name) for name in pool)
                args.font = next((path for path in candidates if os.path.isfile(path)), args.font)
        for i, paper in enumerate(papers):
            if i and effects.enabled:
                paper["params"], _ = merge_params(args, paper["meta"], param_json, preset_data)
            else:
                paper["params"] = params
    except (OSError, TypeError, ValueError, OverflowError) as exc:
        log("[error] 参数无效：{}".format(exc))
        return 3

    # ---- 文本 -------------------------------------------------------------
    try:
        text, text_label = read_input(args)
    except FileNotFoundError:
        log("[error] 输入文件不存在：{}".format(args.input))
        return 3
    except ValueError as exc:
        log("[error] {}".format(exc))
        return 3

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if args.strip_marks:
        text = strip_marks(text)
    if args.max_chars:
        if len(text) > args.max_chars:
            log("[preview] 只渲染前 {} 字（原文 {} 字），用于先看一页效果".format(
                args.max_chars, len(text)))
            text = text[:args.max_chars]
    if not text.strip():
        log("[error] 没有可渲染的文本：{} 抽出来是空的（扫描件 PDF 需要先 OCR，"
            "或换个能提取文字的输入）。".format(text_label))
        return 3

    end_chars = args.end_chars
    try:
        fill = parse_fill(args.fill) if args.fill else None
        if effects.enabled and fill is not None:
            channels = (fill,) if isinstance(fill, int) else fill
            if len(channels) not in (1, 3, 4) or any(not 0 <= channel <= 255 for channel in channels):
                raise ValueError("--fill 需要 0–255 的灰度值、RGB 或 RGBA")
    except ValueError as exc:
        log("[error] 字色无效：{}".format(exc))
        return 3
    # auto = flow：按字宽自然流动（ASCII 不会被拉成满格，混排观感最稳）
    # grid = handright 的 GRID_LAYOUT，一格正好一个字（稿纸观感，ASCII 会被拉宽）
    grid_layout = (args.layout == "grid")
    geometry = {"end_chars": end_chars, "fill": fill, "grid_layout": grid_layout}

    # ---- 预检 -------------------------------------------------------------
    all_errors, all_warnings = [], []
    per_paper_info = []
    for paper in papers:
        with Image.open(paper["img"]) as im:
            w, h = im.size
            mode = im.mode
        paper["size"] = (w, h)
        pp = paper["params"]
        if effects.enabled and (pp["font_size"] <= 0 or pp["line_spacing"] <= 0
                                or min(pp[k] for k in PX_KEYS if k.endswith("_margin")) < 0):
            all_errors.append("增量渲染要求字号和行距大于 0，边距不可为负")
            continue
        if effects.enabled and any(not math.isfinite(pp[key]) or pp[key] < 0 for key in SIGMA_KEYS):
            all_errors.append("增量渲染要求抖动参数为有限的非负数")
        if effects.needs_opencv and max(w, h) >= 32767:
            all_errors.append("OpenCV 效果要求纸张宽、高小于 32767 px")
        if effects.capture_style != "plain" and min(w, h) < 2:
            all_errors.append("拍摄效果要求纸张宽、高至少为 2 px")
        errs, warns = precheck(w, h, pp, paper["meta"], os.path.basename(paper["img"]),
                              declared, args.allow_paper_mismatch)
        all_errors += errs
        all_warnings += warns
        per_line, lines, cap = capacity(pp, w, h, grid_layout)
        per_paper_info.append({
            "label": os.path.basename(paper["img"]), "size": (w, h), "mode": mode,
            "style": paper["meta"].get("style"),
            "per_line": per_line, "lines": lines, "capacity": cap,
        })

    if all_warnings:
        for w_ in all_warnings:
            log("[warn] {}".format(w_))
    if all_errors:
        for e in all_errors:
            log("[error] {}".format(e))
        log("[error] 预检未通过（{} 项），没有渲染任何东西。".format(len(all_errors)))
        return 2

    for info in per_paper_info:
        hint = "（方格纸想要「一格一字」加 --layout grid）" if info["style"] == "grid" and not grid_layout else ""
        log("[paper] {} {}×{} mode={} 每行约 {} 字 · 每页约 {} 行 · 容量约 {} 字{}".format(
            info["label"], info["size"][0], info["size"][1], info["mode"],
            info["per_line"], info["lines"], info["capacity"], hint))

    keys = ("font_size", "line_spacing", "left_margin", "top_margin", "right_margin",
            "bottom_margin", "word_spacing")
    log("[param] " + " ".join("{}={}".format(k, params[k]) for k in keys))
    log("[param] " + " ".join("{}={}".format(k, params[k]) for k in SIGMA_KEYS))
    log("[param] seed={} layout={} end_chars={!r} fill={} jobs={}".format(
        args.seed, "grid" if grid_layout else "flow", end_chars,
        "auto" if fill is None else fill, args.jobs))
    log("[param] 来源：" + " ".join("{}:{}".format(k, origin.get(k, "-")) for k in keys))

    if effects.enabled:
        log("[effects] preset={} capture={} bleed={} gutter={}".format(
            profile or "custom", effects.capture_style, effects.enable_bleed_through, effects.gutter_side))
    if args.check_only:
        log("[check] 预检通过（--check-only，未渲染）")
        return 0

    if not effects.enabled and handright is None:
        log("[error] 原版渲染需要 handright。请用已配置的 Python 环境，"
            "或按 SKILL.md 安装 requirements.lock.txt。")
        return 1

    if effects.needs_opencv:
        try:
            page_effects.require_opencv()
        except ImportError as exc:
            log("[error] 拍摄、书脊和透字效果需要 OpenCV / NumPy。"
                "请在当前环境安装 requirements-effects.txt：{}".format(exc))
            return 3

    # ---- 字体 -------------------------------------------------------------
    font_path = os.path.abspath(args.font)
    if not os.path.exists(font_path):
        log("[error] 字体文件不存在：{}（字体要自备，见 fonts/README.md）".format(args.font))
        return 3
    try:
        font = ImageFont.truetype(font_path, size=int(params["font_size"]))
    except OSError as exc:
        log("[error] 字体打不开：{}：{}（.ttc 需要 index 参数，可先转成 .ttf）".format(
            args.font, exc))
        return 3

    seed = args.seed
    coverage_text = text
    if effects.enabled:
        if seed is None:
            seed = secrets.randbits(52)
        tokens = handwriting_layout.tokenize(text, effects.script_notation, effects.scratch_markup)
        if effects.scratch_rate:
            tokens = handwriting_layout.insert_corrections(tokens, effects.scratch_rate, seed)
            coverage_text += "".join(token.typo for token in tokens)

    # ---- 缺字回退（可选） --------------------------------------------------
    fallbacks = {}
    if args.fallback_font:
        fallbacks, note = _find_font_fallbacks(coverage_text, font, args.fallback_font, params["font_size"])
        log("[env] {}".format(note))

    # ---- 渲染 -------------------------------------------------------------
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    t_render = time.perf_counter()

    with ExitStack() as cleanup:
        pool = cleanup.enter_context(multiprocessing.Pool(processes=args.jobs)) if args.jobs > 1 else None
        if effects.enabled:
            fallback_paths = {char: face.path for char, face in fallbacks.items()}
            plans = handwriting_layout.plan_pages(tokens, papers, font_path, fallback_paths,
                                                  geometry, effects, seed)
            renderer = partial(page_effects.render_page, font=font_path, fallbacks=fallback_paths,
                               geometry=geometry, effects=effects)
            jobs = _page_pairs(plans, effects.enable_bleed_through)
            images = (pool.imap if pool else map)(renderer, jobs)
        else:
            if fallbacks:
                _install_font_fallback(fallbacks, cleanup)
            templates = [build_template(paper["img"], params, font, geometry) for paper in papers]
            template_arg = templates[0] if len(templates) == 1 else tuple(templates)
            images = ((image, {}) for image in handright.handwrite(
                text, template_arg, seed=seed, mapper=pool.map if pool else map))
        written = []
        for i, (img, page_metadata) in enumerate(images, start=1):
            path = os.path.join(out_dir, "page_{:03d}.png".format(i))
            img.save(path, format="PNG", optimize=True)
            written.append({
                "path": path, "size": img.size, "mode": img.mode,
                "bytes": os.path.getsize(path), "sha256": sha256_of(path),
                **page_metadata,
            })

    elapsed_ms = int(round((time.perf_counter() - t_render) * 1000))

    for item in written:
        log("[page] {} {}×{} mode={} {} bytes sha256={}".format(
            os.path.basename(item["path"]), item["size"][0], item["size"][1],
            item["mode"], item["bytes"], item["sha256"]))

    pdf_info = None
    if args.pdf:
        pdf_path = os.path.abspath(args.pdf)
        pdf_dir = os.path.dirname(pdf_path)
        if pdf_dir:
            os.makedirs(pdf_dir, exist_ok=True)
        pages = []
        for item in written:
            with Image.open(item["path"]) as page:
                pages.append(page.convert("RGB"))
        first, rest = pages[0], pages[1:]
        first.save(pdf_path, "PDF", save_all=True, append_images=rest, resolution=args.dpi)
        pdf_info = {"path": pdf_path, "bytes": os.path.getsize(pdf_path),
                    "sha256": sha256_of(pdf_path)}

    total_ms = int(round((time.perf_counter() - t_start) * 1000))
    log("[summary] 渲染 {} ms · 总计 {} ms · {} 页 · 文本 {} 字 · 输出 {}".format(
        elapsed_ms, total_ms, len(written), len(text), out_dir))
    if pdf_info:
        with Image.open(written[0]["path"]) as im0:
            w0, h0 = im0.size
        log("[pdf] {} · {} 页 · {} bytes · sha256={} · dpi={} · 首页物理尺寸≈{:.1f}×{:.1f} pt".format(
            pdf_info["path"], len(written), pdf_info["bytes"], pdf_info["sha256"], args.dpi,
            w0 * 72.0 / args.dpi, h0 * 72.0 / args.dpi))

    summary = {
        "input": text_label, "chars": len(text), "seed": seed,
        "elapsed_ms": elapsed_ms, "total_ms": total_ms,
        "params": params, "param_origin": origin,
        "layout": "grid" if grid_layout else "flow",
        "pages": [{k: v for k, v in item.items() if k != "path"} | {"name": os.path.basename(item["path"])}
                  for item in written],
        "pdf": pdf_info,
    }
    if effects.enabled:
        summary.update(preset=profile, effects=asdict(effects))
    with open(os.path.join(out_dir, "render_summary.json"), "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
