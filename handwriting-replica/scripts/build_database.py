#!/usr/bin/env python3
"""Stage 4: build the traceable SQLite handwriting database."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

from common import profile_dir, read_json, utc_now, write_json


SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    id TEXT PRIMARY KEY, original_name TEXT, raw_path TEXT, sha256 TEXT,
    width INTEGER, height INTEGER, kind TEXT, otsu_v INTEGER,
    ink_rgb TEXT, line_pitch_px REAL
);
CREATE TABLE IF NOT EXISTS lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sample_id TEXT, line_index INTEGER,
    text_curated TEXT, ocr_score REAL, glyphs_kept INTEGER,
    domain TEXT, formula_line INTEGER,
    UNIQUE(sample_id, line_index)
);
CREATE TABLE IF NOT EXISTS glyphs (
    glyph_id TEXT PRIMARY KEY, ch TEXT, png TEXT, source_id TEXT,
    line_index INTEGER, seq_index INTEGER, width INTEGER, height INTEGER,
    ocr_confidence REAL, selfcheck_text TEXT, selfcheck_score REAL,
    accepted INTEGER, label_status TEXT, label_was_corrected INTEGER,
    features_json TEXT, domain TEXT, formula_line INTEGER, script_role TEXT
);
CREATE INDEX IF NOT EXISTS glyph_ch ON glyphs(ch);
CREATE INDEX IF NOT EXISTS glyph_accepted_ch ON glyphs(ch, accepted);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, issue TEXT,
    correction TEXT, parameter TEXT, delta REAL, source TEXT
);
CREATE VIEW IF NOT EXISTS math_glyphs AS
    SELECT * FROM glyphs WHERE domain='math';
CREATE VIEW IF NOT EXISTS prose_glyphs AS
    SELECT * FROM glyphs WHERE domain<>'math' OR domain IS NULL;
"""


def run_build(profile: str = "peng") -> dict[str, Any]:
    pdir = profile_dir(profile)
    pre = read_json(pdir / "processed" / "preprocess_summary.json")
    meta = read_json(pdir / "characters" / "metadata.json")
    cal = read_json(pdir / "calibration.json")
    feedback = read_json(pdir / "feedback.json", {"feedback_history": []})
    db_path = pdir / "database.sqlite3"
    con = sqlite3.connect(str(db_path))
    try:
        # Rebuild the derived index from metadata so source/config changes
        # invalidate old rows (raw originals and metadata stay untouched).
        con.executescript("DROP VIEW IF EXISTS math_glyphs; DROP VIEW IF EXISTS prose_glyphs; DROP TABLE IF EXISTS glyphs; DROP TABLE IF EXISTS lines; DROP TABLE IF EXISTS samples; DROP TABLE IF EXISTS meta; DROP TABLE IF EXISTS feedback;")
        con.executescript(SCHEMA)
        for s in pre["samples"]:
            con.execute(
                "INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    s["id"], s.get("original_name"), s["raw_path"], s["sha256"],
                    s["dimensions"][0], s["dimensions"][1], s.get("kind"), s["otsu_v"],
                    json.dumps(s["ink_rgb"], ensure_ascii=False), s.get("line_pitch_px"),
                ),
            )
        for l in meta.get("lines", []):
            if "text_curated" not in l:
                continue
            con.execute(
                "INSERT OR REPLACE INTO lines(sample_id,line_index,text_curated,ocr_score,glyphs_kept,domain,formula_line) VALUES (?,?,?,?,?,?,?)",
                (l["source"], int(l["line_index"]), l["text_curated"], float(l.get("ocr_score", 0)), int(l.get("glyphs_kept", 0)), l.get("domain"), int(bool(l.get("formula_line")))),
            )
        for v in meta["variants"]:
            con.execute(
                "INSERT OR REPLACE INTO glyphs(glyph_id,ch,png,source_id,line_index,seq_index,width,height,ocr_confidence,selfcheck_text,selfcheck_score,accepted,label_status,label_was_corrected,features_json,domain,formula_line,script_role) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    v["glyph_id"], v["ch"], v["png"], v["source_id"], v.get("line_index"),
                    v.get("seq_index"), v["width"], v["height"], v.get("ocr_confidence"),
                    v.get("selfcheck_text"), v.get("selfcheck_score"),
                    int(bool(v.get("accepted_for_reuse"))), v.get("label_status"),
                    int(bool(v.get("label_was_corrected"))), json.dumps(v.get("features", {}), ensure_ascii=False),
                    v.get("domain"), int(bool(v.get("formula_line"))), v.get("script_role"),
                ),
            )
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("profile_json", json.dumps(read_json(pdir / "profile.json"), ensure_ascii=False)))
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("calibration_json", json.dumps(cal, ensure_ascii=False)))
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("built_at", utc_now()))
        for e in feedback.get("feedback_history", []):
            con.execute(
                "INSERT INTO feedback(created_at,issue,correction,parameter,delta,source) VALUES (?,?,?,?,?,?)",
                (e.get("created_at"), e.get("issue"), e.get("correction"), e.get("parameter"), e.get("delta"), e.get("source")),
            )
        con.commit()
        n_glyphs = con.execute("SELECT count(*) FROM glyphs").fetchone()[0]
        n_acc = con.execute("SELECT count(*) FROM glyphs WHERE accepted=1").fetchone()[0]
        n_lines = con.execute("SELECT count(*) FROM lines").fetchone()[0]
        n_samples = con.execute("SELECT count(*) FROM samples").fetchone()[0]
    finally:
        con.close()
    summary = {
        "profile_id": profile,
        "database": "database.sqlite3",
        "generated_at": utc_now(),
        "tables": {"samples": n_samples, "lines": n_lines, "glyphs": n_glyphs, "glyphs_accepted": n_acc},
        "glyph_directories": sorted(p.name for p in (pdir / "characters").iterdir() if p.is_dir()),
        "bytes": db_path.stat().st_size,
    }
    write_json(pdir / "database_summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build SQLite index of the handwriting profile.")
    ap.add_argument("--profile", default="peng")
    args = ap.parse_args(argv)
    summary = run_build(args.profile)
    print(json.dumps(summary["tables"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
