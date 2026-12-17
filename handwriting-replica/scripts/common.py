#!/usr/bin/env python3
"""Shared, dependency-light helpers for handwriting-replica."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
PROFILES = ROOT / "profiles"
DEFAULT_PROFILE = "peng"
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def profile_dir(profile: str = DEFAULT_PROFILE) -> Path:
    return PROFILES / profile


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: str | os.PathLike[str], default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: str | os.PathLike[str], data: Any) -> None:
    """Write UTF-8 JSON atomically; creates parent directories."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_han(ch: str) -> bool:
    if len(ch) != 1:
        return False
    cp = ord(ch)
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0x20000 <= cp <= 0x2FA1F
        or 0xF900 <= cp <= 0xFAFF
    )


def is_punct(ch: str) -> bool:
    if ch.isspace():
        return False
    if is_han(ch):
        return False
    if ch.isalnum():
        return False
    # Latin punctuation, CJK punctuation and common symbols.
    return True


def is_content_char(ch: str) -> bool:
    """Characters that count as readable content (CJK, Latin, digits)."""
    return is_han(ch) or ch.isalnum()


def char_dir_name(ch: str) -> str:
    """Windows-safe, collision-free directory name, readable for CJK."""
    if is_han(ch):
        return ch
    if ch.isalnum() and ord(ch) < 128:
        return "u%04X" % ord(ch)
    return "U+%04X" % ord(ch)


def normalize_for_compare(text: str, *, keep_punct: bool = False) -> str:
    text = text.replace("\\", "\n").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u3000", " ")
    out = []
    for ch in text:
        if ch.isspace():
            continue
        if not keep_punct and not is_content_char(ch):
            continue
        # Treat full-width Latin/digits as their half-width counterparts.
        if "\uff01" <= ch <= "\uff5e":
            ch = chr(ord(ch) - 0xFEE0)
        out.append(ch)
    return "".join(out)


def text_chars(text: str) -> list[str]:
    """All non-whitespace characters in display order."""
    return [c for c in text if not c.isspace()]


def split_paragraphs(text: str) -> list[str]:
    """The supplied design uses a literal backslash as paragraph separator."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\n")
    return [re.sub(r"[ \t]+$", "", p.strip()) for p in text.split("\n") if p.strip()]


def ensure_runtime() -> None:
    """Re-exec under the bundled Python 3.12 runtime when necessary.

    System Python may be newer than the wheels used by onnxruntime/OpenCV.
    This wrapper keeps the public command simple on the provisioned machine.
    """
    if os.environ.get("HWR_REEXEC") == "1":
        return
    try:
        import cv2  # noqa: F401
        import rapidocr  # noqa: F401
        import reportlab  # noqa: F401
        return
    except Exception:
        pass
    if VENV_PYTHON.exists() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
        os.environ["HWR_REEXEC"] = "1"
        os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), str(Path(__file__).with_name("hwr.py")), *sys.argv[1:]])
    raise SystemExit(
        "handwriting-replica dependencies are missing. Run run.cmd doctor, "
        "or follow references/environment.md to create .venv and install requirements.txt."
    )


def safe_slug(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^\w\u3400-\u9fff-]+", "-", text, flags=re.UNICODE).strip("-")
    return (s or "untitled")[:maxlen]


def file_manifest(paths: Iterable[Path], base: Path) -> list[dict[str, Any]]:
    result = []
    for p in paths:
        if p.exists():
            result.append(
                {
                    "path": p.relative_to(base).as_posix(),
                    "bytes": p.stat().st_size,
                    "sha256": sha256_file(p),
                }
            )
    return result

