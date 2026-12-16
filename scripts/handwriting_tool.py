"""Register HANDWRITING_TOOL with an Agent and bind it to generate_handwriting_homework."""
from __future__ import annotations

import json
from pathlib import Path

if __package__:
    from .render import main
    from .render_profiles import CAPTURE_STYLES, PROFILE_NAMES
else:
    from render import main
    from render_profiles import CAPTURE_STYLES, PROFILE_NAMES


HANDWRITING_TOOL = {
    "name": "generate_handwriting_homework",
    "description": "将提供的文字排版为手写风格 PNG 序列，可同时交付 PDF。",
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "description": "正文，可含 ^x / _x 上下标"},
            "out": {"type": "string", "minLength": 1, "description": "本次渲染使用的可写输出目录"},
            "preset": {"type": "string", "enum": list(PROFILE_NAMES), "default": "normal_homework"},
            "paper": {"type": "string", "description": "可选纸张 JSON 或图片路径，默认 A4 横线纸"},
            "font": {"type": "string", "description": "可选主字体文件路径，默认使用预设随包字体"},
            "fallback_fonts": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                               "description": "可选缺字回退字体，按给定顺序尝试"},
            "seed": {"type": "integer", "description": "复用种子可复现同环境的分页 PNG"},
            "pdf": {"type": "string", "description": "可选 PDF 输出路径"},
            "capture_style": {"type": "string", "enum": list(CAPTURE_STYLES)},
            "param_json": {"type": "string", "description": "可选参数 JSON 路径，用于细粒度覆盖"},
        },
        "required": ["text", "out"],
        "additionalProperties": False,
    },
}


def generate_handwriting_homework(
    text: str,
    out: str,
    *,
    preset: str = "normal_homework",
    paper: str | None = None,
    font: str | None = None,
    fallback_fonts: list[str] | None = None,
    seed: int | None = None,
    pdf: str | None = None,
    capture_style: str | None = None,
    param_json: str | None = None,
) -> dict:
    if preset not in PROFILE_NAMES:
        raise ValueError(f"未知命名预设：{preset}")
    if capture_style is not None and capture_style not in CAPTURE_STYLES:
        raise ValueError(f"未知拍摄模式：{capture_style}")
    if not text.strip() or not out.strip():
        raise ValueError("正文和输出目录不能为空")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
        raise ValueError("seed 必须是整数")
    target = Path(out).resolve()
    argv = [f"--text={text}", f"--out={target}"]
    if fallback_fonts:
        argv.extend(f"--fallback-font={path}" for path in fallback_fonts)
    for flag, value in (
        ("paper", paper), ("font", font), ("seed", seed), ("pdf", pdf),
        ("capture-style", capture_style), ("param-json", param_json),
    ):
        if value is not None:
            argv.append(f"--{flag}={value}")
    status = main(argv, preset=preset)
    if status:
        raise RuntimeError(f"手写渲染失败（退出码 {status}），详情见渲染日志")
    manifest = target / "render_summary.json"
    summary = json.loads(manifest.read_text(encoding="utf-8"))
    return {
        "seed": summary["seed"],
        "pages": [str(target / item["name"]) for item in summary["pages"]],
        "pdf": summary["pdf"]["path"] if summary["pdf"] else None,
        "summary": str(manifest),
    }
