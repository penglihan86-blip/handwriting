#!/usr/bin/env python3
"""check_links.py —— 扫全仓库 markdown 的相对链接，确认都指得到。

拆成 references/ 之后最容易出的问题：写了一堆 `[…](…)`，改目录就断链，读者点进去 404。
这个脚本扫：

  · 行内链接 `[text](target)` 与图片 `![alt](path)`
  · 反引号里的裸路径（`references/xxx.md`、`scripts/xxx.py`）—— 只校验带扩展名的

检查 Markdown 标题锚点。跳过外部链接。

用法：
    python tests/check_links.py            # 只报错
    python tests/check_links.py --all      # 连通过的也列
    python tests/check_links.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
CODE_PATH = re.compile(r"`([\w./\\-]+\.(?:md|py|json|txt|ttf|png))`")
INLINE_CODE = re.compile(r"(`+).*?\1")
SKIP_PREFIX = ("http://", "https://", "mailto:", "ftp://")
# 这些不是仓库内路径：两个文件合写的简写、正则片段、占位名、
# 运行产物（out/ page_*.png render_summary.json）、第三方包内路径、外部文件
FAKE = ("/.", "[", "]", "\\", "客户", "背景", "你的", "某",
        "out/", "page_", "render_summary", "verify_log.txt", "AGENTS.md", "dist-info", "handright/")


def _looks_fake(target: str) -> bool:
    if any(tok in target for tok in FAKE):
        return True
    # a4_lined.json/.png 这类「两个扩展名并列」的简写
    if target.count(".") >= 2 and "/." in target:
        return True
    return False


def _basename_index() -> dict[str, list[Path]]:
    idx: dict[str, list[Path]] = {}
    for path in _source_files():
        idx.setdefault(path.name, []).append(path)
    return idx


BARE = None


def _source_files():
    excluded = {"__pycache__", "out", "output", "local"}
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [name for name in dirs
                   if not name.startswith((".", "out_")) and name not in excluded]
        yield from (Path(folder) / name for name in files)


def _markdown_lines(text: str):
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if match and not fence:
            fence = match[1]
            continue
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip():
                fence = ""
            continue
        yield number, line


def _anchors(path: Path) -> set[str]:
    if path.suffix.lower() != ".md":
        return set()
    used = set()
    for _, line in _markdown_lines(path.read_text(encoding="utf-8", errors="replace")):
        match = re.match(r"^ {0,3}#{1,6}\s+(.+?)(?:\s+#+)?$", line)
        if match is None:
            continue
        base = re.sub(r"[^\w\- ]", "", match[1].strip().lower()).replace(" ", "-")
        slug = base
        index = 0
        while slug in used:
            index += 1
            slug = f"{base}-{index}"
        used.add(slug)
    return used


def check_file(p: Path) -> list[dict]:
    text = p.read_text(encoding="utf-8", errors="replace")
    found = []
    for number, line in _markdown_lines(text):
        for match in LINK.finditer(INLINE_CODE.sub("", line)):
            target = match[1].strip()
            if target and not target.startswith(SKIP_PREFIX):
                found.append({"page": p.relative_to(ROOT).as_posix(), "kind": "link",
                              "target": target, "line": number})
    for m in CODE_PATH.finditer(text):
        target = m.group(1).strip().replace("\\", "/")
        if target.startswith(SKIP_PREFIX) or "/" not in target and "." not in target:
            continue
        found.append({"page": p.relative_to(ROOT).as_posix(), "kind": "code-path",
                      "target": target, "line": text[:m.start()].count("\n") + 1})

    for item in found:
        if item["kind"] == "link":
            target, _, fragment = item["target"].partition("#")
            path = (p.parent / unquote(target)).resolve() if target else p
            ok = path.exists() and (not fragment or unquote(fragment) in _anchors(path))
            item["status"] = "OK" if ok else "BROKEN"
            continue
        if _looks_fake(item["target"]):
            item["status"] = "SKIP(fake)"
            continue
        cand = (p.parent / item["target"]).resolve()
        if cand.exists():
            item["status"] = "OK"
            continue
        # 退一步：按仓库根解析（有些文档写的是仓库相对路径）
        alt = (ROOT / item["target"]).resolve()
        if alt.exists():
            item["status"] = "OK(root-relative)"
            item["resolved"] = str(alt.relative_to(ROOT)).replace("\\", "/")
            continue
        # 再退一步：裸文件名（文档里常写 `render.py` 指 scripts/render.py）
        if "/" not in item["target"]:
            hits = BARE.get(item["target"]) if BARE is not None else None
            if hits:
                item["status"] = "OK(bare-name)"
                item["resolved"] = str(hits[0].relative_to(ROOT)).replace("\\", "/")
                continue
        item["status"] = "BROKEN"
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description="markdown 相对链接检查")
    ap.add_argument("--all", action="store_true", help="列出全部，不只错误")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    rows = []
    global BARE
    BARE = _basename_index()
    markdown = sorted(path for path in _source_files() if path.suffix.lower() == ".md")
    for p in markdown:
        rows.extend(check_file(p))

    broken = [r for r in rows if r["status"] == "BROKEN"]
    report = {
        "ok": not broken,
        "files": len(markdown),
        "checked": len(rows),
        "broken": len(broken),
        "details": broken if not args.all else rows,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    print("== markdown 链接检查 ==")
    print("  扫描 {f} 个 md，{c} 条引用，断链 {b}".format(
        f=report["files"], c=report["checked"], b=report["broken"]))
    if args.all:
        for r in rows:
            print("  {s:<16} {p}:{l}  {t}".format(
                s=r["status"], p=r["page"], l=r["line"], t=r["target"]))
    else:
        for r in broken:
            print("  BROKEN  {p}:{l}  {t}  [{k}]".format(
                p=r["page"], l=r["line"], t=r["target"], k=r["kind"]))
    print("  结论：" + ("全部可达" if report["ok"] else "有断链，见上"))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
