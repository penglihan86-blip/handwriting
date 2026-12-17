#!/usr/bin/env python3
"""handwriting-replica unified command line entry point."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure the bundled Python 3.12 runtime before importing OpenCV/onnxruntime.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, VENV_PYTHON, ensure_runtime, profile_dir, read_json  # noqa: E402


def cmd_doctor(args: argparse.Namespace) -> int:
    import importlib
    import platform

    mods = ["cv2", "numpy", "PIL", "scipy", "rapidocr", "onnxruntime", "skimage", "reportlab", "fitz"]
    info = {
        "root": str(ROOT),
        "python": sys.executable,
        "python_version": platform.python_version(),
        "venv_python": str(VENV_PYTHON),
        "venv_exists": VENV_PYTHON.exists(),
        "packages": {},
        "fonts": {},
    }
    for m in mods:
        try:
            mod = importlib.import_module(m)
            info["packages"][m] = getattr(mod, "__version__", "installed")
        except Exception as e:
            info["packages"][m] = f"MISSING: {e}"
    for n in ["STXINGKA.TTF", "simkai.ttf", "STFANGSO.TTF"]:
        p = Path(r"C:\Windows\Fonts") / n
        info["fonts"][n] = p.exists()
    prof = profile_dir(args.profile)
    info["installed_skill"] = str(Path.home() / ".dsh" / "skills" / "handwriting-replica")
    info["raw_samples"] = (
        len([p for p in (prof / "raw").iterdir() if p.is_file() and p.name.startswith("source-")])
        if (prof / "raw").exists() else 0
    )
    info["stroke_structure_asset"] = (ROOT / "assets" / "stroke_structure" / "personal_stroke_medians.json.gz").exists()
    info["printed_font_fallback_enabled"] = False
    info["profile_ready"] = (prof / "database.sqlite3").exists()
    if (prof / "characters" / "metadata.json").exists():
        meta = read_json(prof / "characters" / "metadata.json")
        info["characters"] = meta.get("counts", {})
    cfg = read_json(prof / "config.json", {})
    info["ok"] = all(not str(v).startswith("MISSING") for v in info["packages"].values()) and info["stroke_structure_asset"] and info["raw_samples"] == len(cfg.get("samples", []))
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info["ok"] else 1


def cmd_extract(args: argparse.Namespace) -> int:
    from preprocess import run_extract

    s = run_extract(args.profile, force=args.force)
    print(json.dumps(s["totals"], ensure_ascii=False, indent=2))
    return 0


def cmd_segment(args: argparse.Namespace) -> int:
    from segment import run_segment

    m = run_segment(args.profile, clean=args.clean)
    print(json.dumps(m["counts"], ensure_ascii=False, indent=2))
    return 0


def cmd_features(args: argparse.Namespace) -> int:
    from extract_features import run_features

    c = run_features(args.profile, verify=not args.no_verify, force_verify=args.force_verify)
    print(json.dumps(c["data_used"], ensure_ascii=False, indent=2))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    from build_database import run_build

    s = run_build(args.profile)
    print(json.dumps(s["tables"], ensure_ascii=False, indent=2))
    return 0


def cmd_bootstrap(args: argparse.Namespace) -> int:
    from preprocess import run_extract
    from segment import run_segment
    from extract_features import run_features
    from build_database import run_build
    from update_profile import init_feedback

    print("[1/5] extract ink / line geometry", flush=True)
    print(json.dumps(run_extract(args.profile, force=args.force)["totals"], ensure_ascii=False), flush=True)
    print("[2/5] segment verified character variants", flush=True)
    m = run_segment(args.profile, clean=True)
    print(json.dumps(m["counts"], ensure_ascii=False), flush=True)
    print("[3/5] isolated-glyph OCR quality checks", flush=True)
    c = run_features(args.profile, verify=True, force_verify=True)
    print(json.dumps(c["data_used"], ensure_ascii=False), flush=True)
    print("[4/5] feedback state + SQLite index", flush=True)
    init_feedback(args.profile)
    s = run_build(args.profile)
    print(json.dumps(s["tables"], ensure_ascii=False), flush=True)
    print("[5/5] done", flush=True)
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    from generate import render_document
    from ocr_verify import verify_document

    text = args.text if args.text is not None else Path(args.text_file).read_text(encoding="utf-8")
    out = Path(args.out).resolve()
    manifest = render_document(
        args.profile, text, out,
        cursive=args.cursive, paper=args.paper, page_mode=args.page_mode,
        fixed_height=args.page_height, seed=args.seed,
        indent_first_paragraph=args.indent_first, task_name=args.task_name,
    )
    rep = None
    if not args.no_ocr:
        rep = verify_document(out)
        manifest = read_json(out / "manifest.json")
        manifest["ocr"] = rep["overall"]
        from common import write_json

        write_json(out / "manifest.json", manifest)
    print(
        json.dumps(
            {
                "out": str(out),
                "pages": len(manifest["pages"]),
                "text_integrity": manifest["text_integrity"]["exact_normalized_match"],
                "glyph_coverage": manifest["glyph_coverage"],
                "ocr": rep["overall"] if rep else None,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    ok = (
        manifest["text_integrity"]["exact_normalized_match"]
        and manifest["text_integrity"]["exact_with_punctuation_match"]
        and not manifest["text_integrity"].get("out_of_page_bounds")
    )
    return 0 if ok else 2


def cmd_ocr(args: argparse.Namespace) -> int:
    from ocr_verify import verify_document

    rep = verify_document(Path(args.out_dir).resolve())
    print(json.dumps(rep["overall"], ensure_ascii=False, indent=2))
    return 0


def cmd_feedback(args: argparse.Namespace) -> int:
    from update_profile import apply_feedback

    result = apply_feedback(args.profile, args.issue, args.correction, args.param, args.delta, args.source)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    prof = profile_dir(args.profile)
    info = {
        "profile": str(prof),
        "exists": prof.exists(),
        "database_exists": (prof / "database.sqlite3").exists(),
        "has_calibration": (prof / "calibration.json").exists(),
        "has_feedback": (prof / "feedback.json").exists(),
    }
    if info["has_calibration"]:
        cal = read_json(prof / "calibration.json")
        info["measurement_status"] = cal.get("measurement_status")
        info["data_used"] = cal.get("data_used")
    if info["database_exists"]:
        info["database"] = read_json(prof / "database_summary.json", {})
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    from evaluate_v2 import run_evaluation

    result = run_evaluation(args.profile)
    s = result["summary"]
    print(json.dumps({"acceptance": s["acceptance"], "old": s["old_summary"]["categories"],
                      "new": s["new_summary"]["categories"], "long_text_audit": s["long_text_audit"]},
                     ensure_ascii=False, indent=2))
    return 0 if s["acceptance"]["passed"] else 2


def cmd_init(args: argparse.Namespace) -> int:
    from update_profile import init_feedback

    d = init_feedback(args.profile)
    print(json.dumps({"overrides": d["overrides"], "history_count": len(d["feedback_history"])}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="hwr", description="handwriting-replica: personal Chinese handwriting profile & generator")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="check runtime, fonts, profile")
    p.add_argument("--profile", default="peng")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("extract", help="extract ink alpha + projection line bands")
    p.add_argument("--profile", default="peng")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("segment", help="cut real multi-version glyphs from OCR/curated lines")
    p.add_argument("--profile", default="peng")
    p.add_argument("--clean", action="store_true")
    p.set_defaults(func=cmd_segment)

    p = sub.add_parser("features", help="self-check glyphs and measure handwriting calibration")
    p.add_argument("--profile", default="peng")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--force-verify", action="store_true")
    p.set_defaults(func=cmd_features)

    p = sub.add_parser("build", help="build the SQLite glyph/phrase/feedback index")
    p.add_argument("--profile", default="peng")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("bootstrap", help="run all five profile-building stages")
    p.add_argument("--profile", default="peng")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_bootstrap)

    p = sub.add_parser("generate", help="render text to PNG/PDF with optional OCR check")
    p.add_argument("--profile", default="peng")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--text")
    src.add_argument("--text-file")
    p.add_argument("--out", required=True)
    p.add_argument("--cursive", type=float, default=0.30)
    p.add_argument("--paper", choices=["plain", "ruled"], default="plain")
    p.add_argument("--page-mode", choices=["auto", "fixed"], default="auto")
    p.add_argument("--page-height", type=int, default=2300)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--indent-first", action="store_true")
    p.add_argument("--task-name")
    p.add_argument("--no-ocr", action="store_true")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("ocr-check", help="run OCR readability check on a generated output dir")
    p.add_argument("out_dir")
    p.set_defaults(func=cmd_ocr)

    p = sub.add_parser("feedback", help="append user feedback and optionally apply a bounded style delta")
    p.add_argument("--profile", default="peng")
    p.add_argument("--issue", required=True)
    p.add_argument("--correction", required=True)
    p.add_argument("--param", choices=[
        "cursive_delta", "stroke_gain", "char_scale_delta", "spacing_delta",
        "line_pitch_delta", "rotation_delta", "variation_delta",
    ])
    p.add_argument("--delta", type=float)
    p.add_argument("--source", default="user")
    p.set_defaults(func=cmd_feedback)

    p = sub.add_parser("init-feedback", help="initialise feedback history from the supplied design")
    p.add_argument("--profile", default="peng")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("status", help="show profile and calibration status")
    p.add_argument("--profile", default="peng")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("evaluate", help="build reports from the three actual test outputs")
    p.add_argument("--profile", default="peng")
    p.set_defaults(func=cmd_evaluate)
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    ensure_runtime()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
