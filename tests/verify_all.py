#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tests/verify_all.py —— 端到端验收：把整个技能链真跑一遍，逐项判定 PASS/FAIL。

跑之前先激活本 skill 的 venv（或直接用 .venv 里的 python 调用本脚本）。
完整输出同时写进 tests/verify_log.txt。

    .venv\\Scripts\\python.exe tests\\verify_all.py

使用随包字体和现场生成的测试输入，可在解压后的发布目录直接运行。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

from PIL import Image

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(SKILL_DIR, "tests")
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
PAPERS = os.path.join(SKILL_DIR, "papers")
PY = sys.executable

FONT_MAIN = os.path.join(SKILL_DIR, "fonts", "JasonHandwriting9.ttf")
FONT_GRID = os.path.join(SKILL_DIR, "fonts", "Yozai-Regular.ttf")
FONT_BLANK = os.path.join(SKILL_DIR, "fonts", "JasonHandwriting8.ttf")
FONT_FALLBACK = os.path.join(SKILL_DIR, "fonts", "LXGWWenKai-Regular.ttf")

LOG = os.path.join(TESTS, "verify_log.txt")
lines: list[str] = []
results: list[tuple[str, bool, str]] = []


def say(msg: str = "") -> None:
    print(msg)
    lines.append(msg)


def clean(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path)


def run(label: str, argv: list[str], expect: int = 0, timeout: int = 900) -> tuple[bool, str]:
    say("")
    say("=" * 78)
    say("### {}".format(label))
    say("$ " + subprocess.list2cmdline(argv))
    t0 = time.perf_counter()
    proc = subprocess.run(argv, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
    dt = int((time.perf_counter() - t0) * 1000)
    out = (proc.stdout or "") + (proc.stderr or "")
    for ln in out.splitlines():
        say("  " + ln)
    say("  -> exit={} 期望={} 墙钟={} ms".format(proc.returncode, expect, dt))
    ok = proc.returncode == expect
    results.append((label, ok, "exit={} 期望={} {}ms".format(proc.returncode, expect, dt)))
    return ok, out


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(label: str, ok: bool, detail: str) -> None:
    say("" if not lines or lines[-1] else "")
    say("[{}] {} —— {}".format("PASS" if ok else "FAIL", label, detail))
    results.append((label, ok, detail))


def build_image_pdf() -> str:
    """把渲染出来的 PNG 存成图片型 PDF（里面没有文字层）。"""
    src = os.path.join(TESTS, "out_lined", "page_001.png")
    dst = os.path.join(TESTS, "image_only.pdf")
    with Image.open(src) as im:
        im.convert("RGB").save(dst, "PDF", resolution=300)
    say("[made] {} ({} bytes) 来自 {}".format(dst, os.path.getsize(src), src))
    return dst


def main() -> int:
    if not os.path.exists(os.path.join(SKILL_DIR, "presets", "default.json")):
        say("[error] 找不到 presets/default.json，请在 skill 目录里跑")
        return 3

    for sub in ("out_lined", "out_grid", "out_blank", "out_lined_rerun",
                "out_multipage", "out_paramjson_a4", "out_paramjson_ok"):
        clean(os.path.join(TESTS, sub))

    render = os.path.join(SCRIPTS, "render.py")
    extract = os.path.join(SCRIPTS, "extract.py")
    mkpaper = os.path.join(SCRIPTS, "make_papers.py")
    md = os.path.join(TESTS, "input_sample.md")

    # ① 纸张
    run("1. make_papers.py 生成 3 张 A4 纸 + json", [PY, "-X", "utf8", mkpaper])

    # ② 测试输入
    run("2. 现场造测试输入（docx / md / txt / 长文本）", [PY, "-X", "utf8",
        os.path.join(TESTS, "make_test_inputs.py")])

    # ③ 抽取：docx / docx 带图 / md / txt
    run("3a. extract docx（标题+两段中文+2×2 表格）",
        [PY, "-X", "utf8", extract, os.path.join(TESTS, "input_sample.docx")])
    run("3b. extract docx（带图片，应出现 [skip] image）",
        [PY, "-X", "utf8", extract, os.path.join(TESTS, "input_with_image.docx"),
         "--out", "json", "-o", os.path.join(TESTS, "docx_with_image.json")])
    run("3c. extract md", [PY, "-X", "utf8", extract, md])
    run("3d. extract txt -> json",
        [PY, "-X", "utf8", extract, os.path.join(TESTS, "input_sample.txt"),
         "--json", "-o", os.path.join(TESTS, "txt.json")])

    # ④ 三组渲染
    common = [PY, "-X", "utf8", render, "--input", md, "--seed", "42", "--strip-marks",
              "--fallback-font", FONT_FALLBACK]
    run("4a. render 横线纸 + 清松手写体 9", common + [
        "--paper", os.path.join(PAPERS, "a4_lined.json"), "--font", FONT_MAIN,
        "--out", os.path.join(TESTS, "out_lined"),
        "--pdf", os.path.join(TESTS, "out_lined", "handwriting.pdf")])
    run("4b. render 方格纸 + 悠哉", common + [
        "--paper", os.path.join(PAPERS, "a4_grid.json"), "--font", FONT_GRID,
        "--out", os.path.join(TESTS, "out_grid"),
        "--pdf", os.path.join(TESTS, "out_grid", "handwriting.pdf")])
    run("4c. render 空白纸 + 清松手写体 8", common + [
        "--paper", os.path.join(PAPERS, "a4_blank.json"), "--font", FONT_BLANK,
        "--out", os.path.join(TESTS, "out_blank"),
        "--pdf", os.path.join(TESTS, "out_blank", "handwriting.pdf")])

    # ⑤ seed 复现
    run("5. 同 seed 重跑横线纸（比对 sha256）", common + [
        "--paper", os.path.join(PAPERS, "a4_lined.json"), "--font", FONT_MAIN,
        "--out", os.path.join(TESTS, "out_lined_rerun")])
    a = sha256(os.path.join(TESTS, "out_lined", "page_001.png"))
    b = sha256(os.path.join(TESTS, "out_lined_rerun", "page_001.png"))
    check("5. seed 固定 -> 两次渲染 SHA256 相同", a == b, "{} / {}".format(a[:16] + "...", b[:16] + "..."))

    # ⑥ 多页 + 并行
    run("6. 长文本 3 页 + --jobs 2 + 多页 PDF", [PY, "-X", "utf8", render,
        "--input", os.path.join(TESTS, "input_long.md"), "--seed", "2024", "--strip-marks",
        "--paper", os.path.join(PAPERS, "a4_lined.json"), "--font", FONT_MAIN,
        "--fallback-font", FONT_FALLBACK,
        "--jobs", "2", "--out", os.path.join(TESTS, "out_multipage"),
        "--pdf", os.path.join(TESTS, "out_multipage", "handwriting_multipage.pdf")])
    multipage = os.path.join(TESTS, "out_multipage")
    pages = [p for p in os.listdir(multipage) if p.startswith("page_") and p.endswith(".png")] if os.path.isdir(multipage) else []
    check("6. 多页渲染出 3 页 PNG", len(pages) == 3, "{} 张".format(len(pages)))

    # ⑦ 13 键参数兼容
    fixture_path = os.path.join(TESTS, "out_paramjson_a4", "fixture.json")
    os.makedirs(os.path.dirname(fixture_path), exist_ok=True)
    with open(os.path.join(SKILL_DIR, "presets", "default.json"), encoding="utf-8") as source:
        fixture = json.load(source)
    fixture.update(size=[3024, 3342], font_size=100, line_spacing=143,
                   left_margin=180, top_margin=140, right_margin=100, bottom_margin=70)
    with open(fixture_path, "w", encoding="utf-8") as output:
        json.dump(fixture, output)
    run("7a. --param-json（3024×3342）+ A4 纸 -> 应报尺寸不匹配 exit 2",
        [PY, "-X", "utf8", render, "--input", md, "--font", FONT_MAIN,
         "--paper", os.path.join(PAPERS, "a4_lined.json"),
         "--param-json", fixture_path, "--seed", "7",
         "--out", os.path.join(TESTS, "out_paramjson_a4")], expect=2)
    run("7b. 生成与参数文件同尺寸的纸（3024×3342）", [PY, "-X", "utf8", mkpaper,
        "--out-dir", TESTS, "--basename", "paper_3024x3342", "--size", "3024x3342",
        "--line-spacing", "143", "--font-size", "100",
        "--margins", "180,140,100,70", "--style", "lined"])
    run("7c. 同一组 13 键参数 + 匹配纸张 -> 应渲染成功",
        [PY, "-X", "utf8", render, "--input", md, "--font", FONT_MAIN,
         "--paper", os.path.join(TESTS, "paper_3024x3342_lined.json"),
         "--param-json", fixture_path, "--seed", "7", "--strip-marks",
         "--out", os.path.join(TESTS, "out_paramjson_ok"),
         "--pdf", os.path.join(TESTS, "out_paramjson_ok", "handwriting_3024.pdf")])

    # ⑧ 图片型 PDF 的降级路径
    pdf = build_image_pdf()
    run("8a. extract 图片型 PDF（应 warn 并 exit 0）",
        [PY, "-X", "utf8", extract, pdf])
    run("8b. extract 图片型 PDF + --strict-empty（应 exit 4）",
        [PY, "-X", "utf8", extract, pdf, "--strict-empty"], expect=4)

    # ⑨ 视觉对齐验算
    run("9a. 对齐验算：横线纸", [PY, "-X", "utf8", os.path.join(TESTS, "check_alignment.py"),
        os.path.join(TESTS, "out_lined", "page_001.png"), os.path.join(PAPERS, "a4_lined.json")])
    run("9b. 对齐验算：方格纸", [PY, "-X", "utf8", os.path.join(TESTS, "check_alignment.py"),
        os.path.join(TESTS, "out_grid", "page_001.png"), os.path.join(PAPERS, "a4_grid.json")])

    # ⑩ 预览拼图
    run("10. 生成 tests/preview_contact_sheet.png", [PY, "-X", "utf8",
        os.path.join(TESTS, "make_contact_sheet.py")])

    # ---- 汇总 ----
    say("")
    say("=" * 78)
    say("## 验收汇总")
    failed = 0
    for label, ok, detail in results:
        if not ok:
            failed += 1
        say("  {:<6} {:<52} {}".format("PASS" if ok else "FAIL", label, detail))
    say("")
    say("总计 {} 项，失败 {} 项".format(len(results), failed))

    with open(LOG, "w", encoding="utf-8", newline="\n") as fp:
        fp.write("\n".join(lines) + "\n")
    print("\n[log] {}".format(LOG))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
