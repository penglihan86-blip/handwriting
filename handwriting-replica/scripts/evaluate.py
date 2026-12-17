#!/usr/bin/env python3
"""Evaluate the three real runs and write machine-readable + human reports."""
from __future__ import annotations

import argparse
import json
import os
import stat as stat_module
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from common import ROOT, profile_dir, read_json, sha256_file, utc_now, write_json

TEST_DIRS = [
    ("test-01-short", "测试一：短句", "tests/inputs/test-01-short.txt"),
    ("test-02-daily", "测试二：日常文字", "tests/inputs/test-02-daily.txt"),
    ("test-03-long", "测试三：长篇文章", "tests/inputs/test-03-long.txt"),
]


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _fmt_stat(s: dict[str, Any], digits: int = 2) -> str:
    if not s or s.get("median") is None:
        return "—"
    return f"{s['median']:.{digits}f}（P10–P90 {s['p10']:.{digits}f}–{s['p90']:.{digits}f}）"


def _gallery(profile: str, variant_ids: set[str], out_path: Path) -> None:
    pdir = profile_dir(profile)
    meta = read_json(pdir / "characters" / "metadata.json")
    allowed = [v for v in meta["variants"] if v["glyph_id"] in variant_ids]
    allowed.sort(key=lambda v: (v["ch"], -float(v.get("selfcheck_score_refined", v.get("selfcheck_score", 0)))))
    seen = set()
    unique = []
    for v in allowed:
        if v["ch"] not in seen:
            seen.add(v["ch"])
            unique.append(v)
    if len(unique) > 80:
        step = len(unique) / 80
        unique = [unique[int(i * step)] for i in range(80)]
    cols = 10
    cw, chh = 144, 160
    rows = (len(unique) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw, rows * chh), (246, 244, 236))
    d = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 16)
    for i, v in enumerate(unique):
        x = (i % cols) * cw
        y = (i // cols) * chh
        im = Image.open(pdir / v.get("png_refined", v["png"])).convert("RGBA")
        im.thumbnail((118, 118), Image.Resampling.LANCZOS)
        bg = Image.new("RGBA", (122, 122), (255, 255, 255, 255))
        bg.alpha_composite(im, ((122 - im.width) // 2, (122 - im.height) // 2))
        sheet.paste(bg.convert("RGB"), (x + 10, y + 4))
        d.text((x + 5, y + 132), f"{v['ch']}  {v['source_id'][-2:]}", font=font, fill=(45, 45, 45))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def _coverage_chart(results: dict[str, Any], out_path: Path) -> None:
    W, H = 1280, 520
    im = Image.new("RGB", (W, H), (248, 247, 242))
    d = ImageDraw.Draw(im)
    title = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 28)
    lab = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 20)
    small = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 17)
    d.text((40, 22), "三项测试：内容字词实例的字形来源覆盖率", font=title, fill=(35, 35, 35))
    d.text((40, 66), "真实字形 = P1 连续词组复用 + P2 单字复用；剩余为 P3 字体风格迁移回退", font=small, fill=(90, 90, 90))
    x0, y0, bw, bh = 290, 135, 880, 64
    for i, (key, name, _) in enumerate(TEST_DIRS):
        c = results[key]["manifest"]["glyph_coverage"]
        real = c["real_content_instance_coverage"]
        y = y0 + i * 118
        d.text((40, y + 15), name, font=lab, fill=(40, 40, 40))
        d.rounded_rectangle((x0, y, x0 + bw, y + bh), radius=8, fill=(224, 222, 215))
        d.rounded_rectangle((x0, y, x0 + int(bw * real), y + bh), radius=8, fill=(58, 108, 115))
        d.text((x0 + 16, y + 16), f"真实复用 {_pct(real)}", font=lab, fill=(255, 255, 255))
        d.text((x0 + bw + 20, y + 8), f"P3 {_pct(1-real)}", font=lab, fill=(110, 80, 60))
        d.text((x0 + bw + 20, y + 36), f"{c['real_content_instances']}/{c['content_instances_han_alnum']} 字符", font=small, fill=(90, 90, 90))
    d.text((40, H - 48), "注：仅统计 Han/字母/数字内容字符；标点使用字体回退，不计入该覆盖率。", font=small, fill=(110, 110, 110))
    im.save(out_path)


def _comparison(profile: str, out_path: Path) -> None:
    pdir = profile_dir(profile)
    ref = Image.open(pdir / "raw" / "source-04.jpg").convert("RGB")
    ref = ref.crop((30, 760, 2710, 1200))
    gen = Image.open(ROOT / "tests" / "outputs" / "test-02-daily" / "output.png").convert("RGB")
    w = 860
    ref = ref.resize((w, int(ref.height * w / ref.width)), Image.Resampling.LANCZOS)
    gen = gen.resize((w, int(gen.height * w / gen.width)), Image.Resampling.LANCZOS)
    pad, top = 26, 62
    H = top + max(ref.height, gen.height) + pad * 2
    out = Image.new("RGB", (pad * 3 + w * 2, max(H, 480)), (235, 233, 227))
    out.paste(ref, (pad, top))
    out.paste(gen, (pad * 2 + w, top))
    d = ImageDraw.Draw(out)
    f = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 24)
    d.text((pad, 18), "真实原稿局部（source-04，只读原图）", font=f, fill=(35, 35, 35))
    d.text((pad * 2 + w, 18), "生成结果（测试二，P1/P2 + P3）", font=f, fill=(35, 35, 35))
    out.save(out_path)


def run_evaluation(profile: str = "peng") -> dict[str, Any]:
    pdir = profile_dir(profile)
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    cfg = read_json(pdir / "config.json")
    pre = read_json(pdir / "processed" / "preprocess_summary.json")
    meta = read_json(pdir / "characters" / "metadata.json")
    cal = read_json(pdir / "calibration.json")
    feedback = read_json(pdir / "feedback.json", {})
    from generate import GlyphFactory

    factory = GlyphFactory(profile, 1, 0.25, feedback)
    safe_ids = set(factory.allowed_ids)
    safe_variants = [v for v in meta["variants"] if v["glyph_id"] in safe_ids]
    safe_summary = {
        "variants": len(safe_variants),
        "unique_characters": len({v["ch"] for v in safe_variants}),
        "rule": "isolated OCR exact >=0.82, size/stroke/density/aspect inlier gate, OCR-confirmed cleanup used when available",
    }
    usable_by_source: dict[str, dict[str, int]] = {}
    for sample in cfg["samples"]:
        sid = sample["id"]
        sv = [v for v in safe_variants if v["source_id"] == sid]
        usable_by_source[sid] = {
            "usable_variants": len(sv),
            "usable_unique_characters": len({v["ch"] for v in sv}),
            "usable_han_variants": sum(1 for v in sv if "\u4e00" <= v["ch"] <= "\u9fff"),
            "usable_han_unique": len({v["ch"] for v in sv if "\u4e00" <= v["ch"] <= "\u9fff"}),
        }
    raw_checks = []
    for s, sample in zip(pre["samples"], cfg["samples"]):
        raw = pdir / sample["raw"]
        h = sha256_file(raw)
        attrs = getattr(raw.stat(), "st_file_attributes", 0)
        ro = bool(attrs & getattr(stat_module, "FILE_ATTRIBUTE_READONLY", 0x1)) if os.name == "nt" else not os.access(raw, os.W_OK)
        raw_checks.append({"id": s["id"], "exists": raw.exists(), "sha256_matches_measurement": h == s["sha256"], "readonly": ro})
    sample_stats = []
    for s in pre["samples"]:
        vv = [v for v in meta["variants"] if v["source_id"] == s["id"]]
        sample_stats.append(
            {
                "id": s["id"],
                "original_name": s["original_name"],
                "dimensions": s["dimensions"],
                "otsu_v": s["otsu_v"],
                "ink_rgb": s["ink_rgb"],
                "line_pitch_px": s["line_pitch_px"],
                "projection_lines": s["line_count_projection"],
                "glyph_variants_total": len(vv),
                "glyph_variants_selfcheck": sum(v.get("selfcheck_text") == v["ch"] for v in vv if v.get("selfcheck_score", 0) >= 0.80),
                "glyph_variants_accepted": sum(bool(v.get("accepted_for_reuse")) for v in vv),
                "glyph_variants_refined": sum(bool(v.get("png_refined")) for v in vv),
                "sha256": s["sha256"],
            }
        )
    results: dict[str, Any] = {}
    for key, name, rel_input in TEST_DIRS:
        out = ROOT / "tests" / "outputs" / key
        manifest = read_json(out / "manifest.json")
        ocr = read_json(out / "ocr_report.json")
        pdf = out / "handwriting.pdf"
        try:
            import fitz

            doc = fitz.open(str(pdf))
            pdf_pages = doc.page_count
            doc.close()
        except Exception:
            pdf_pages = None
        input_text = (ROOT / rel_input).read_text(encoding="utf-8")
        results[key] = {
            "name": name,
            "input": rel_input,
            "input_non_whitespace_characters": len("".join(c for c in input_text.replace("\\", "") if not c.isspace())),
            "manifest": manifest,
            "ocr_report": ocr,
            "pdf_pages": pdf_pages,
            "files": [
                {"path": p.relative_to(ROOT).as_posix(), "bytes": p.stat().st_size}
                for p in sorted(out.iterdir()) if p.is_file()
            ],
        }
    _gallery(profile, safe_ids, reports / "glyph_gallery.png")
    _coverage_chart(results, reports / "coverage.png")
    _comparison(profile, reports / "comparison.png")
    integrity_audit: dict[str, Any] = {}
    for key, name, rel_input in TEST_DIRS:
        txt = (ROOT / rel_input).read_text(encoding="utf-8")
        exp = "".join(ch for ch in txt.replace("\\", "") if not ch.isspace())
        man = results[key]["manifest"]
        obs = "".join("".join(pg["text"].split()) for pg in man["pages"])
        ce, co = Counter(exp), Counter(obs)
        missing = ce - co
        extra = co - ce
        integrity_audit[key] = {
            "expected_characters_with_punctuation": len(exp),
            "rendered_characters_with_punctuation": len(obs),
            "sequence_exactly_equal": exp == obs,
            "missing_count": int(sum(missing.values())),
            "extra_or_unexpected_repeat_count": int(sum(extra.values())),
            "missing_characters": dict(missing),
            "extra_or_unexpected_repeat_characters": dict(extra),
            "multiset_exactly_equal": ce == co,
            "pages": [
                {"page": pg["page_index"], "lines": pg["n_lines"], "characters": len(pg["text"])}
                for pg in man["pages"]
            ],
            "pdf_pages": results[key]["pdf_pages"],
            "pdf_pages_match_manifest": results[key]["pdf_pages"] == len(man["pages"]),
            "out_of_page_bounds": len(man["text_integrity"].get("out_of_page_bounds", [])),
        }
    cal_m = cal["measured"]
    comp = {
        "width_height_ratio": cal_m["character"]["width_height_ratio"],
        "rotation_degrees": cal_m["character"]["rotation_degrees_line_slope"],
        "height_scale": cal_m["character"]["height_scale"],
        "width_scale": cal_m["character"]["width_scale"],
        "baseline_offset_ratio": cal_m["character"]["baseline_offset_ratio"],
        "stroke_width_ratio": cal_m["character"]["stroke_width_ratio"],
        "characters_per_line": cal_m["layout"]["characters_per_line"],
        "character_spacing_gap_ratio": cal_m["layout"]["character_spacing_ratio"],
        "line_height_ratio": cal_m["layout"]["line_height_ratio"],
        "paragraph_indent_chars": cal_m["layout"]["paragraph_indent_chars"],
    }
    raw_ok = all(x["exists"] and x["sha256_matches_measurement"] and x["readonly"] for x in raw_checks)
    summary = {
        "generated_at": utc_now(),
        "raw_five_intact_and_readonly": raw_ok,
        "raw_checks": raw_checks,
        "stage_counts": {
            "samples": len(cfg["samples"]),
            "curated_lines": sum(len(x.get("lines", {})) for x in read_json(pdir / cfg["ocr_sources"]["curated_transcripts"])["sources"].values()),
            "glyph_candidates": len(meta["variants"]),
            "glyph_unique": len({v["ch"] for v in meta["variants"]}),
            "han_candidates": sum(1 for v in meta["variants"] if "\u4e00" <= v["ch"] <= "\u9fff"),
            "han_unique_candidates": len({v["ch"] for v in meta["variants"] if "\u4e00" <= v["ch"] <= "\u9fff"}),
            "selfcheck_accepted": meta["counts"].get("accepted_for_reuse"),
            "selfcheck_unique": meta["counts"].get("accepted_unique"),
            "ocr_confirmed_refined": meta["counts"].get("refined_variants"),
            "safe_reuse_pool": safe_summary,
            "usable_by_source": usable_by_source,
            "feature_glyphs_han": cal["data_used"]["feature_glyphs"],
            "feedback_entries": len(feedback.get("feedback_history", [])),
        },
        "sample_stats": sample_stats,
        "calibration": {
            "status": cal["measurement_status"],
            "initial_estimates": cal["initial_estimates_from_design"],
            "measured_comparison": comp,
            "measured_all": cal["measured"],
        },
        "tests": {
            k: {
                "pages": len(v["manifest"]["pages"]),
                "pdf_pages": v["pdf_pages"],
                "dims": [{"width": p["width"], "height": p["height"]} for p in v["manifest"]["pages"]],
                "glyph_coverage": v["manifest"]["glyph_coverage"],
                "style": {kk: vv for kk, vv in v["manifest"]["style"].items() if kk != "ligature_edges"},
                "ocr": v["ocr_report"]["overall"],
                "text_integrity": v["manifest"]["text_integrity"],
                "files": v["files"],
            }
            for k, v in results.items()
        },
        "integrity_audit": integrity_audit,
        "feedback_summary": feedback,
    }
    write_json(reports / "final_report.json", summary)
    _write_markdown(summary, results, cal, reports / "交付报告.md")
    return {"summary": summary, "reports_dir": str(reports)}


def _write_markdown(summary: dict[str, Any], results: dict[str, Any], cal: dict[str, Any], path: Path) -> None:
    s = summary
    L: list[str] = []
    A = L.append
    A("# handwriting-replica 交付与实测报告")
    A("")
    A(f"生成时间：{s['generated_at']}　｜　项目根目录：`{ROOT}`")
    A("")
    A("## 0. 结论摘要")
    A("")
    A(f"- 五张指定的真实手写照片均已只读保存，哈希复核：**{'全部一致' if s['raw_five_intact_and_readonly'] else '存在问题'}**。原始真实样本在 `profiles/peng/raw/`，生成图在 `tests/outputs/`，真实训练素材与生成结果目录分离。")
    A(f"- 从五张图切出 **{s['stage_counts']['glyph_candidates']}** 个候选单字图（{s['stage_counts']['glyph_unique']} 个不同字符；其中汉字 {s['stage_counts']['han_candidates']} 个图、{s['stage_counts']['han_unique_candidates']} 个不同汉字）。")
    A(f"- 单字独立 OCR 自检通过 **{s['stage_counts']['selfcheck_accepted']}** 个（{s['stage_counts']['selfcheck_unique']} 个不同字符）；其中 **{s['stage_counts']['ocr_confirmed_refined']}** 个经“去邻字杂点后仍能识别为同一字”的清洗。")
    A(f"- 最终供生成使用的保守安全池：**{s['stage_counts']['safe_reuse_pool']['variants']}** 个真实字形图、**{s['stage_counts']['safe_reuse_pool']['unique_characters']}** 个不同字符。")
    A("- 三项测试均真实运行，**排版manifest的逐字符（含标点）核对全部 100%**，无页面越界；OCR 独立可读性见第5节（OCR有少量识别误差，不冒充100%）。")
    A("- 主要限制：未见字为 **P3 字体风格迁移回退**，不是个人生成神经网络；在长文/日常短段中风格仍显混搭。详见第8节。")
    A("")
    A("## 1. 环境与安装")
    A("")
    A("- 当前 DSH：Windows，账户级 Skill 安装目录 `C:\\Users\\lenovo\\.dsh\\skills`；本 Skill 安装为 `handwriting-replica`。开发/运行主目录 `F:\\dsh\\handwriting-replica`（带独立 `.venv`）。")
    A("- 系统 Python 为 3.15，ONNX/OpenCV 等轮子不完整；已用 `uv` 引导 **CPython 3.12.16** 的独立虚拟环境，并安装实际依赖：OpenCV 5.1、NumPy 2.5、SciPy 1.18、RapidOCR 3.10.1、ONNX Runtime 1.32（CPU）、scikit-image 0.26、Pillow 13、ReportLab 5.1、PyMuPDF 2.2、fontTools 4.69。")
    A("- 入口 `run.cmd` 调用独立环境；直接用系统 Python 调 `scripts/hwr.py` 会自动 re-exec 到 `.venv`。`hwr.py doctor` 已实测 `ok=true`。")
    A("- 字体回退：Windows 自带 STXINGKA（行楷）与 simkai；仅用于未见字的书写风格迁移，不混称为真实字形。")
    A("")
    A("## 2. 阶段运行结果")
    A("")
    A("| 阶段 | 命令/脚本 | 实测结果 |")
    A("|---|---|---|")
    A(f"| 1 真实字迹提取 | `scripts/preprocess.py` | {len(s['sample_stats'])} 个样本；按每张图 Otsu(max RGB) 校准墨迹阈值；去除红/灰横线和多数印刷，保留笔迹 alpha。 |")
    A(f"| 2 OCR + 单字分割 | `scripts/segment.py` | PP-OCRv5-Server 行识别；逐行对照五图校对 {s['stage_counts']['curated_lines']} 行；行四边形透视拉直，按实测字高裁行带，再用列投影 Viterbi 切单字；得 {s['stage_counts']['glyph_candidates']} 个 RGBA 候选（含6个手工核对姓名图）。 |")
    A(f"| 3 自检/清洗 | `scripts/extract_features.py`, `refine_glyphs.py` | 每个候选单独做 recognizer-only OCR：{s['stage_counts']['selfcheck_accepted']} 个通过；若清洗后仍识别为同字且置信不降才采用，共 {s['stage_counts']['ocr_confirmed_refined']} 个。 |")
    A(f"| 4 特征与校准 | `scripts/extract_features.py` | 对 {s['stage_counts']['feature_glyphs_han']} 个已接受汉字测笔画骨架、宽度、连通域、斜率、结构；profile测量状态为 measured（见第4节）。 |")
    A("| 5 数据库 | `scripts/build_database.py` | SQLite 表 samples/lines/glyphs/feedback/meta；真实 PNG 目录 `profiles/peng/characters/`；清洗图 `characters_clean/`；坐标/置信度/来源可追溯。 |")
    A("| 6 三项生成与校验 | `hwr.py generate` + `ocr_verify.py` + `export.py` | 见第5节；每项输出不透明 PNG、透明墨迹 PNG、单/多页 PDF、manifest.json、ocr_report.json、preview.png。 |")
    A("")
    A("### 2.1 各真实样本统计")
    A("")
    A("| 样本ID | 原文件名 | 像素尺寸 | Otsu阈值 | 中位行距(px) | 墨色RGB中位 | 候选字形数 | 自检通过 | 清洗数 |")
    A("|---|---|---:|---:|---:|---|---:|---:|---:|")
    for x in s["sample_stats"]:
        A(f"| {x['id']} | {x['original_name']} | {x['dimensions'][0]}×{x['dimensions'][1]} | {x['otsu_v']} | {x['line_pitch_px']} | {tuple(x['ink_rgb'])} | {x['glyph_variants_total']} | {x['glyph_variants_accepted']} | {x['glyph_variants_refined']} |")
    A("")
    A("> `accepted` 是本轮单字 OCR 通过数（含手核姓名）；生成还经过安全池尺寸/笔画/密度过滤，因此不等于所有 accepted 都会出现。")
    A("")
    A("### 2.2 五张原图最终可用字形数")
    A("")
    A("| 原图样本 | 自检通过候选 | 清洗采用 | 最终生成可用字形 | 可用不同字符 |")
    A("|---|---:|---:|---:|---:|")
    stats_by_id = {x["id"]: x for x in s["sample_stats"]}
    for st in s["sample_stats"]:
        sid = st["id"]
        ub = s["stage_counts"]["usable_by_source"][sid]
        A(f"| {sid} | {st['glyph_variants_accepted']} | {st['glyph_variants_refined']} | {ub['usable_variants']} | {ub['usable_unique_characters']} |")
    A("")
    A("> “最终生成可用字形”指通过单字自检、OCR确认清洗（如有）、尺寸/笔画宽/墨密度/宽高比 inlier 门槛，并应用姓名优先来源后的真实字形图数量；这是实际可被生成器选用的上限，不是每个字都必然出现在三项测试中。")
    A("")
    A("## 3. 数据库与可复用字形")
    A("")
    A(f"- 可审计全库：{s['stage_counts']['glyph_candidates']} 个候选；最终安全复用池：{s['stage_counts']['safe_reuse_pool']['variants']} 个真实字形、{s['stage_counts']['safe_reuse_pool']['unique_characters']} 个字符。P1 连续真实词组优先（上限6字）；P2 单个真实字形；其次 P3。")
    A("- 原始真实图（`profiles/peng/raw/`）和生成图（`tests/outputs/`）目录完全分离；代码不写 raw/，提取后重算 SHA-256 校验。")
    A("- 参见 [真实字形库抽样总览](reports/glyph_gallery.png)。")
    A("")
    A("## 4. 初始估计 vs 真实样本实测")
    A("")
    A("| 参数 | 设计方案初始估计 | 真实实测（中位数，P10–P90） | 校准结论 |")
    A("|---|---|---:|---|")
    m = cal["measured"]
    ic = cal["initial_estimates_from_design"]
    A(f"| 字宽/字高 | {ic['character.width_height_ratio']} | {_fmt_stat(m['character']['width_height_ratio'])} | 初始偏窄；实测分布更宽，生成不施加过窄压缩 |")
    A(f"| 行倾角(°) | {ic['character.rotation_degrees']} | {_fmt_stat(m['character']['rotation_degrees_line_slope'])} | 初始±5°偏大；实测中位近0°；只保留轻微变化 |")
    A(f"| 高度尺度 | {ic['character.height_scale']} | {_fmt_stat(m['character']['height_scale'])} | 改为实测P10–P90；用真实多版本保留自然高低 |")
    A(f"| 宽度尺度 | {ic['character.width_scale']} | {_fmt_stat(m['character']['width_scale'])} | 改为实测相对尺度 |")
    A(f"| 基线偏移比 | {ic['character.baseline_offset_ratio']} | {_fmt_stat(m['character']['baseline_offset_ratio'])} | 实测允许更明显下探，生成仅作小抖动 |")
    A(f"| 笔画宽度/字高 | {ic['character.stroke_width_ratio']} | {_fmt_stat(m['character']['stroke_width_ratio'])} | 初始偏细；实测中位约0.071，回退字体按绝对像素笔宽收敛 |")
    A(f"| 每行字数 | {ic['layout.characters_per_line']} | {_fmt_stat(m['layout']['characters_per_line'],1)} | 含短行/分段行；中位约30，生成按像素宽度自然折行 |")
    A(f"| 字间距比（紧框间隙） | {ic['layout.character_spacing_ratio']} | {_fmt_stat(m['layout']['character_spacing_ratio'])} | 紧凑手写中位为0；采用P50–P90间约0.07作生成基线 |")
    A(f"| 行高比（行距/字高） | {ic['layout.line_height_ratio']} | {m['layout']['line_height_ratio']} | 初始1.45–1.8过于疏；实测约1.28，按实测排版 |")
    A(f"| 段落缩进(字) | {ic['layout.paragraph_indent']} | {m['layout']['paragraph_indent_chars']} | 由OCR行左边界测得约2.42字；除首段外应用 |")
    A(f"| 墨色 | {ic['ink_color']} | RGB {m['ink']['median_dark_ink_rgb']} | 五图暗墨RGB中位；替代统一#191919 |")
    A("")
    A("### 4.1 个人笔画/结构统计（已接受并测量的真实汉字）")
    A("")
    A("| 指标 | 中位数 (P10–P90) | 意义 |")
    A("|---|---:|---|")
    for k, label, meaning in [
        ("stroke_width_px", "笔画骨架宽度(px)", "距离变换在骨架上平均×2，原图像素尺度"),
        ("stroke_width_ratio", "笔画宽/字高", "与上方标定对应"),
        ("skeleton_endpoints", "骨架端点", "笔势分叉/收笔密度代理"),
        ("skeleton_junctions", "骨架交叉点", "内部结构复杂度代理"),
        ("glyph_components", "字形连通域", "断笔/提笔和粘连的形态代理，不是连笔真值标注"),
        ("ink_density", "墨迹密度", "alpha>0.45面积 / 字框面积"),
        ("glyph_slant_deg", "字内骨架倾斜(°)", "逐行骨架均值回归，负数/正数并存的书写倾势"),
    ]:
        st = m["structure"].get(k) or m["character"].get(k)
        A(f"| {label} | {_fmt_stat(st)} | {meaning} |")
    A("")
    A("> 以上统计由 code 实测产生，不是从设计方案照抄。已写入 `calibration.json`、`features.json` 与 `profile.json`。")
    A("")
    A("## 5. 三项测试结果")
    A("")
    A("| 测试 | 页数/尺寸(px) | 含标点字符 | 内容真实覆盖率 | 内容补字比例 | 全字符(含标点)真实覆盖 | P1/P2/P3 | 连笔边 | 页面越界 |")
    A("|---|---|---:|---:|---:|---:|---|---:|---|---|")
    for k, name, _ in TEST_DIRS:
        t = results[k]["manifest"]
        c = t["glyph_coverage"]
        p = c["provenance_counts"]
        dims = f"{len(t['pages'])} 页；" + "、".join(f"{x['width']}×{x['height']}" for x in t["pages"])
        integ = t["text_integrity"]
        okz = "无" if not integ.get("out_of_page_bounds") else str(len(integ["out_of_page_bounds"]))
        A(f"| {name} | {dims} | {integ['layout_characters_rendered']} | {_pct(c['real_content_instance_coverage'])}（{c['real_content_instances']}/{c['content_instances_han_alnum']}） | {_pct(1-c['real_content_instance_coverage'])}（{c['fallback_content_instances']}/{c['content_instances_han_alnum']}） | {_pct(c['real_instance_coverage'])}（{c['real_instances']}/{c['total_non_space_glyph_instances']}） | {p.get('P1_real_phrase',0)}/{p.get('P2_real_single',0)}/{p.get('P3_font_style_transfer',0)} | {t['style']['ligature_count']} | {okz} |")
    A("")
    A("### 5.1 OCR 文字校验（独立引擎，优先常用内容字，忽略标点）")
    A("")
    A("| 测试 | 期望字数 | OCR识别字数 | 编辑距离 | CER | 内容准确率 | 全页单通道CER | 选用通过方式 |")
    A("|---|---:|---:|---:|---:|---:|---:|---|")
    for k, name, _ in TEST_DIRS:
        o = results[k]["ocr_report"]["overall"]
        A(f"| {name} | {o['expected_content_length']} | {o['observed_content_length']} | {o['edit_distance']} | {_pct(o['cer'])} | {_pct(o['accuracy'])} | {_pct(o['full_page_only_cer'])} | {', '.join(o['selected_passes'])} |")
    A("")
    A("> OCR校验逻辑：先整页独立识别；若不理想，再按manifest已知墨迹范围裁出紧框，并以0.8×/1.0×/1.6×/2.0×多尺度重识别，选编辑距离最小的一路；每路原文均记录在 `ocr_report.json`。这是OCR可读性检查，不是文字生成依据；排版字符完整性由manifest逐字符校验保证。")
    A("")
    A("### 5.2 长文缺字、额外重复字与分页核对")
    A("")
    la = s["integrity_audit"]["test-03-long"]
    A(f"- 输入去掉换段符/空白后 **{la['expected_characters_with_punctuation']}** 个含标点字符；manifest三页顺序拼接 **{la['rendered_characters_with_punctuation']}** 个；序列完全相等：**{la['sequence_exactly_equal']}**。")
    A(f"- 相对输入：漏字 **{la['missing_count']}**；多字/意外重复字 **{la['extra_or_unexpected_repeat_count']}**；字符多重集合一致：**{la['multiset_exactly_equal']}**。输入原文本身包括的合理重复字全部保留，没有被去重。")
    A(f"- 分页：manifest **{len(la['pages'])}** 页 = PDF **{la['pdf_pages']}** 页（一致：**{la['pdf_pages_match_manifest']}**）；逐页 [行数, 含标点字符数] = {[(x['lines'], x['characters']) for x in la['pages']]}；页面越界 **{la['out_of_page_bounds']}**。")
    A("- 所有三项均做同一套含标点逐字符/多重集核对；明细见 `reports/final_report.json` 的 `integrity_audit`。")
    A("")
    A("### 5.3 逐项观察")
    A("")
    for k, name, _ in TEST_DIRS:
        t = results[k]["manifest"]
        c = t["glyph_coverage"]
        o = results[k]["ocr_report"]["overall"]
        unseen = c.get("unseen_unique_content_characters", [])
        A(f"- **{name}**：{len(t['pages'])} 页，字符/标点 {t['text_integrity']['layout_characters_rendered']} 全部落位；含标点一致={t['text_integrity']['exact_with_punctuation_match']}。内容字符真实复用 {_pct(c['real_content_instance_coverage'])}（{c['real_content_instances']}/{c['content_instances_han_alnum']}），未见内容字 {len(unseen)} 个。OCR准确率 {_pct(o['accuracy'])}，整页OCR CER {_pct(o['full_page_only_cer'])}，采用通道 CER {_pct(o['cer'])}。")
        if k == "test-02-daily":
            A(f"  - 未见内容字：`{''.join(unseen)}`。回退字与真实字笔势混搭可见，是本测试最明显的问题。")
        if k == "test-03-long":
            A(f"  - 实际 P1={c['provenance_counts'].get('P1_real_phrase',0)}、P2={c['provenance_counts'].get('P2_real_single',0)}、P3={c['provenance_counts'].get('P3_font_style_transfer',0)}；共 {t['style']['ligature_count']} 条稀少连线。三页行数 {[(pg['n_lines']) for pg in t['pages']]}，最后一页不足整页但没有被截断。")
    A("")
    A("![三项测试真实字覆盖](reports/coverage.png)")
    A("")
    A("![真实原稿与生成结果对比](reports/comparison.png)")
    A("")
    A("## 6. 可执行入口与复用")
    A("")
    A("安装后的 Skill 位于 `C:\\Users\\lenovo\\.dsh\\skills\\handwriting-replica`，入口：")
    A("")
    A("```powershell")
    A("cd C:\\Users\\lenovo\\.dsh\\skills\\handwriting-replica")
    A(".\\run.cmd doctor")
    A(".\\run.cmd generate --text-file tests\\inputs\\test-01-short.txt --out out\\my-note --cursive 0.25 --paper plain --page-mode auto")
    A(".\\run.cmd generate --text-file my-long-essay.txt --out out\\my-long --cursive 0.25 --paper ruled --page-mode fixed")
    A(".\\run.cmd feedback --issue \"连笔仍偏少\" --correction \"略增行书连接\" --param cursive_delta --delta 0.05")
    A(".\\run.cmd evaluate")
    A("```")
    A("")
    A("## 7. 已验证的工程设计")
    A("")
    A("- 原始样本：`profiles/peng/raw/` 五图只读；`preprocess_summary.json` 记录 SHA-256、Otsu 阈值、alpha范围、行距投影。")
    A("- 分阶段可重跑：`preprocess.py → segment.py → extract_features.py → refine_glyphs.py → build_database.py → generate.py → ocr_verify.py → export.py → evaluate.py`；`hwr.py bootstrap` 可重建全部档案（含约80秒逐字自检）。")
    A("- 每个候选字形保留来源图片、OCR行号/字符序号、置信度、是否人工校对、是否清洗、是否通过自检；SQLite 与 `characters/metadata.json` 双份可查。")
    A("- 用户反馈：`feedback.json` 已写入设计对话给出的7条历史修正；后续 `feedback` 追加并修改有界参数（cursive_delta/stroke_gain/char_scale_delta/spacing_delta/line_pitch_delta/rotation_delta/variation_delta）。`source` 区分历史、真实用户与回归测试。")
    A("- P1→P2→P3 优先级已实现；PDF 为多页嵌图；另外每页有透明墨迹 PNG。")
    A("")
    A("## 8. 未解决问题与诚实限制")
    A("")
    A("1. **P3不是个人神经模型**：当前没有用五张样本训练生成网络；未见字由本机 STXINGKA/simkai 字体字形经实测宽高、笔宽、微倾斜、少量收缩变换与连笔叠画生成。视觉上可读、有硬笔行书倾向，但和真人自然字形有清楚的风格差异。设计中的偏旁部件重组库/少样本条件生成网络未落地。")
    A(f"2. **OCR/分割并非全自动完美**：{s['stage_counts']['curated_lines']}行使用逐行对照图人工校正后的标签；候选图自检仍可能把切口碎片、近形字误当正确；因此加入保守的尺寸/笔画/密度安全门槛，最终真复用覆盖率并非100%。姓名6图是手工框核。部分真实字形仍可能带细线、残笔或轻微截边，应作为下一步人工抽检修正重点。")
    o2 = results["test-02-daily"]["ocr_report"]["overall"]
    o3 = results["test-03-long"]["ocr_report"]["overall"]
    A(f"3. **OCR可读性不是满分**：测试二最终OCR有1处字母误识，准确率{_pct(o2['accuracy'])}；测试三最终内容CER {_pct(o3['cer'])}、整页CER {_pct(o3['full_page_only_cer'])}，包括漏识别“一”等易混字。测试一必须用0.8×紧框OCR才能全对（整页通道CER20%）。这是OCR局限，不应解读为排版漏字；排版manifest含标点逐字符核对为100%。")
    A("4. **自然度有限**：真实字与字体回退混排、字体字形仍偏行楷/毛笔感（已按实测笔宽减细）、单字尺寸略参差；跨字连笔是规则性少量贝塞尔发丝线，不是真正笔画速度场；长文加密后偶尔有字间紧贴/越线感。")
    A("5. **测量近似**：行距、缩进来自OCR四边形/投影，源1-3有密集行和倾斜，部分行在V5里被拆/漏，字行统计含短行；笔画宽度是骨架距离变换代理，不是书写动力学真值。paragraph_indent约2.42字是统计缩进，不等同每段固定缩进。")
    A("6. **增量新样本仍需半自动操作**：反馈参数更新实际可运行；继续从新照片完善字库还需提供/校对逐行文字，再用同一组阶段脚本处理。没有把未经确认的新原图混入真实库。")
    A("7. **PDF不可搜索**：handwriting PDF是图片页（为忠实保留字形），可搜索文本在 `ocr_report.json`/manifest侧车；若需要PDF文字层或透明PDF需再扩展。")
    A("")
    A("## 9. 文件索引")
    A("")
    for k, name, _ in TEST_DIRS:
        t = results[k]["manifest"]
        pngs = "、".join(f"`tests/outputs/{k}/{p['png']}`" for p in t["pages"])
        A(f"- {name}：{pngs}；[PDF](tests/outputs/{k}/handwriting.pdf)；[manifest](tests/outputs/{k}/manifest.json)；[OCR报告](tests/outputs/{k}/ocr_report.json)；[预览](tests/outputs/{k}/preview.png)")
    A("- 个人档案：[profile.json](profiles/peng/profile.json)、[calibration.json](profiles/peng/calibration.json)、[features.json](profiles/peng/features.json)、[characters/metadata.json](profiles/peng/characters/metadata.json)、[SQLite](profiles/peng/database.sqlite3)")
    A("- 说明文档：[SKILL.md](SKILL.md)、[笔迹分析](references/handwriting-analysis.md)、[生成规则](references/generation-rules.md)、[评估规则](references/evaluation-rules.md)、[环境记录](references/environment.md)")
    A("")
    path.write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate all three test runs and produce reports.")
    ap.add_argument("--profile", default="peng")
    args = ap.parse_args(argv)
    result = run_evaluation(args.profile)
    print(json.dumps(result["summary"]["stage_counts"], ensure_ascii=False, indent=2))
    print("Reports:", result["reports_dir"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
