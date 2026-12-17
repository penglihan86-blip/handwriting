#!/usr/bin/env python3
"""Incremental user-feedback updates for the handwriting profile."""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from common import profile_dir, read_json, utc_now, write_json

DESIGN_FEEDBACK = [
    ("生成笔画偏粗", "降低笔画宽度并参考原始墨迹", "stroke_gain=-0.06", "imported_from_conversation"),
    ("字间距过于均匀", "根据字形宽度和上下文调整间距", "spacing_delta=+0.015", "imported_from_conversation"),
    ("字迹过于工整", "增加自然字高差异和结构变化", "variation_delta=+0.20", "imported_from_conversation"),
    ("缺少行书感", "增加单字内部自然连笔", "cursive_delta=+0.10", "imported_from_conversation"),
    ("字与字之间的牵线过于刻意", "降低跨字连笔频率", "cursive_delta=-0.08", "imported_from_conversation"),
    ("相同文字重复度过高", "优先使用不同真实字形版本", "variation_delta=+0.10", "imported_from_conversation"),
    ("长篇生成存在漏字", "逐字校验原始文本与最终排版", "text_integrity=strict", "imported_from_conversation"),
]

DEFAULT_OVERRIDES = {
    "cursive_delta": 0.0,
    "stroke_gain": 0.0,
    "char_scale_delta": 0.0,
    "spacing_delta": 0.0,
    "line_pitch_delta": 0.0,
    "rotation_delta": 0.0,
    "variation_delta": 0.0,
}

PARAM_KEYS = list(DEFAULT_OVERRIDES.keys())


def init_feedback(profile: str = "peng", force: bool = False) -> dict[str, Any]:
    pdir = profile_dir(profile)
    path = pdir / "feedback.json"
    if path.exists() and not force:
        doc = read_json(path)
        doc.setdefault("overrides", dict(DEFAULT_OVERRIDES))
        return doc
    history = []
    for i, (issue, correction, action, source) in enumerate(DESIGN_FEEDBACK, 1):
        history.append(
            {
                "id": f"F{i:04d}",
                "created_at": utc_now(),
                "issue": issue,
                "correction": correction,
                "parameter": action,
                "delta": None,
                "source": source,
                "status": "recorded",
            }
        )
    doc = {
        "schema_version": 2,
        "profile_id": profile,
        "description": "Issued corrections from the prior design conversation; later user feedback is appended. Real samples are never modified by feedback.",
        "feedback_history": history,
        "overrides": dict(DEFAULT_OVERRIDES),
        "override_bounds": {
            "cursive_delta": [-0.3, 0.5],
            "stroke_gain": [-0.25, 0.35],
            "char_scale_delta": [-0.18, 0.30],
            "spacing_delta": [-0.03, 0.08],
            "line_pitch_delta": [-0.15, 0.30],
            "rotation_delta": [-0.6, 0.8],
            "variation_delta": [-0.4, 0.8],
        },
        "last_updated": utc_now(),
    }
    write_json(path, doc)
    return doc


def apply_feedback(
    profile: str,
    issue: str,
    correction: str,
    param: str | None = None,
    delta: float | None = None,
    source: str = "user",
) -> dict[str, Any]:
    pdir = profile_dir(profile)
    path = pdir / "feedback.json"
    doc = read_json(path) or init_feedback(profile)
    doc.setdefault("overrides", dict(DEFAULT_OVERRIDES))
    doc.setdefault("override_bounds", {})
    if param:
        if param not in PARAM_KEYS:
            raise ValueError(f"Unknown adjustment parameter: {param}. Allowed: {PARAM_KEYS}")
        if delta is None:
            raise ValueError("--delta is required with --param")
        bounds = doc["override_bounds"].get(param, [-10, 10])
        new_value = float(doc["overrides"].get(param, 0.0)) + float(delta)
        new_value = max(float(bounds[0]), min(float(bounds[1]), new_value))
        doc["overrides"][param] = round(new_value, 6)
    entry_id = f"F{len(doc['feedback_history']) + 1:04d}"
    entry = {
        "id": entry_id,
        "created_at": utc_now(),
        "issue": issue,
        "correction": correction,
        "parameter": param,
        "delta": delta,
        "source": source,
        "status": "applied_to_next_generation" if param else "recorded",
    }
    doc["feedback_history"].append(entry)
    doc["last_updated"] = utc_now()
    write_json(path, doc)
    with (pdir / "feedback_log.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # Mirror whole feedback state to the SQLite audit table when available.
    db = pdir / "database.sqlite3"
    if db.exists():
        con = sqlite3.connect(str(db))
        try:
            con.execute(
                "INSERT INTO feedback(created_at,issue,correction,parameter,delta,source) VALUES (?,?,?,?,?,?)",
                (entry["created_at"], issue, correction, param, delta, source),
            )
            con.commit()
        finally:
            con.close()
    return {"entry": entry, "overrides": doc["overrides"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record feedback and tune bounded style overrides.")
    ap.add_argument("--profile", default="peng")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--issue")
    ap.add_argument("--correction")
    ap.add_argument("--param", choices=PARAM_KEYS)
    ap.add_argument("--delta", type=float)
    ap.add_argument("--source", default="user")
    args = ap.parse_args(argv)
    if args.list:
        print(json.dumps(read_json(profile_dir(args.profile) / "feedback.json"), ensure_ascii=False, indent=2))
        return 0
    if args.reset:
        print(json.dumps(init_feedback(args.profile, force=True)["overrides"], ensure_ascii=False, indent=2))
        return 0
    if not args.issue or not args.correction:
        ap.error("--issue and --correction are required unless --list/--reset is used")
    result = apply_feedback(args.profile, args.issue, args.correction, args.param, args.delta, args.source)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
