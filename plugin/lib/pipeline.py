#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手写稿流水线：纸张照片自动找线 → 调 handright 渲染 → 线条粗细归一 → 合成 PDF。

用法：
  python pipeline.py --text in.txt --font fonts/x.ttf --paper paper.jpg --out outdir [--name 文件基名]
不带 --paper 时使用内置的 a4 横线纸。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

SKILL = "/root/.dsh/skills/handwriting"
PY = os.path.join(SKILL, ".venv/bin/python")
RENDER = os.path.join(SKILL, "scripts/render.py")
PATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_FONT_SIZE = 70


DIGIT_DONOR = os.path.join(SKILL, "fonts/李国夫手写体_含伕.ttf")
# 除 0-9 外，还要从李国夫取字形的汉字（可用 HW_DONOR_CHARS 覆盖）
DONOR_EXTRA = os.environ.get("HW_DONOR_CHARS", "因")
DONOR_CHARS = "0123456789" + DONOR_EXTRA
_DIGIT_CACHE = {}


def hand_digits(font_path):
    """把选定字体里的阿拉伯数字换成李国夫手写体的数字，返回临时字体路径。"""
    try:
        if os.path.abspath(font_path) == os.path.abspath(DIGIT_DONOR):
            return font_path
        key = (font_path, os.path.getmtime(font_path))
        if key in _DIGIT_CACHE:
            return _DIGIT_CACHE[key]

        from fontTools.ttLib import TTFont
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.pens.transformPen import TransformPen
        from fontTools.misc.transform import Transform
        import hashlib

        donor = TTFont(DIGIT_DONOR)
        dcmap = donor.getBestCmap()
        dglyf = donor["glyf"]
        dgs = donor.getGlyphSet()
        d_upm = donor["head"].unitsPerEm

        tgt = TTFont(font_path)
        tcmap = tgt.getBestCmap()
        t_upm = tgt["head"].unitsPerEm
        tglyf = tgt["glyf"]
        hmtx = tgt["hmtx"]
        gs = tgt.getGlyphSet()
        scale = t_upm / float(d_upm)

        changed = 0
        for ch in DONOR_CHARS:
            dn = dcmap.get(ord(ch))
            tn = tcmap.get(ord(ch))
            if not dn or not tn or dn not in dglyf:
                continue
            adv = hmtx[tn][0]
            g = dglyf[dn]
            if getattr(g, "numberOfContours", 0) == 0:
                continue
            w = (g.xMax - g.xMin) * scale
            h = (g.yMax - g.yMin) * scale
            dx = (adv - w) / 2.0 - g.xMin * scale
            dy = -g.yMin * scale
            pen = TTGlyphPen(gs)
            dgs[dn].draw(TransformPen(pen, Transform(scale, 0, 0, scale, dx, dy)))
            tglyf[tn] = pen.glyph()
            changed += 1
        if not changed:
            return font_path

        tag = hashlib.md5(("%s|%s|%s" % (font_path, key[1], DONOR_CHARS)).encode()).hexdigest()[:10]
        out_dir = os.path.join(tempfile.gettempdir(), "hw-fonts")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "%s-digits.ttf" % tag)
        tgt.save(out)
        _DIGIT_CACHE[key] = out
        return out
    except Exception:
        return font_path


# ───────────────────────── 纸张分析 ─────────────────────────
def _deskew(img):
    """实拍照片先按横线倾角扶正，避免整页斜着导致横线检测错位。"""
    try:
        import cv2
        g = np.asarray(img.convert("L"))
        h, w = g.shape
        edges = cv2.Canny(g, 40, 120)
        segs = cv2.HoughLinesP(edges, 1, np.pi / 1800, threshold=150,
                               minLineLength=int(w * 0.4), maxLineGap=40)
        angs = []
        if segs is not None:
            for x1, y1, x2, y2 in segs.reshape(-1, 4):
                a = float(np.degrees(np.arctan2(int(y2) - int(y1), int(x2) - int(x1))))
                if abs(a) < 15:
                    angs.append(a)
        if not angs:
            return img
        ang = float(np.median(angs))
        if abs(ang) < 0.05:
            return img
        M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ang, 1.0)
        rot = cv2.warpAffine(np.asarray(img.convert("RGB")), M, (w, h),
                             flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
        return Image.fromarray(rot)
    except Exception:
        return img


def _line_rows(img):
    """返回纸面上横线的 y 中心（升序）。红线和灰线都能识别。"""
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


def _straighten(img, lines):
    """把不均匀行距（透视）拉成等距，返回 (新图, 行距, 首行 y)。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w, _ = a.shape
    if len(lines) < 4:
        return img, None, None
    span = lines[-1] - lines[0]
    s = span / (len(lines) - 1)
    targets = [lines[0] + s * i for i in range(len(lines))]
    anchors_t = [0.0] + targets + [float(h - 1)]
    anchors_s = [0.0] + [float(v) for v in lines] + [lines[-1] + (h - 1 - targets[-1])]
    rows = np.arange(h, dtype=float)
    mapped = np.clip(np.interp(rows, anchors_t, anchors_s), 0, h - 1)
    i0 = np.floor(mapped).astype(int)
    i1 = np.minimum(i0 + 1, h - 1)
    frac = (mapped - i0)[:, None, None]
    out = (a[i0] * (1 - frac) + a[i1] * frac).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out), float(s), float(targets[0])


def _clean_lines(lines, height):
    """去掉页边噪点与贴近的重复线。"""
    lines = [y for y in lines if height * 0.01 < y < height * 0.985]
    if len(lines) < 2:
        return lines
    diffs = sorted(b - a for a, b in zip(lines, lines[1:]))
    unit = diffs[len(diffs) // 2] or 100
    out = [lines[0]]
    for y in lines[1:]:
        if y - out[-1] > unit * 0.45:
            out.append(y)
    return out


def _divider_bottom(raw_lines, height):
    """抬头下方常有一条双线（两根靠得很近的线）。返回它下面那根的位置；
    找不到返回 0。写字的首行从这个位置再往下一行开始。"""
    if len(raw_lines) < 6:
        return 0
    diffs = sorted(b - a for a, b in zip(raw_lines, raw_lines[1:]))
    unit = diffs[len(diffs) // 2] or 100
    for a, b in zip(raw_lines, raw_lines[1:]):
        if a > height * 0.32:
            break
        if 0 < b - a < unit * 0.35:
            return b
    return 0


def fit_a4(img):
    """等比缩放到 A4 宽，超高的裁掉，不够的用纸色补到底部。"""
    w, h = img.size
    scale = 2480.0 / w
    resized = img.resize((2480, max(1, int(round(h * scale)))), Image.LANCZOS)
    if resized.height >= 3508:
        return resized.crop((0, 0, 2480, 3508))
    out = Image.new("RGB", (2480, 3508), tuple(np.asarray(resized).reshape(-1, 3).mean(axis=0).astype(int)))
    out.paste(resized, (0, 0))
    return out


def glyph_bottom(font_path, font_size):
    """该字体「国」字墨迹底边相对绘制原点的偏移（正数向下）。"""
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(font_path, font_size)
        _l, _t, _r, bottom = f.getbbox("国")
        return int(bottom)
    except Exception:
        return int(round(font_size * 0.94))


def header_bottom(img, limit=None):
    """抬头彩色油墨（校名/校徽）的最后一行；只看 limit 行以上，避免把红横线算进来。"""
    top = int(limit) if limit else int(img.height * 0.3)
    a = np.asarray(img.convert("RGB")).astype(int)[: max(1, top)]
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    colored = (R - G > 25) & (R - B > 25) & (R > 90)
    rows = np.where(colored.sum(axis=1) > a.shape[1] * 0.01)[0]
    return int(rows.max()) if rows.size else 0


def first_clear_line(img, lines, font_size):
    """从上往下找第一条上方有足够空白的线（避开校名、logo）。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w, _ = a.shape
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    ink = ((R - G > 25) & (R - B > 25) & (R > 90)) | ((R < 120) & (G < 120) & (B < 120))
    span = int(font_size * 1.35)
    for y in lines:
        y0 = max(0, y - span)
        band = ink[y0:max(y0 + 1, y - 4), int(w * 0.04):int(w * 0.92)]
        if band.mean() < 0.02:   # 上方要够干净才写，避开校名、logo、双线
            return y
    return lines[0] if lines else 0


def snap_grid(img, L):
    """把横线吸附到 首行 + L*i 的整数网格上，消掉照片透视残留的行距漂移。"""
    lines = _clean_lines(_line_rows(img), img.height)
    if len(lines) < 4 or L <= 0:
        return img, None
    targets = [lines[0] + L * i for i in range(len(lines))]
    a = np.asarray(img).astype(int)
    h, w, _ = a.shape
    anchors_t = [0.0] + targets + [float(h - 1)]
    anchors_s = [0.0] + [float(v) for v in lines] + [lines[-1] + (h - 1 - targets[-1])]
    rows = np.arange(h, dtype=float)
    mapped = np.clip(np.interp(rows, anchors_t, anchors_s), 0, h - 1)
    i0 = np.floor(mapped).astype(int)
    i1 = np.minimum(i0 + 1, h - 1)
    frac = (mapped - i0)[:, None, None]
    out = (a[i0] * (1 - frac) + a[i1] * frac).clip(0, 255).astype(np.uint8)
    return Image.fromarray(out), float(targets[0])


def prepare_paper(path, workdir, font_size=DEFAULT_FONT_SIZE, font_path=None):
    """返回 render.py 用的 --paper 路径与行距/边距参数。"""
    if path is None:
        paper_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../assets/paper_cqupt.json")
        if not os.path.exists(paper_json):
            paper_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../assets/paper_a4.json")
        paper_json = os.path.normpath(paper_json)
        try:
            cfg = json.load(open(paper_json, encoding="utf8"))
            return paper_json, {
                "--line-spacing": str(int(cfg.get("line_spacing", 127))),
                "--margins": "%d,%d,%d,%d" % (
                    int(cfg.get("left_margin", 96)), int(cfg.get("top_margin", 420)),
                    int(cfg.get("right_margin", 150)), int(cfg.get("bottom_margin", 300))),
            }
        except Exception:
            return paper_json, {}

    img = Image.open(path).convert("RGB")
    if img.width != 2480:
        img = img.resize((2480, max(1, int(round(img.height * 2480 / img.width)))), Image.LANCZOS)

    img = _deskew(img)
    H = img.height
    raw = _line_rows(img)
    divider = _divider_bottom(raw, H)
    if divider:
        raw = [y for y in raw if y > divider + 40]
    lines = _clean_lines(raw, H)

    divider = _divider_bottom(lines, H)
    if divider:
        # 抬头下方那条双线不写字，从它下面第一条单线开始
        below = [y for y in lines if y > divider + 40]
        if len(below) >= 3:
            lines = below
    # 没有双线可依时：第一条线若落在页面上部（抬头区），就整体下移一行
    if lines and not divider and lines[0] < H * 0.22 and len(lines) >= 4:
        lines = lines[1:]
    straight, spacing, first_y = _straighten(img, lines)

    if spacing and 40 <= spacing <= 420:
        k = 3508.0 / straight.height
        paper_png = os.path.join(workdir, "paper_straight.png")
        page = fit_a4(straight)
        L = int(round(spacing * k))
        page, snapped_first = snap_grid(page, L)
        page.save(paper_png)
        s = float(L)
        first = snapped_first if snapped_first is not None else first_y * k
        # 字浮在横线上方，不留压线（目标 gap=-8px）
        bottom = glyph_bottom(font_path, font_size) if font_path else int(font_size * 0.94)
        top = int(round(first - 8 - bottom - s + font_size))
        min_top = max(24, int(round(top)) - 30)  # 校准只允许小幅上移，别顶到抬头
        return paper_png, {
            "--line-spacing": str(int(round(s))),
            "__min_top": min_top,
            "--margins": "%d,%d,%d,%d" % (
                int(round(2480 * 0.039)), max(24, int(round(top))),
                int(round(2480 * 0.06)), int(round(3508 * 0.085))),
        }

    paper_png = os.path.join(workdir, "paper_raw.png")
    fit_a4(straight).save(paper_png)
    return paper_png, {"--line-spacing": "127", "--margins": "96,420,150,300"}


def page_gaps(png_path):
    """整页每一行「字底 − 最近横线」的差值列表。"""
    img = Image.open(png_path).convert("RGB")
    lines = _line_rows(img)
    if not lines:
        return []
    a = np.asarray(img).astype(int)
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    neutral = (abs(R - G) < 42) & (abs(R - B) < 42) & (abs(G - B) < 42)
    g = np.asarray(img.convert("L")).astype(int)
    ink = ((g < 120) & neutral).sum(axis=1)
    rows = [y for y in range(len(ink)) if ink[y] > 8]
    bands = []
    for y in rows:
        if bands and y - bands[-1][-1] <= 12:
            bands[-1].append(y)
        else:
            bands.append([y])
    bands = [b for b in bands if b[-1] - b[0] > 25]
    return [b[-1] - min(lines, key=lambda l: abs(l - b[-1])) for b in bands]


def baseline_gap(png_path):
    """首行字底与最近横线的差值：正值=字浮在线上方，负值=字压过线。"""
    img = Image.open(png_path).convert("RGB")
    lines = _line_rows(img)
    if not lines:
        return 0
    a = np.asarray(img).astype(int)
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    neutral = (abs(R - G) < 42) & (abs(R - B) < 42) & (abs(G - B) < 42)
    g = np.asarray(img.convert("L")).astype(int)
    ink = ((g < 120) & neutral).sum(axis=1)
    rows = [y for y in range(len(ink)) if ink[y] > 8]
    bands = []
    for y in rows:
        if bands and y - bands[-1][-1] <= 12:
            bands[-1].append(y)
        else:
            bands.append([y])
    bands = [b for b in bands if b[-1] - b[0] > 30]
    if not bands:
        return 0
    bottom = bands[0][-1]
    near = min(lines, key=lambda l: abs(l - bottom))
    return int(round(near - bottom))


# ───────────────────────── 笔画粗细归一 ─────────────────────────
def ink_metrics(rgb):
    """返回 (墨迹掩膜, 估算笔画宽度 px)。只认近中性的深色像素，避开红/蓝横线。"""
    a = np.asarray(rgb.convert("RGB")).astype(np.int16)
    R, G, B = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    g = np.asarray(rgb.convert("L")).astype(np.int16)
    neutral = (abs(R - G) < 42) & (abs(R - B) < 42) & (abs(G - B) < 42)
    try:
        import cv2
        bg = cv2.blur(g.astype(np.float32), (25, 25))
        darker = (bg - g) > 45
    except Exception:
        darker = g < 130
    mask = ((g < 150) & neutral & darker).astype(np.uint8)
    if mask.sum() == 0:
        return mask, 0.0
    try:
        import cv2
    except Exception:
        return mask, 0.0
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    vals = dist[dist > 0]
    if vals.size == 0:
        return mask, 0.0
    return mask, float(vals.mean() * 4.0)


def normalize_weight(src_png, dst_png, target):
    """把页面墨迹的笔画宽度调到 target 附近，文字颜色保持原样。"""
    try:
        import cv2
    except Exception:
        Image.open(src_png).save(dst_png)
        return None
    rgb = Image.open(src_png).convert("RGB")
    arr = np.asarray(rgb)
    mask, width = ink_metrics(rgb)
    if width <= 0 or target <= 0:
        rgb.save(dst_png)
        return None

    # 按比例决定蚀刻/膨胀的步数：四舍五入会让「差一点点」的档位失效，所以按比值判
    ratio = target / width if width > 0 else 1.0
    if ratio < 0.93:
        steps = -1 if ratio > 0.78 else -2
    elif ratio > 1.07:
        steps = 1 if ratio < 1.3 else 2
    else:
        steps = 0
    delta = steps

    m = mask
    if steps > 0:
        for _ in range(steps):
            m = cv2.dilate(m, np.ones((3, 3), np.uint8))
    elif steps < 0:
        for _ in range(-steps):
            m = cv2.erode(m, np.ones((3, 3), np.uint8))

    if delta == 0:
        rgb.save(dst_png)
        return {"font_width": round(width, 2), "target": round(target, 2), "adjust": 0}

    alpha = cv2.GaussianBlur(m.astype(np.float32), (3, 3), 0).clip(0, 1)[:, :, None]
    out = arr.astype(np.float32) * (1 - alpha) + np.array([24, 24, 26], np.float32) * alpha
    Image.fromarray(out.clip(0, 255).astype(np.uint8)).save(dst_png)
    return {"font_width": round(width, 2), "target": round(target, 2), "adjust": delta}


def calibration_width(font, workdir, font_size):
    """用参考字体渲染一行，量出目标笔画宽度。"""
    cal_txt = os.path.join(workdir, "cal.txt")
    with open(cal_txt, "w", encoding="utf8") as fh:
        fh.write("永字八法")
    out = os.path.join(workdir, "cal")
    cmd = [
        PY, RENDER, "--input", cal_txt,
        "--paper", os.path.join(SKILL, "papers/a4_lined.json"),
        "--font", os.path.join(SKILL, "fonts/李国夫手写体_含伕.ttf"),
        "--fallback-font", os.path.join(SKILL, "fonts/LXGWWenKai-Regular.ttf"),
        "--font-size", str(font_size), "--seed", "7", "--out", out,
    ]
    env = dict(os.environ, PYTHONPATH=PATCH)
    subprocess.run(cmd, env=env, check=True, capture_output=True)
    png = os.path.join(out, "page_001.png")
    if not os.path.exists(png):
        return 0.0
    _, w = ink_metrics(Image.open(png).convert("RGB"))
    return w


# ───────────────────────── 主流程 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True)
    ap.add_argument("--font", required=True)
    ap.add_argument("--paper")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default="手写稿")
    ap.add_argument("--font-size", type=int, default=DEFAULT_FONT_SIZE)
    ap.add_argument("--preset", default="careful_student")
    ap.add_argument("--header", default="")
    ap.add_argument("--no-normalize", action="store_true")
    ap.add_argument("--format", default="both", choices=["png", "pdf", "both"])
    ap.add_argument("--status", default="")
    ap.add_argument("--weight", default="thin", choices=["thin", "normal", "thick"])
    ap.add_argument("--no-align", action="store_true")
    ap.add_argument("--plain-digits", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    work = tempfile.mkdtemp(prefix="hw-")
    font_size = args.font_size

    # 抬头
    text_path = args.text
    if args.header.strip():
        with open(args.text, encoding="utf8") as fh:
            body = fh.read()
        text_path = os.path.join(work, "with_header.txt")
        with open(text_path, "w", encoding="utf8") as fh:
            fh.write(args.header.strip() + "\n\n" + body)

    paper, geom = prepare_paper(args.paper, work, font_size, args.font)

    render_font = hand_digits(args.font) if not args.plain_digits else args.font
    raw = os.path.join(work, "raw")
    cmd = [
        PY, RENDER, "--input", text_path, "--paper", paper,
        "--font", render_font, "--fallback-font", os.path.join(SKILL, "fonts/LXGWWenKai-Regular.ttf"),
        "--font-size", str(font_size), "--seed", "7", "--preset", args.preset,
        "--jobs", "2", "--out", raw,
    ]
    for k, v in geom.items():
        if k.startswith("__"):
            continue
        cmd += [k, v]
    env = dict(os.environ, PYTHONPATH=PATCH)
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    # 压线校准：渲染后量一次字底与横线的差，最多修两轮
    for _ in range(3):
        if proc.returncode != 0 or args.no_align:
            break
        pages_now = sorted(p for p in os.listdir(raw) if p.startswith("page_"))
        if not pages_now or "--margins" not in geom:
            break
        gaps = page_gaps(os.path.join(raw, pages_now[0]))
        if not gaps:
            break
        gaps.sort()
        gap = gaps[len(gaps) // 2] + 8  # 目标：字底在横线上方 8px，不压线
        if os.environ.get("HW_DEBUG"):
            sys.stderr.write("[align] median=%d shift=%d margins=%s\n" % (gaps[len(gaps)//2], gap, geom.get("--margins")))
        if abs(gap) < 3:
            break
        left, top, right, bottom_m = [int(x) for x in geom["--margins"].split(",")]
        # page_gaps 是「字底 − 横线」：正值说明字在横线下方，要往上提；目标 -8
        floor = max(24, int(geom.get("__min_top", 24)))
        geom["--margins"] = "%d,%d,%d,%d" % (left, max(floor, top - gap), right, bottom_m)
        for i, c in enumerate(cmd):
            if c == "--margins":
                cmd[i + 1] = geom["--margins"]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)

    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        if args.status:
            with open(args.status, "w", encoding="utf8") as fh:
                json.dump({"state": "error", "error": "渲染失败"}, fh, ensure_ascii=False)
        return 2

    pages = sorted(p for p in os.listdir(raw) if p.startswith("page_") and p.endswith(".png"))
    if not pages:
        sys.stderr.write("没有生成任何页面\n")
        return 3

    factor = {"thin": 0.62, "normal": 0.80, "thick": 1.0}[args.weight]
    target = 0.0 if args.no_normalize else calibration_width(args.font, work, font_size) * factor
    report = []
    finals = []
    for i, p in enumerate(pages, 1):
        src = os.path.join(raw, p)
        dst = os.path.join(args.out, f"{args.name}_{i:02d}.png")
        rep = normalize_weight(src, dst, target)
        finals.append(dst)
        report.append({"page": i, "file": os.path.basename(dst), **(rep or {})})

    # ── 上交前自检：压线 / 越界 / 空白页 / 缺字 ──
    check = {"ok": True, "issues": [], "blank_pages": [], "pages": []}
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from selfcheck import check_pages
        fallback_font = os.path.join(SKILL, "fonts/LXGWWenKai-Regular.ttf")
        check = check_pages(finals, text_path, args.font, fallback_font)
        dropped = list(check.get("blank_pages") or [])
        if dropped:
            for i, f in enumerate(finals, 1):
                if i in dropped:
                    try:
                        os.remove(f)
                    except Exception:
                        pass
            finals = [f for i, f in enumerate(finals, 1) if i not in dropped]
            report = [r for r in report if r.get("page") not in dropped]
            check = check_pages(finals, text_path, args.font, fallback_font)
            check["dropped_blank_pages"] = dropped
    except Exception as e:
        check = {"ok": True, "issues": ["自检程序异常：%s" % e], "blank_pages": [], "pages": []}

    pdf_path = ""
    if args.format in ("pdf", "both"):
        imgs = [Image.open(f).convert("RGB") for f in finals]
        pdf_path = os.path.join(args.out, f"{args.name}.pdf")
        imgs[0].save(pdf_path, save_all=True, append_images=imgs[1:], resolution=300.0)
    if args.format == "png":
        for f in finals:
            pass
    elif args.format == "pdf":
        for f in finals:
            os.remove(f)

    payload = {
        "pages": len(finals),
        "pdf": pdf_path,
        "images": [f for f in finals if os.path.exists(f)],
        "weight": report,
        "check": check,
    }
    if args.status:
        with open(args.status, "w", encoding="utf8") as fh:
            json.dump({"state": "done", **payload}, fh, ensure_ascii=False)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
