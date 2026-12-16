"""Named Agent presets and options for the opt-in rendering pipeline."""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass, fields


CAPTURE_STYLES = ("plain", "dorm_photo", "cam_scanner")
GUTTER_SIDES = ("none", "left", "right")
PHOTO_LIGHTING = ("lamp", "natural")


@dataclass(frozen=True)
class Effects:
    line_end_squeeze: bool = False
    stroke_ligatures: bool = False
    script_notation: bool = False
    scratch_markup: bool = False
    enable_bleed_through: bool = False
    gutter_side: str = "none"
    capture_style: str = "plain"
    photo_lighting: str = "lamp"
    fatigue_start: float = 0.0
    fatigue_gain: float = 0.0  # increase per 1,000 non-space written glyphs
    fatigue_page_recovery: float = 0.0  # fraction recovered before the next page
    scratch_rate: float = 0.0

    @property
    def needs_opencv(self) -> bool:
        return self.enable_bleed_through or self.gutter_side != "none" or self.capture_style != "plain"

    @property
    def enabled(self) -> bool:
        return (self.needs_opencv or self.line_end_squeeze or self.stroke_ligatures
                or self.script_notation or self.scratch_markup or self.fatigue_start > 0 or self.fatigue_gain > 0
                or self.scratch_rate > 0)


PROFILE_NAMES = ("careful_student", "rush_ddl", "normal_homework")
BOOL_OPTIONS = ("line_end_squeeze", "stroke_ligatures", "script_notation", "scratch_markup",
                "enable_bleed_through")
FRACTION_OPTIONS = ("fatigue_start", "fatigue_gain", "fatigue_page_recovery", "scratch_rate")
EFFECT_KEYS = tuple(field.name for field in fields(Effects))


def add_effect_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("增量手写与拍摄效果（可覆盖命名预设）")
    group.add_argument("--line-end-squeeze", action=argparse.BooleanOptionalAction, default=None,
                       help="流式排版时挤压行尾 1–2 字")
    group.add_argument("--stroke-ligatures", action=argparse.BooleanOptionalAction, default=None,
                       help="中高疲劳时在相邻汉字之间随机加游丝")
    group.add_argument("--script-notation", action=argparse.BooleanOptionalAction, default=None,
                       help="将 ^x / _x（或 ^{...} / _{...}）排成上下标")
    group.add_argument("--scratch-markup", action=argparse.BooleanOptionalAction, default=None,
                       help="渲染 [del:错字] 中的文字及手写划改")
    group.add_argument("--bleed-through", "--enable-bleed-through", dest="enable_bleed_through",
                       action=argparse.BooleanOptionalAction, default=None, help="背面透字")
    group.add_argument("--gutter-side", choices=GUTTER_SIDES, help="装订侧暗影及形变")
    group.add_argument("--capture-style", choices=CAPTURE_STYLES, help="纸面拍摄或扫描预设")
    group.add_argument("--photo-lighting", choices=PHOTO_LIGHTING, help="实拍的台灯或自然光")
    group.add_argument("--fatigue-start", type=float, help="首页起始疲劳，0–1")
    group.add_argument("--fatigue-gain", type=float, help="每书写 1000 个非空白字符增加的疲劳，0–1")
    group.add_argument("--fatigue-page-recovery", type=float, help="翻页时恢复的比例，0–1")
    group.add_argument("--scratch-rate", type=float, help="在正字前模拟错写并划除的概率，0–1")


def resolve_effects(args, preset: dict, param_json: dict | None) -> Effects:
    # Keep the same explicit-CLI-wins rule as the original 13 geometry keys.
    values = {key: source[key] for source in (preset, param_json or {}, vars(args))
              for key in EFFECT_KEYS if source.get(key) is not None}
    if values.get("stroke_ligatures"):
        values.setdefault("fatigue_start", 0.55)

    for key in BOOL_OPTIONS:
        if key in values and not isinstance(values[key], bool):
            raise ValueError(f"{key} 必须是布尔值")
    for key in FRACTION_OPTIONS:
        if key in values:
            value = values[key]
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise ValueError(f"{key} 必须是 0 到 1 之间的数值")
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"{key} 必须是 0 到 1 之间的数值")
    for key, choices in (("capture_style", CAPTURE_STYLES), ("gutter_side", GUTTER_SIDES),
                         ("photo_lighting", PHOTO_LIGHTING)):
        if key in values and values[key] not in choices:
            raise ValueError(f"{key} 可选值：{', '.join(choices)}")
    return Effects(**values)
