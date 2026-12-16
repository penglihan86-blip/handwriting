#!/usr/bin/env python3
"""font_matrix.py —— 把「哪款字体好看」变成一张可比的表。

对每款字体跑同一份基准稿，测四件事：
  1. 符号可用率（探针 48 字符里有多少能画出来，配/不配回退各算一次）
  2. 落线偏差（μ / max px）
  3. 缺字率（主+回退都画不出的占比）
  4. 渲染耗时 / 输出体积

用法：
    python evals/font_matrix.py                       # 跑全部发现的字体
    python evals/font_matrix.py --include-local       # 连本机自备字体一起跑
    python evals/font_matrix.py --json > matrix.json
    python evals/font_matrix.py --save                # 把样张与表格存到 evals/out/
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "evals"))

import run_evals as E  # noqa: E402  复用落线/缺字度量

PROBE = "∂ ² ³ ⁰ · ≈ ≤ ≥ ∑ ∏ √ ∫ α β γ π θ Δ ω Ω Σ φ ° ∞ × ÷"
CN = "热力学作业答案分子间无相互作用力量子化学熵焓"

BASELINE = (
    "热力学作业答案\n一、单选题\n1.A 2.A 3.C 4.C 5.C 6.C 7.C\n"
    "二、填空题\n1、分子间无相互作用力；分子本身不占体积\n"
    "三、计算题\nTr=T/Tc=593/647.13=0.9164\n"
    "v=ZRT/(pM)=0.01940 m³/kg，ω=0.345\n"
    "结论：维里方程误差 15.0%，优于理想气体定律。"
)

FALLBACK = ROOT / "fonts" / "LXGWWenKai-Regular.ttf"


def probe_coverage(font_path: Path, fallback: Path | None) -> dict:
    """字体单独 / 配回退 两种情况的符号覆盖。"""
    from PIL import ImageFont
    import render as R

    box = 96
    f = ImageFont.truetype(str(font_path), size=48)
    nd = R._glyph_bitmap(f, "\ue000", box)
    chars = PROBE.split() + list(CN)

    solo = [c for c in chars if R._glyph_usable(f, c, box, nd)]

    with_fb = list(solo)
    if fallback and Path(fallback).exists():
        ff = ImageFont.truetype(str(fallback), size=48)
        ndf = R._glyph_bitmap(ff, "\ue000", box)
        for c in chars:
            if c in solo:
                continue
            if R._glyph_usable(ff, c, box, ndf):
                with_fb.append(c)

    return {
        "probe_total": len(chars),
        "solo": len(solo),
        "with_fallback": len(with_fb),
        "solo_missing": "".join(c for c in chars if c not in solo),
        "unfixable": "".join(c for c in chars if c not in with_fb),
    }


def run_one(name: str, path: Path, paper: Path, seed: int, out: Path) -> dict:
    import subprocess

    res = {"name": name, "file": str(path), "status": "FAIL"}
    if not path.exists():
        res["status"] = "MISSING"
        return res

    res["bytes"] = path.stat().st_size
    res["coverage"] = probe_coverage(path, FALLBACK)
    res["missing"] = E.measure_missing_rate(BASELINE, path, [FALLBACK])

    cmd = [sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts" / "render.py"),
           "--text", BASELINE, "--paper", str(paper), "--font", str(path),
           "--fallback-font", str(FALLBACK), "--seed", str(seed), "--out", str(out)]
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, timeout=600)
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    pages = sorted(out.glob("page_*.png"))
    if p.returncode != 0 or not pages:
        res["status"] = "RENDER_FAIL"
        res["error"] = [l for l in p.stderr.decode("utf-8", "replace").splitlines() if l.strip()][-2:]
        return res

    paper_d = json.loads(paper.read_text(encoding="utf-8"))
    res["line_deviation"] = E.measure_line_deviation(pages[0], paper_d)
    res["pages"] = len(pages)
    res["png_bytes"] = pages[0].stat().st_size
    err = p.stderr.decode("utf-8", "replace")
    res["fallback_fired"] = [l.strip() for l in err.splitlines() if "走回退字体" in l]
    res["status"] = "OK"
    res["sample"] = str(pages[0])
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="字体横向评分")
    ap.add_argument("--include-local", action="store_true", help="同时扫描 fonts/local/")
    ap.add_argument("--font", action="append", type=Path, default=[], help="追加本机字体路径，可重复")
    ap.add_argument("--paper", default="papers/a4_lined.json")
    ap.add_argument("--seed", type=int, default=77)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--save", action="store_true", help="样张存到 evals/out/")
    args = ap.parse_args()

    paper = ROOT / args.paper
    manifest = json.loads((ROOT / "fonts" / "fonts.manifest.json").read_text(encoding="utf-8"))
    targets = [ROOT / item["file"] for item in manifest["fonts"]
               if item.get("redistributable") is True and item.get("bundled") is not False]
    if args.include_local:
        targets += sorted(p for p in (ROOT / "fonts" / "local").glob("*")
                          if p.is_file() and p.suffix.lower() in (".ttf", ".otf", ".ttc"))
    targets = list(dict.fromkeys(path.resolve() for path in [*targets, *args.font]))

    output = ROOT / "evals" / "out"
    if args.save:
        output.mkdir(exist_ok=True)
        session = nullcontext(tempfile.mkdtemp(prefix="font-matrix-", dir=output))
    else:
        session = tempfile.TemporaryDirectory(prefix=".font-matrix-", dir=ROOT / "evals")
    with session as temporary:
        workdir = Path(temporary)
        rows = []
        for index, path in enumerate(targets, 1):
            name = path.stem.removesuffix("-Regular")
            row = run_one(name, path, paper, args.seed, workdir / f"{index:02d}-{name}")
            if not args.save:
                row.pop("sample", None)
            rows.append(row)
    ok = bool(rows) and all(row["status"] == "OK" for row in rows)

    if args.json:
        print(json.dumps({"ok": ok, "paper": paper.name, "seed": args.seed, "rows": rows},
                         ensure_ascii=False, indent=2))
        return 0 if ok else 1

    print("== 字体横向评分 · {p} · seed={s} ==".format(p=paper.name, s=args.seed))
    print("  {n:<24} {sym:>10} {fb:>5} {miss:>6} {line:>12} {ms:>7} {kb:>7}".format(
        n="字体", sym="符号(裸/配回退)", fb="回退", miss="缺字", line="落线 μ/max", ms="耗时", kb="PNG"))
    for r in rows:
        if r["status"] != "OK":
            print("  {n:<24} {s}".format(n=r["name"], s=r["status"]))
            continue
        cov = r["coverage"]
        ld = r["line_deviation"]
        print("  {n:<24} {a:>4}/{b:<5} {f:>5} {m:>5.0%} {l:>6}/{x:<5} {ms:>6} {kb:>6}".format(
            n=r["name"][:24], a=cov["solo"], b=cov["with_fallback"],
            f=len(r["fallback_fired"]), m=r["missing"]["rate"],
            l=ld["mean"] if ld["mean"] is not None else "-",
            x=ld["max"] if ld["max"] is not None else "-",
            ms=r["elapsed_ms"], kb=r["png_bytes"] // 1024))

    successful = [r for r in rows if r["status"] == "OK"]
    if successful:
        best = min(successful, key=lambda r: (r["missing"]["rate"],
                                      r["line_deviation"]["mean"] if r["line_deviation"]["mean"] is not None else float("inf"),
                                      -r["coverage"]["solo"]))
        print("\n  技术指标排名第一（缺字→落线→裸符号覆盖）：{n}".format(n=best["name"]))
        full = [r["name"] for r in successful if r["missing"]["rate"] == 0 and not r["coverage"]["unfixable"]]
        print("  配回退即可零缺字：{n}".format(n="、".join(full) if full else "无"))
    if args.save:
        print("  样张与数据：{d}".format(d=workdir))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
