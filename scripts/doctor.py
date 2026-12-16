#!/usr/bin/env python3
"""doctor.py —— 一条命令查清"这个环境到底能不能出稿"。

检查：Python / Pillow / handright 版本 → 字体是否存在且能画（含缺字统计）
     → 纸张几何是否满足四条硬约束 → 最小渲染跑一次并计时。

用法：
    python scripts/doctor.py                 # 人话报告
    python scripts/doctor.py --json          # 机器可读
    python scripts/doctor.py --font PATH     # 只体检指定字体
    python scripts/doctor.py --no-render     # 不跑渲染，只做静态检查
"""
from __future__ import annotations

import argparse
import importlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

# 缺字探针：这几款手写体普遍画不出来的字符
PROBE = "∂ ² ³ ⁰ · ≈ ≤ ≥ ∑ ∏ √ ∫ α β γ π θ Δ ω Ω Σ φ ° ∞ × ÷"
CN_PROBE = "热力学作业答案分子间无相互作用力量子化学熵焓"


def _env() -> tuple[dict, dict]:
    out = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "venv": sys.prefix != sys.base_prefix,
    }
    missing = {}
    for key, mod in (("pillow", "PIL.Image"), ("handright", "handright"),
                     ("pypdf", "pypdf"), ("docx", "docx"), ("lxml", "lxml.etree"),
                     ("numpy", "numpy"), ("cv2", "cv2")):
        try:
            module = importlib.import_module(mod)
            out[key] = getattr(module, "__version__", "ok")
            if key == "pillow":
                font_module = importlib.import_module("PIL.ImageFont")
                out["native_getsize"] = hasattr(font_module.FreeTypeFont, "getsize")
        except Exception as exc:
            out[key] = "MISSING"
            missing[key] = str(exc)
    return out, missing


def _font_report(font_path: Path) -> dict:
    """字体能否打开、覆盖多少探针字符、缺哪些。"""
    from PIL import ImageFont
    import render as R

    fp = Path(font_path)
    if not fp.exists():
        return {"file": str(fp), "status": "MISSING"}
    try:
        font = ImageFont.truetype(str(fp), size=48)
    except OSError as exc:
        return {"file": str(fp), "status": "UNREADABLE", "error": str(exc)}
    box = 96
    nd = R._glyph_bitmap(font, "\ue000", box)
    miss, ok = [], []
    for ch in PROBE.split() + list(CN_PROBE):
        (ok if R._glyph_usable(font, ch, box, nd) else miss).append(ch)
    return {
        "file": str(fp),
        "status": "OK",
        "family": font.getname()[0],
        "size_bytes": fp.stat().st_size,
        "usable": "".join(ok),
        "missing": "".join(miss),
        "missing_count": len(miss),
    }


def _paper_report(paper_dir: Path) -> list:
    from PIL import Image
    import render as R

    out = []
    for pj in sorted(paper_dir.glob("*.json")):
        try:
            d = json.loads(pj.read_text(encoding="utf-8"))
            declared = tuple(d["size"])
            if len(declared) != 2 or any(type(value) is not int or value <= 0 for value in declared):
                raise ValueError("size 应包含两个正整数")
            image_path, _ = R.resolve_paper_paths(str(pj))
            with Image.open(image_path) as image:
                w, h = image.size
                image.verify()
            fs, ls = d["font_size"], d["line_spacing"]
            tm, bm = d["top_margin"], d["bottom_margin"]
            lm, rm_ = d["left_margin"], d["right_margin"]
            errors, _ = R.precheck(w, h, d, d, pj.name, (declared, pj.name), False)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            out.append({"file": pj.name, "status": "UNREADABLE", "error": str(exc)})
            continue
        out.append({
            "file": pj.name, "status": "VIOLATES" if errors else "OK",
            "size": [w, h], "font_size": fs, "line_spacing": ls,
            "lines_per_page": max(0, (h - tm - bm - fs) // ls + 1) if ls else 0,
            "chars_per_line": max(0, (w - lm - rm_) // fs) if fs else 0,
            "violated": errors,
        })
    return out


def _render_report(font_path: Path, mode: str) -> dict:
    paper = ROOT / "papers" / "a4_lined.json"
    fallback = ROOT / "fonts" / "LXGWWenKai-Regular.ttf"
    cmd = [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts" / "render.py"), "--text",
           "自检：热力学作业 x²+∂p 的答案 f=5.63 MPa。",
           "--paper", str(paper), "--font", str(font_path),
           "--fallback-font", str(fallback), "--seed", "1"]
    if mode == "photo":
        cmd += ["--preset", "normal_homework"]
    t0 = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix=".doctor-", dir=ROOT) as temp:
            p = subprocess.run(cmd + ["--out", temp], capture_output=True, timeout=120)
            png = sorted(Path(temp).glob("page_*.png"))
            pages = len(png)
            first_page_bytes = png[0].stat().st_size if png else 0
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ran": False, "reason": str(exc)}
    ms = round((time.perf_counter() - t0) * 1000)
    err = p.stderr.decode("utf-8", "replace")
    verified = p.returncode == 0 and pages > 0 and (mode != "photo" or "capture=dorm_photo" in err)
    return {
        "ran": True, "exit": p.returncode, "elapsed_ms": ms,
        "pages": pages, "first_page_bytes": first_page_bytes, "ok": verified,
        "fallback_fired": [l for l in err.splitlines() if "缺字回退" in l],
        "reason": "" if verified else "\n".join(err.splitlines()[-3:]),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="handwriting skill 环境自检")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--font", default=None, help="只体检这一款字体（默认体检 fonts/ 下全部）")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--mode", choices=("plain", "photo", "all"), default="plain",
                    help="选择必需的渲染模式（默认普通手写）")
    args = ap.parse_args()

    env, missing = _env()
    fonts = []
    targets = [Path(args.font)] if args.font else sorted((ROOT / "fonts").glob("*.ttf"))
    has_pillow = "pillow" not in missing
    if has_pillow:
        fonts = [_font_report(f) for f in targets]
    papers = _paper_report(ROOT / "papers") if has_pillow else []

    problems = []
    notes = []
    if has_pillow and not env.get("native_getsize"):
        notes.append("Pillow ≥10 没有 FreeTypeFont.getsize —— render.py 启动时已自动注入等价 shim，用入口脚本即可")
    if has_pillow and (not fonts or not papers):
        problems.append("找不到字体或纸张模板")

    # 回退字体能补哪些字：缺字只有"回退也补不上"才算问题
    fb_chars = set()
    fb_path = ROOT / "fonts" / "LXGWWenKai-Regular.ttf"
    if has_pillow:
        fb_rep = next((f for f in fonts if Path(f["file"]).resolve() == fb_path), None)
        if fb_rep is None:
            fb_rep = _font_report(fb_path)
        if fb_rep.get("status") == "OK":
            fb_chars = set(fb_rep["usable"])
        else:
            problems.append(f"回退字体 {fb_path.name} 打不开：{fb_rep['status']}")

    for f in fonts:
        name = Path(f["file"]).name
        if f["status"] != "OK":
            problems.append("{n} 打不开：{s}".format(n=name, s=f["status"]))
            continue
        miss = f.get("missing", "")
        if not miss:
            continue
        if f["file"] == str(fb_path):
            problems.append("{n}（回退字体）缺 {c} 字：{m}".format(n=name, c=len(miss), m=miss))
            continue
        unfixable = [ch for ch in miss if ch not in fb_chars]
        if unfixable:
            problems.append("{n} 缺 {c} 字且回退字体也补不上：{m}".format(
                n=name, c=len(unfixable), m="".join(unfixable)))
        else:
            notes.append("{n} 缺 {c} 字（{m}），已由 fallback 霞鹜文楷补上".format(
                n=name, c=len(miss), m=miss))

    for paper in papers:
        if paper["status"] != "OK":
            problems.append(f"纸张 {paper['file']} 检查失败：{paper.get('error') or paper.get('violated')}")

    requirements = {
        "plain": ("pillow", "handright", "pypdf", "docx", "lxml"),
        "photo": ("pillow", "numpy", "cv2", "pypdf", "docx", "lxml"),
    }
    render_results = {}
    modes = {}
    font_path = Path(args.font) if args.font else ROOT / "fonts" / "JasonHandwriting8.ttf"
    assets_ok = has_pillow and not problems
    for mode, dependencies in requirements.items():
        required = args.mode in (mode, "all")
        absent = [name for name in dependencies if name in missing]
        result = {}
        if required and assets_ok and not absent and not args.no_render:
            result = _render_report(font_path, mode)
            render_results[mode] = result
        ready = assets_ok and not absent
        modes[mode] = {"dependencies_ok": not absent, "missing": absent,
                       "ready": result.get("ok", False) if result else (None if ready else False)}
        if required and absent:
            recipe = "pip install --no-deps -r requirements.lock.txt"
            if mode == "photo" and set(absent) & {"numpy", "cv2"}:
                recipe += "；pip install -r requirements-effects.txt"
            problems.append(f"{mode} 缺依赖 {', '.join(absent)}。在当前 Python 环境运行 {recipe}")
        if result and not result.get("ok"):
            problems.append(f"{mode} 最小渲染失败：{result.get('reason', '')}")

    report = {
        "ok": not problems,
        "env": env,
        "dependency_errors": missing,
        "fonts": fonts,
        "papers": papers,
        "render": render_results.get("plain", {}),
        "render_checks": render_results,
        "modes": modes,
        "problems": problems,
        "notes": notes,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print("== 环境 ==")
    for k, v in env.items():
        print("  {k:<14} {v}".format(k=k, v=v))
    print("== 字体 ==")
    for f in fonts:
        if f["status"] != "OK":
            print("  {n}: {s}".format(n=Path(f['file']).name, s=f['status']))
            continue
        print("  {n:<26} {fam:<22} 可用 {ok:>2} 缺 {miss:>2}  {bad}".format(
            n=Path(f["file"]).name, fam=f["family"][:22],
            ok=len(f["usable"]), miss=f["missing_count"], bad=f["missing"]))
    print("== 纸张 ==")
    for p in papers:
        if p["status"] == "OK":
            print("  {n:<18} {w}×{h}  行距{ls} 字号{fs}  每页~{l}行×{c}字".format(
                n=p["file"], w=p["size"][0], h=p["size"][1],
                ls=p["line_spacing"], fs=p["font_size"],
                l=p["lines_per_page"], c=p["chars_per_line"]))
        else:
            print("  {n:<18} {s} {v}".format(n=p["file"], s=p["status"], v=p.get("violated", "")))
    for mode, status in modes.items():
        ready = status["ready"]
        label = "已验证" if ready else "不可用" if ready is False else "未试渲"
        print(f"  {mode}: {label}" + (f" · 缺 {', '.join(status['missing'])}" if status["missing"] else ""))
    for mode, render_res in render_results.items():
        print(f"== 最小渲染 {mode} ==")
        print("  " + ("没跑起来：" + render_res["reason"] if not render_res.get("ran")
                      else "exit={e}  {p} 页  {b} B  用时 {ms} ms".format(
                          e=render_res["exit"], p=render_res["pages"],
                          b=render_res["first_page_bytes"], ms=render_res["elapsed_ms"])))
        for line in render_res.get("fallback_fired", []):
            print("  " + line.strip())
    print("== 结论 ==")
    if report["ok"]:
        print(f"  {args.mode} 检查通过" + ("（静态检查）" if args.no_render else ""))
    for n in notes:
        print("  · " + n)
    for p in problems:
        print("  ✗ " + p)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
