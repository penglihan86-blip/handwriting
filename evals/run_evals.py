#!/usr/bin/env python3
"""run_evals.py —— 效果评测：把「像不像 / 准不准」变成可比的数字。

与 tests/verify_all.py 的分工：
  tests/  → 功能可用性（exit code、文件生成、参数校验）—— 21 项断言
  evals/  → 效果质量（落线精度、缺字率、复现性、页数估算）—— 可量化、可回归

用法：
    python evals/run_evals.py                  # 全跑
    python evals/run_evals.py --only math      # 只跑 id 含 math 的任务
    python evals/run_evals.py --json           # 机器可读
    python evals/run_evals.py --keep           # 保留产物（默认跑完删）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))

# 判据（超过即 FAIL）
THRESHOLDS = {
    "line_deviation_mean_px": 15,
    "line_deviation_max_px": 40,
    "missing_rate": 0.0,          # 有回退就应当 0
    "page_estimate_error": 1,     # 页
}


# ---------------------------------------------------------------- 度量

def _is_ink(r: int, g: int, b: int) -> bool:
    """中性深色 = 字。排除红色横线（R 高）与浅色背景。"""
    return max(r, g, b) < 135 and abs(r - g) < 45 and abs(r - b) < 45


def measure_line_deviation(png: Path, paper: dict) -> dict:
    """每行字的底边 vs 纸张红线位置，返回平均/最大偏差（px）。"""
    from PIL import Image

    im = Image.open(png).convert("RGB")
    W, H = im.size
    px = im.load()
    dark = [sum(1 for x in range(0, W, 3) if _is_ink(*px[x, y])) for y in range(H)]

    fs = paper.get("font_size", 56)
    ls = paper.get("line_spacing", 84)
    base = paper.get("top_margin", 0) + ls
    bottom = H - paper.get("bottom_margin", 0) - fs

    devs = []
    k = 0
    # 窗口只覆盖本行：字坐在这条线上，占 y0-fs .. y0；下一行的字从 y0+(ls-fs) 起
    lo_off = -fs - 10
    hi_off = max(3, (ls - fs) // 2)
    while True:
        y0 = base + k * ls
        if y0 > bottom:
            break
        lo, hi = int(y0 + lo_off), int(y0 + hi_off)
        seg = [y for y in range(max(0, lo), min(H, hi)) if dark[y] > 2]
        if seg:
            devs.append(abs(seg[-1] - y0))
        k += 1
    if not devs:
        return {"lines": 0, "mean": None, "max": None}
    return {"lines": len(devs), "mean": round(sum(devs) / len(devs), 2), "max": max(devs)}


def measure_missing_rate(text: str, font_path: Path, fallbacks: list[Path]) -> dict:
    """主字体 + 回退都画不出来的字符占比。判据与 render.py / doctor.py 同源。"""
    from PIL import ImageFont
    import render as R

    box = 96
    main = ImageFont.truetype(str(font_path), size=48)
    nd_main = R._glyph_bitmap(main, "\ue000", box)
    fbs = []
    for p in fallbacks:
        if not Path(p).exists():
            continue
        f = ImageFont.truetype(str(p), size=48)
        fbs.append((f, R._glyph_bitmap(f, "\ue000", box)))

    chars = sorted({c for c in text if c not in "\n\r \u3000"})
    miss = []
    for c in chars:
        if R._glyph_usable(main, c, box, nd_main):
            continue
        if any(R._glyph_usable(f, c, box, nd) for f, nd in fbs):
            continue
        miss.append(c)
    rate = len(miss) / max(1, len(chars))
    return {"distinct_chars": len(chars), "missing_chars": "".join(miss), "rate": round(rate, 4)}


def estimate_pages(text: str, paper: dict) -> int:
    """按纸张几何与段落结构估算页数。"""
    fs = paper.get("font_size", 56)
    ls = paper.get("line_spacing", 84)
    w, h = paper.get("size", [2480, 3508])[:2]
    cpl = max(1, (w - paper.get("left_margin", 0) - paper.get("right_margin", 0)) // fs)
    lpp = max(1, (h - paper.get("top_margin", 0) - paper.get("bottom_margin", 0) - fs) // ls + 1)
    lines = 0
    for para in text.split("\n"):
        if not para.strip():
            lines += 1
        else:
            lines += max(1, math.ceil(len(para) / cpl))
    return max(1, math.ceil(lines / lpp))


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- 执行

def _deps_ok(reqs: list[str]) -> tuple[bool, str]:
    for m in reqs:
        try:
            __import__(m)
        except Exception:
            return False, "缺依赖：{m}".format(m=m)
    return True, ""


def run_task(task: dict, keep: bool) -> dict:
    tid = task["id"]
    res = {"id": tid, "title": task.get("title", ""), "status": "FAIL", "metrics": {}, "notes": [], "elapsed_ms": 0}

    reqs = task.get("requires") or []
    if reqs:
        ok, why = _deps_ok(reqs)
        if not ok:
            res["status"] = "SKIP"
            res["notes"].append(why)
            return res

    if keep:
        folder = EVALS / "out"
        folder.mkdir(exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=f"{tid}-", dir=folder))
        res["notes"].append(f"产物：{work}")
        return _evaluate(task, work, res)
    with tempfile.TemporaryDirectory(prefix=f".{tid}-", dir=EVALS) as work:
        return _evaluate(task, Path(work), res)


def _evaluate(task: dict, work: Path, res: dict) -> dict:
    paper_p = ROOT / task["paper"]
    paper = json.loads(paper_p.read_text(encoding="utf-8"))
    text = "\n\n".join([task["text"]] * task.get("text_repetitions", 1))
    font = ROOT / task["font"] if task.get("font") else None
    fallbacks = [ROOT / f for f in ([task["fallback"]] if task.get("fallback") else [])]

    input_path = work / "input.txt"
    input_path.write_text(text, encoding="utf-8")
    cmd = [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts" / "render.py"), "--input", str(input_path),
           "--paper", str(paper_p), "--out", str(work)]
    if task.get("preset"):
        cmd += ["--preset", task["preset"]]
    else:
        cmd += ["--font", str(font)]
        for fb in fallbacks:
            cmd += ["--fallback-font", str(fb)]
    if task.get("layout"):
        cmd += ["--layout", task["layout"]]
    if task.get("font_size"):
        cmd += ["--font-size", str(task["font_size"])]
    if task.get("word_spacing") is not None:
        cmd += ["--word-spacing", str(task["word_spacing"])]
    if task.get("seed") is not None:
        cmd += ["--seed", str(task["seed"])]

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        res["notes"].append(f"渲染未完成：{exc}")
        return res
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    err = proc.stderr.decode("utf-8", "replace")

    renders = sorted(work.glob("page_*.png"))
    res["metrics"]["render_ok"] = proc.returncode == 0 and bool(renders)
    if not res["metrics"]["render_ok"]:
        res["notes"].append("render exit={c}".format(c=proc.returncode))
        tail = [l for l in err.splitlines() if l.strip()][-2:]
        res["notes"] += tail
        return res

    res["metrics"]["pages"] = len(renders)
    res["metrics"]["png_bytes"] = renders[0].stat().st_size

    want = task.get("metrics") or []

    if "line_deviation" in want:
        d = measure_line_deviation(renders[0], paper)
        res["metrics"]["line_deviation"] = d
        if d["mean"] is None:
            res["notes"].append("未检测到可度量的字迹行")
            res["_fail"] = True
        else:
            if d["mean"] > THRESHOLDS["line_deviation_mean_px"] or d["max"] > THRESHOLDS["line_deviation_max_px"]:
                res["notes"].append("落线偏差超阈：mean={m} max={x}".format(m=d["mean"], x=d["max"]))
                res["_fail"] = True

    if "missing_rate" in want and font:
        m = measure_missing_rate(text, font, fallbacks)
        res["metrics"]["missing_rate"] = m
        if m["rate"] > THRESHOLDS["missing_rate"]:
            res["notes"].append("缺字率 {r:.1%}：{c}".format(r=m["rate"], c=m["missing_chars"]))
            res["_fail"] = True

    if "fallback_fired" in want:
        fired = [l.strip() for l in err.splitlines() if "缺字回退" in l]
        res["metrics"]["fallback_fired"] = fired
        if not any("走回退字体" in f for f in fired):
            res["notes"].append("测试字符未触发缺字回退")
            res["_fail"] = True

    if "pages" in want and task.get("expect_pages") is not None:
        if len(renders) != task["expect_pages"]:
            res["notes"].append("页数不符：期望 {e} 实际 {a}".format(e=task["expect_pages"], a=len(renders)))
            res["_fail"] = True

    if "pages" in want and len(renders) < task.get("min_pages", 1):
        res["notes"].append(f"分页不足：至少 {task['min_pages']} 页，实际 {len(renders)} 页")
        res["_fail"] = True

    if "capture_style" in want:
        summary = json.loads((work / "render_summary.json").read_text(encoding="utf-8"))
        actual = summary.get("effects", {}).get("capture_style")
        res["metrics"]["capture_style"] = actual
        if actual != task["expect_capture_style"]:
            res["notes"].append(f"拍摄预设不符：期望 {task['expect_capture_style']}，实际 {actual}")
            res["_fail"] = True

    if "page_estimate_error" in want:
        est = estimate_pages(text, paper)
        err_pages = abs(est - len(renders))
        res["metrics"]["page_estimate"] = {"estimated": est, "actual": len(renders), "error": err_pages}
        if err_pages > THRESHOLDS["page_estimate_error"]:
            res["notes"].append("页数估算误差 {e}（估 {a} / 实 {b}）".format(e=err_pages, a=est, b=len(renders)))
            res["_fail"] = True

    if "determinism" in want:
        with tempfile.TemporaryDirectory(prefix="repeat-", dir=work) as temp:
            cmd2 = cmd.copy()
            cmd2[cmd2.index("--out") + 1] = temp
            try:
                repeat = subprocess.run(cmd2, capture_output=True, timeout=600)
                rerenders = sorted(Path(temp).glob("page_*.png"))
                same = repeat.returncode == 0 and [_sha(p) for p in renders] == [_sha(p) for p in rerenders]
            except (OSError, subprocess.SubprocessError) as exc:
                same = False
                res["notes"].append(f"复现渲染未完成：{exc}")
        res["metrics"]["determinism"] = {"identical": same,
                                         "sha256": _sha(renders[0])[:16] if renders else None}
        if not same:
            res["notes"].append("同 seed 两次输出不一致")
            res["_fail"] = True

    if not res.pop("_fail", False):
        res["status"] = "PASS"
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="handwriting skill 效果评测")
    ap.add_argument("--only", default=None, help="只跑 id 含该子串的任务")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--keep", action="store_true", help="保留渲染产物")
    args = ap.parse_args()

    spec = json.loads((EVALS / "tasks.json").read_text(encoding="utf-8"))
    tasks = spec["tasks"]
    if args.only:
        tasks = [t for t in tasks if args.only in t["id"]]
    if not tasks:
        print("没有匹配的任务")
        return 1

    results = [run_task(t, args.keep) for t in tasks]
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    skipped = sum(1 for r in results if r["status"] == "SKIP")

    report = {"ok": failed == 0, "passed": passed, "failed": failed, "skipped": skipped,
              "thresholds": THRESHOLDS, "results": results}

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print("== evals ==")
    for r in results:
        m = r["metrics"]
        bits = []
        if "pages" in m:
            bits.append("{p} 页".format(p=m["pages"]))
        if "line_deviation" in m and m["line_deviation"]["mean"] is not None:
            bits.append("落线 μ{d} / max{x} px".format(d=m["line_deviation"]["mean"], x=m["line_deviation"]["max"]))
        if "missing_rate" in m:
            bits.append("缺字 {r:.0%}".format(r=m["missing_rate"]["rate"]))
        if "page_estimate" in m:
            bits.append("页估 {e}±{err}".format(e=m["page_estimate"]["estimated"], err=m["page_estimate"]["error"]))
        if "determinism" in m:
            bits.append("复现 " + ("一致" if m["determinism"]["identical"] else "不一致"))
        if "capture_style" in m:
            bits.append(f"拍摄 {m['capture_style']}")
        bits.append("{ms} ms".format(ms=r["elapsed_ms"]))
        print("  {s:<4} {id:<26} {b}".format(s=r["status"], id=r["id"], b=" · ".join(bits)))
        for n in r["notes"]:
            print("         · " + n)
    print("== 汇总 ==")
    print("  PASS {p} / FAIL {f} / SKIP {s}".format(p=passed, f=failed, s=skipped))
    if failed:
        print("  阈值：落线 μ≤{a} max≤{b} px · 缺字率={c} · 页估误差≤{d}".format(
            a=THRESHOLDS["line_deviation_mean_px"], b=THRESHOLDS["line_deviation_max_px"],
            c=THRESHOLDS["missing_rate"], d=THRESHOLDS["page_estimate_error"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
