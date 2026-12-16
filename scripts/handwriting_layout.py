"""Incremental typography. Plan pages in order, then rasterize them independently."""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, replace
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# SYMBOL_FONT_V1: > < ∪ Σ 改用手绘符号字体
_SYMFONT_PATH = "/root/.dsh/skills/handwriting-v1/fonts/手写符号.ttf"
_SYMFONT = {">": _SYMFONT_PATH, "<": _SYMFONT_PATH, "∪": _SYMFONT_PATH, "Σ": _SYMFONT_PATH}


CLOSING = frozenset("，。！？；：、…,.!?;:%％)]}）】》」』”’")
SENTENCE_END = frozenset("。！？；…!?;.")
SCRIPT = re.compile(r"([_^])(?:\{([^{}\n]+)\}|([0-9]+|[^\W\d_](?![^\W\d_])))")
DELETION = re.compile(r"\[del:([^\]\n]+)\]")
HAN_TYPOS = {
    "物": "务勿", "实": "时石", "验": "研焰", "笔": "比必", "记": "计纪", "录": "路鹿",
    "观": "关官", "察": "查茶", "温": "文闻", "度": "渡杜", "纸": "只止", "速": "素诉",
    "算": "蒜", "两": "量亮", "组": "祖阻", "影": "映景", "式": "试事", "间": "尖肩",
    "复": "付副", "习": "席袭", "数": "树术", "线": "现限", "放": "方芳", "下": "夏吓",
    "水": "谁", "降": "将讲", "静": "净镜", "写": "谢斜", "字": "自", "风": "封峰",
    "新": "心辛", "气": "汽器", "距": "具句", "次": "刺赐", "用": "勇涌",
}


@dataclass(frozen=True)
class Token:
    char: str
    upper: str = ""
    lower: str = ""
    deletion: int | None = None
    typo: str = ""


@dataclass(frozen=True)
class Glyph:
    char: str
    path: str
    size: int
    x: float
    y: float


@dataclass(frozen=True)
class Slot:
    token: Token
    x: float
    width: float
    squeezed: bool


@dataclass(frozen=True)
class Page:
    paper: str
    size: tuple[int, int]
    params: dict
    rows: tuple[tuple[Slot, ...], ...]
    first_baseline: int
    seed: int
    phase: float
    fatigue_start: float
    fatigue_end: float


def tokenize(text: str, scripts: bool, scratch_markup: bool) -> list[Token]:
    tokens = []
    i = 0
    end_del = -1
    deletion = None
    while i < len(text):
        if i > end_del and deletion is not None:
            deletion = None
        match = DELETION.match(text, i) if scratch_markup and deletion is None else None
        if match:
            deletion = i
            i, end_del = match.start(1), match.end(1)
        if deletion is not None and i == end_del:
            i += 1
            deletion = None
            continue
        char = text[i]
        i += 1
        if scripts and char == "\\" and i < len(text) and text[i] in "_^\\":
            tokens.append(Token(text[i], deletion=deletion))
            i += 1
            continue
        marks = {}
        if scripts and not char.isspace() and char not in "_^\\" and char not in CLOSING:
            limit = end_del if deletion is not None else len(text)
            while match := SCRIPT.match(text, i, limit):
                mark, group, single = match.groups()
                if mark in marks:
                    break
                marks[mark] = group or single
                i = match.end()
        tokens.append(Token(char, marks.get("^", ""), marks.get("_", ""), deletion))
    return tokens


@lru_cache(maxsize=96)
def font_at(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


@lru_cache(maxsize=8192)
def metrics(path: str, size: int, char: str):
    font = font_at(path, size)
    return font.getlength(char), font.getbbox(char, anchor="ls")


def is_han(char: str) -> bool:
    code = ord(char)
    return (0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF
            or 0xF900 <= code <= 0xFAFF or 0x20000 <= code <= 0x323AF)


def insert_corrections(tokens: list[Token], rate: float, seed: int) -> list[Token]:
    """Attach handwritten mistakes to their correct tokens before fitting lines."""
    if not rate:
        return tokens
    events = random.Random(seed)
    rng = random.Random(f"{seed}:typo-glyphs")
    result = list(tokens)
    for i, token in enumerate(tokens):
        char = token.char
        if token.deletion is not None or token.upper or token.lower or not char.isalnum():
            continue
        if events.random() >= rate:
            continue
        neighbors = [other.char for other in tokens[max(0, i - 3):i + 4] if other.char != char]
        if is_han(char):
            candidates = HAN_TYPOS.get(char) or [c for c in neighbors if is_han(c)] or "的了在又可"
        elif char.isascii() and char.isdigit():
            candidates = [c for c in neighbors if c.isascii() and c.isdigit()] or "1234567890"
        elif char.isascii():
            alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if char.isupper() else "abcdefghijklmnopqrstuvwxyz"
            candidates = [c for c in neighbors if c in alphabet] or alphabet
        else:
            continue
        choices = list(dict.fromkeys(c for c in candidates if c != char))
        count = 2 if len(choices) > 1 and rng.random() < 0.30 else 1
        result[i] = replace(token, typo="".join(rng.sample(choices, count)))
    return result


def glyph_group(token: Token, size: int, font: str, fallbacks: dict[str, str], word_spacing=0):
    """Measure one indivisible slot. The first glyph stays the original base character."""
    if token.char.isspace():
        space = "    " if token.char == "\t" else token.char
        return (), metrics(font, size, space)[0]

    path = _SYMFONT.get(token.char) or fallbacks.get(token.char, font)   # SYMBOL_FONT_V1
    # PUNCT_SMALL_V1: 标点统一缩到 60%，坐在基线上（不靠 _{} 标记，避免 CLOSING 字符后失效）
    _PUNCT = "，。、；：！？,.;:!?"
    if token.char in _PUNCT and not token.upper and not token.lower:
        size = max(1, round(size * 0.60))
    advance, bounds = metrics(path, size, token.char)
    left = min(0, bounds[0])
    right = max(advance, bounds[2])
    baseline = size * 0.08 if token.char.isascii() and token.char.isalnum() else 0
    glyphs = [Glyph(token.char, path, size, -left, baseline)]
    for text, sign in ((token.upper, -1), (token.lower, 1)):
        small = max(1, round(size * 0.60))
        # CENTER_SCRIPT_V1: 上下标在基字符上方居中（分数需要分子分母对齐），没有基字符内容时靠右
        _w = sum(metrics(fallbacks.get(c, font), small, c)[0] for c in text)
        x = max(0.0, (advance - _w) / 2) if token.char not in " -—" else advance - left
        for char in text:
            script_font = fallbacks.get(char, font)
            width, box = metrics(script_font, small, char)
            # 标点做成「小号角标」时不要沉到基线以下：改用尺寸的 0.08，坐在线上
            PUNCT = "，。、；：！？,.;:!?）】》」』”’"
            drop = 0.08 if (sign > 0 and char in PUNCT) else 0.35
            glyphs.append(Glyph(char, script_font, small, x, baseline + sign * size * drop))
            right = max(right, x + left + box[2])
            x += width
        if text:
            right = max(right, x + left)
    extent = max(1, right - left)
    if not token.typo:
        return tuple(glyphs), extent

    prefix = []
    x = 0.0
    for char in token.typo:
        (glyph,), width = glyph_group(Token(char), size, font, fallbacks)
        prefix.append(replace(glyph, x=glyph.x + x))
        x += width + max(1, word_spacing)
    x += max(3, size * 0.11)
    return tuple(replace(g, x=g.x + x) for g in glyphs) + tuple(prefix), x + extent


def sentence_tail(tokens: list[Token], start: int, closing: frozenset[str]) -> int:
    """Find an ending with at most two printable bases, plus any attached punctuation."""
    index = start
    while index < min(start + 2, len(tokens)):
        char = tokens[index].char
        if char.isspace() or char in closing:
            break
        index += 1
    if index == start:
        return start
    punctuation = index
    while index < len(tokens) and tokens[index].char in closing:
        index += 1
    if index == len(tokens) or tokens[index].char == "\n":
        return index
    ending = {token.char for token in tokens[punctuation:index]} & SENTENCE_END
    if ending == {"."} and tokens[punctuation - 1].char.isdigit() and tokens[index].char.isdigit():
        return start
    return index if ending else start


def _take_line(tokens, start, left, right, gap, width, closing, squeeze):
    slots = []
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token.char == "\n":
            return tuple(slots), index + 1
        x = slots[-1].x + max(1, slots[-1].width + gap) if slots else left
        if squeeze:
            end = sentence_tail(tokens, index, closing)
            if end > index:
                tail = tokens[index:end]
                normal_end = x + sum(width(t, False) for t in tail) + gap * (len(tail) - 1)
                if normal_end > right:
                    compressed = []
                    short_gap = gap * 0.60
                    pos = slots[-1].x + max(1, slots[-1].width + short_gap) if slots else left
                    for current in tail:
                        shrink = current.char not in closing
                        step = width(current, shrink)
                        compressed.append(Slot(current, pos, step, shrink))
                        pos += max(1, step + short_gap)
                    if max(slot.x + slot.width for slot in compressed) <= right:
                        slots.extend(compressed)
                        index = end
                        continue
        step = width(token, False)
        if x + step > right and slots:
            if token.char in closing:
                # Move one preceding base with the punctuation whenever the next line can fit it.
                lead = len(slots) - 1
                while lead > 0 and (slots[lead].token.char in closing
                                    or slots[lead].token.char.isspace()):
                    lead -= 1
                if lead and sum(s.width + gap for s in slots[lead:]) + step <= right - left:
                    return tuple(slots[:lead]), index - (len(slots) - lead)
            break
        slots.append(Slot(token, x, step, False))
        index += 1
    return tuple(slots), index


def _fatigue(start, count, effects):
    return min(1.0, start + count * effects.fatigue_gain / 1000)


def _slot_width(token, size, font, fallbacks, spacing, pitch):
    if pitch and not (token.upper or token.lower or token.typo):
        return pitch
    _, advance = glyph_group(token, size, font, fallbacks, spacing)
    return math.ceil(advance / pitch) * pitch if pitch else advance


def plan_pages(tokens, papers, font, fallbacks, geometry, effects, seed):
    """Use one ordered fatigue accumulator, regardless of the image worker count."""
    seed_rng = random.Random(seed)
    closing = CLOSING | frozenset(geometry["end_chars"])
    index = page_number = 0
    fatigue = effects.fatigue_start
    grid = geometry["grid_layout"]
    if effects.scratch_rate:
        # On very narrow paper there may be room for the intended glyph but no room
        # for the complete correction. Keep the original rather than split the pair.
        limits = [(p["params"]["font_size"], p["params"]["word_spacing"],
                   p["size"][0] - p["params"]["left_margin"] - p["params"]["right_margin"])
                  for p in papers]
        tokens = [replace(token, typo="") if token.typo and any(
            _slot_width(token, size, font, fallbacks, spacing, max(1, size + spacing) if grid else 0) > width
            for size, spacing, width in limits) else token for token in tokens]
    while index < len(tokens):
        paper = papers[page_number % len(papers)]
        p = paper["params"]
        fs, ls = p["font_size"], p["line_spacing"]
        pitch = max(1, fs + p["word_spacing"]) if grid else 0
        meta = paper["meta"]
        first = p["top_margin"] + ls
        if (meta.get("style") == "lined" and meta.get("top_margin") == p["top_margin"]
                and meta.get("line_spacing") == ls):
            ruled = meta.get("first_line_y")
            if isinstance(ruled, int) and p["top_margin"] + fs <= ruled <= paper["size"][1] - p["bottom_margin"]:
                first = ruled
        lines = 1 + (paper["size"][1] - p["bottom_margin"] - first) // ls

        @lru_cache(maxsize=4096)
        def width(token, squeezed):
            size = max(1, round(fs * 0.85)) if squeezed else fs
            return _slot_width(token, size, font, fallbacks, p["word_spacing"], pitch)

        rows = []
        count = 0
        for _ in range(lines):
            if index >= len(tokens):
                break
            row, index = _take_line(
                tokens, index, p["left_margin"], paper["size"][0] - p["right_margin"],
                0 if grid else p["word_spacing"], width, closing, effects.line_end_squeeze and not grid)
            rows.append(row)
            count += sum(1 + len(slot.token.typo) for slot in row if not slot.token.char.isspace())
        page_seed = seed_rng.getrandbits(64)
        phase = random.Random(page_seed).uniform(0, math.tau)
        end = _fatigue(fatigue, count, effects)
        yield Page(paper["img"], paper["size"], p, tuple(rows), first, page_seed, phase, fatigue, end)
        fatigue = end * (1 - effects.fatigue_page_recovery)
        page_number += 1


ASPECT = 0.88   # 字宽比：按手写样本测量的 宽/高

import os as _os
# 字宽比：默认 1.0（字体原生宽度）；有 handstyle 风格档案时由 hw.py 通过环境变量注入
ASPECT = float(_os.environ.get("HW_ASPECT", "1.0"))

import os as _os
# 字宽比：默认 1.0（字体原生宽度）；有 handstyle 风格档案时由 hw.py 通过环境变量注入
ASPECT = float(_os.environ.get("HW_ASPECT", "1.0"))
HSHEAR = float(_os.environ.get("HW_HSHEAR", "0"))   # 横画上扬角（弧度），正值右上斜
DY     = float(_os.environ.get("HW_DY", "0"))       # 重心纵向偏移（占字高比例）
TONE_CV = float(_os.environ.get("HW_TONE_CV", "0.05"))  # 笔画粗细波动

def _stamp(glyph, x, y, angle, left, right):
    # SHAPE_JITTER_V1 + SUPERSAMPLE_V1：字形抖动在 2 倍超采样下完成，避免变糊
    SS = 2
    size2 = max(1, int(round(glyph.size * SS)))
    font = font_at(glyph.path, size2)
    _, (l, t, r, b) = metrics(glyph.path, size2, glyph.char)
    if l >= r or t >= b:
        return None
    side = max(math.ceil(glyph.size * 1.6), math.ceil(math.hypot(r - l, b - t)) + 4)
    side2 = side * SS
    tile = Image.new("L", (side2, side2))
    origin_x, origin_y = (side2 - r + l) // 2, (side2 - b + t) // 2
    ImageDraw.Draw(tile).text((origin_x - l, origin_y - t), glyph.char,
                              font=font, fill=255, anchor="ls")
    if angle:
        tile = tile.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)

    # 每个实例一组随机形变：仿射 + 逐行弯曲 + 笔画粗细微变
    import random as _random
    import numpy as _np
    _rnd = _random.Random(hash((glyph.char, int(glyph.x), int(glyph.y))) & 0xFFFFFFFF)
    _sx = ASPECT + _rnd.uniform(-0.075, 0.075)   # ASPECT 来自字迹分析（当前 0.88）
    _sy = 1.0 + _rnd.uniform(-0.055, 0.055)
    _sh = _rnd.uniform(-0.09, 0.09)
    _cx, _cy = side2 / 2, side2 / 2
    tile = tile.transform(tile.size, Image.AFFINE,
                          (_sx, _sh, _cx - _sx * _cx - _sh * _cy,
                           0.0, _sy, _cy - _sy * _cy),
                          resample=Image.Resampling.BICUBIC)
    if abs(HSHEAR) > 1e-4:
        # 竖直剪切：y' = y − tan(a)·(x−cx)，横画上扬而竖画保持竖直
        _k = math.tan(HSHEAR)
        tile = tile.transform(tile.size, Image.AFFINE,
                              (1, 0, 0, -_k, 1, _k * _cx),
                              resample=Image.Resampling.BICUBIC)
    _arr = _np.array(tile)
    _amp = _rnd.uniform(0.008, 0.020) * side2
    _ph = _rnd.uniform(0, 6.283)
    _fr = _rnd.uniform(0.8, 1.6)
    _rows = _np.arange(side2)
    _off = (_amp * _np.sin(2 * _np.pi * _fr * _rows / side2 + _ph)).astype(int)
    _w = _np.zeros_like(_arr)
    for _i in range(side2):
        _w[_i] = _np.roll(_arr[_i], int(_off[_i]))
    tile = Image.fromarray(_w)

    tile = tile.resize((side, side), Image.Resampling.LANCZOS)

    # 只做很轻的墨色差（0.95–1.0），不再用形态学加粗/变细——那会让笔画深浅差距过大
    _tone = _rnd.uniform(1.0 - TONE_CV, 1.0)
    tile = tile.point(lambda v: int(v * _tone))

    box = tile.getbbox()
    if not box:
        return None
    sprite = tile.crop(box)
    if sprite.width > right - left:
        sprite = sprite.resize((right - left, sprite.height), Image.Resampling.LANCZOS)
    px = min(right - sprite.width, max(left, round(x + glyph.x + l / SS - origin_x / SS + box[0])))
    py = round(y + glyph.y + t / SS - origin_y / SS + box[1] + DY * glyph.size)
    return sprite, (px, py, px + sprite.width, py + sprite.height)


def _max_paste(mask, sprite, rect):
    mask.paste(ImageChops.lighter(mask.crop(rect), sprite), rect)


def _contour(stamp, right):
    sprite, (x, y, _, _) = stamp
    start, end = ((0.48, 0.82) if right else (0.24, 0.57))
    candidates = []
    for row in range(int(sprite.height * start), max(1, math.ceil(sprite.height * end))):
        span = sprite.crop((0, row, sprite.width, row + 1)).getbbox()
        if span:
            candidates.append((x + (span[2] - 1 if right else span[0]), y + row))
    if candidates:
        return (max if right else min)(candidates, key=lambda point: point[0])
    return (x + (sprite.width - 1 if right else 0), y + sprite.height // 2)


def _arc(a, b, bend):
    return [((1 - t) * a[0] + t * b[0],
             (1 - t) * a[1] + t * b[1] + 4 * t * (1 - t) * bend)
            for t in (0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1)]


def _scratch(draw, rect, rng):
    l, t, r, b = rect
    if rng.random() < 0.5:
        mid = (t + b) / 2
        for dy in (-2, 2):
            a, z = (l - 4, mid + dy), (r + 4, mid + dy + rng.uniform(-2, 2))
            draw.line(_arc(a, z, rng.uniform(-3, 3)), fill=236, width=rng.randint(2, 3))
    else:
        folds = rng.randint(12, 18)
        height = max(1, b - t)
        points = [(l + (r - l) * i / folds,
                   t + height * (0.17 if i % 2 else 0.83) + rng.uniform(-1.5, 1.5))
                  for i in range(folds + 1)]
        draw.line(points, fill=238, width=max(2, round((r - l) / folds * 0.72)), joint="curve")


def _strike_typo(draw, boxes, separator, rng):
    left = min(box[0] for box in boxes)
    right = min(max(box[2] for box in boxes) - 1, separator - 2)
    top, bottom = min(box[1] for box in boxes), max(box[3] for box in boxes)
    if right <= left:
        return
    mid = (top + bottom) / 2
    if rng.random() < 0.75:
        for dy in (-2, 2):
            a = (left, mid + dy)
            b = (right, mid + dy + rng.uniform(-2, 2))
            draw.line(_arc(a, b, rng.uniform(-1.8, 1.8)), fill=246, width=2)
    else:
        rise = (bottom - top) * 0.24
        draw.line(_arc((left, mid + rise), (right, mid - rise), rng.uniform(-1.5, 1.5)),
                  fill=246, width=3)


def draw_ink(page, font, fallbacks, geometry, effects):
    """Rasterize transparent ink coverage and marks, leaving the paper untouched."""
    p = page.params
    fs, ls = p["font_size"], p["line_spacing"]
    left, right = p["left_margin"], page.size[0] - p["right_margin"]
    mask = Image.new("L", page.size)
    marks = Image.new("L", page.size)
    draw = ImageDraw.Draw(marks)
    rng = random.Random(page.seed ^ 0x3B04A9051A77C30D)
    mark_rng = random.Random(page.seed ^ 0xD0CE129AB47E1173)
    count = 0
    stats = {"squeezed": 0, "ligatures": 0, "scratches": 0, "marked_deletions": 0}
    if effects.scratch_rate:
        stats["inserted_typo_glyphs"] = 0
    for row_index, row in enumerate(page.rows):
        prior = None
        deletion_id = deletion_box = None
        row_baseline = page.first_baseline + row_index * ls - max(1, round(fs * 0.05))
        phase = page.phase + rng.uniform(-math.pi, math.pi)
        frequency = rng.uniform(1.1, 2.7) * math.tau / (right - left)
        for slot in row:
            token = slot.token
            if deletion_id is not None and token.deletion != deletion_id:
                if deletion_box:
                    _scratch(draw, deletion_box, mark_rng)
                    stats["marked_deletions"] += 1
                deletion_id = deletion_box = None
            if token.char.isspace():
                prior = None
                continue
            fatigue = _fatigue(page.fatigue_start, count, effects)
            count += 1 + len(token.typo)
            amplitude = (fs * 0.012 + 4 * fatigue) if fatigue else 0
            baseline = (row_baseline + amplitude * math.sin(frequency * (slot.x - left) + phase)
                        + rng.gauss(0, p["line_spacing_sigma"] * (0.35 + fatigue))
                        + rng.gauss(0, p["perturb_y_sigma"] * (0.55 + fatigue)))
            if slot.squeezed:
                size = max(1, round(fs * 0.85))
                angle = dx = 0
                stats["squeezed"] += 1
            else:
                size = max(1, min(ls, round(fs * (1 + fatigue * rng.uniform(-0.04, 0.12))
                                           + rng.gauss(0, p["font_size_sigma"]))))
                angle = rng.gauss(-5 * fatigue, math.degrees(p["perturb_theta_sigma"]) * (0.65 + fatigue))
                dx = rng.gauss(0, p["perturb_x_sigma"] + p["word_spacing_sigma"] * 0.55)
            if token.typo:
                size = min(size, fs)
                prior = None
            glyphs, advance = glyph_group(token, size, font, fallbacks, p["word_spacing"])
            x = slot.x + dx
            if geometry["grid_layout"]:
                x += max(0, slot.width - advance) / 2
            if token.typo:
                split = len(glyphs) - len(token.typo)
                base_glyph = glyphs[0]
                _, bounds = metrics(base_glyph.path, base_glyph.size, base_glyph.char)
                nominal_left = x + base_glyph.x + min(0, bounds[0])
                separator = min(right - 1, max(left + 1, round(nominal_left - max(2, fs * 0.045))))
                stamps = [_stamp(g, x, baseline, angle, separator, right) for g in glyphs[:split]]
                mistakes = [_stamp(g, x, baseline, angle * 0.8, left, separator)
                            for g in glyphs[split:]]
                boxes = [stamp[1] for stamp in mistakes if stamp]
                if boxes and stamps[0]:
                    _strike_typo(draw, boxes, separator, mark_rng)
                    stats["scratches"] += 1
                    stats["inserted_typo_glyphs"] += len(boxes)
                stamps += mistakes
            else:
                stamps = [_stamp(g, x, baseline, angle, left, right) for g in glyphs]
            for stamp in stamps:
                if stamp:
                    _max_paste(mask, *stamp)
            base = stamps[0] if stamps else None
            if base:
                _, box = base
                if token.deletion is not None:
                    deletion_id = token.deletion
                    for _, rect in filter(None, stamps):
                        if deletion_box:
                            l, t, r, b = deletion_box
                            deletion_box = (min(l, rect[0]), min(t, rect[1]),
                                            max(r, rect[2]), max(b, rect[3]))
                        else:
                            deletion_box = rect
                if effects.stroke_ligatures and prior and is_han(token.char) and fatigue >= 0.50:
                    gap = box[0] - prior[1][2]
                    if -fs * 0.08 <= gap <= fs * 0.23 and mark_rng.random() < 0.15:
                        draw.line(_arc(_contour(prior, True), _contour(base, False),
                                       mark_rng.uniform(0.7, 2.0)), fill=51, width=1)
                        stats["ligatures"] += 1
            prior = base if base and is_han(token.char) else None
        if deletion_box:
            _scratch(draw, deletion_box, mark_rng)
            stats["marked_deletions"] += 1
    return ImageChops.lighter(mask, marks), stats
