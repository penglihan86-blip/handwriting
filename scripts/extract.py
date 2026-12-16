#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""extract.py —— 任意文档 → 结构化文本（保留段落 / 空行 / 标题层级）。

支持：
  .docx  python-docx，按正文顺序取段落与表格；标题样式映射成 ``#`` 前缀（可关）
  .pdf   pypdf 逐页 extract_text()，页与页之间插空行；图片型 PDF 走降级提示
  .md/.txt  原样读入，只规范化换行（CRLF / CR -> LF）

输出：
  --out text（默认）纯文本到 stdout
  --out json      {"source": ..., "pages": [{"index": 0, "text": "..."}]}
统计信息打印到 stderr，可直接管道给 render.py 用 stdin。

命令行：
    python scripts/extract.py tests/input_sample.docx
    python scripts/extract.py tests/input_sample.docx --out json -o tests/sample.json
    python scripts/extract.py tests/image_only.pdf
"""
from __future__ import annotations

import sys as _sys

try:  # Windows 控制台/管道统一走 UTF-8，避免中文统计输出乱码
    _sys.stdout.reconfigure(encoding="utf-8")
    _sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field

WARN_NO_TEXT = "[warn] 无可提取文本（可能是扫描件，需 OCR）"
SKIP_IMAGE = "[skip] image"

TEXT_EXTS = {".md", ".markdown", ".txt", ".text", ".rst", ".csv", ".log"}
ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "utf-16", "latin-1")

HEADING_STYLE_RE = re.compile(r"^(?:heading|标题|標題)\s*([1-9])$", re.IGNORECASE)
TITLE_STYLES = {"title", "标题", "標題", "subtitle", "副标题"}


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass
class Page:
    index: int
    text: str


@dataclass
class Extracted:
    source: str
    kind: str                    # docx / pdf / text
    pages: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def text(self) -> str:
        """整篇文本：页与页之间插空行。"""
        parts = [p.text for p in self.pages]
        return "\n\n".join(parts)

    def stats(self) -> dict:
        full = self.text
        paragraphs = [ln for ln in full.split("\n") if ln.strip()]
        return {
            "chars": len(full),
            "chars_nonspace": len(re.sub(r"\s", "", full)),
            "paragraphs": len(paragraphs),
            "pages": len(self.pages),
        }


# --------------------------------------------------------------------------- #
# 通用文本处理
# --------------------------------------------------------------------------- #
def normalize_newlines(text: str) -> str:
    """CRLF / CR -> LF，去 BOM，压掉多余的空行（最多保留一个空行）。"""
    text = text.replace("\ufeff", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def read_text_file(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- #
# docx
# --------------------------------------------------------------------------- #
def _heading_level(style_name: str) -> int:
    """标题样式名 -> 层级（0 表示不是标题）。兼容英文 / 中文样式名。"""
    if not style_name:
        return 0
    name = style_name.strip()
    m = HEADING_STYLE_RE.match(name)
    if m:
        return int(m.group(1))
    if name.lower() in TITLE_STYLES or name in TITLE_STYLES:
        return 1
    return 0


def extract_docx(path: str, heading_marks: bool = True) -> Extracted:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(path)
    body = document.element.body
    drawing_tags = {qn("w:drawing"), qn("w:pict")}
    extracted = Extracted(source=path, kind="docx")

    lines = []
    for child in body.iterchildren():
        tag = child.tag
        if tag == qn("w:p"):
            para = Paragraph(child, document)
            n_images = sum(1 for sub in child.iter() if sub.tag in drawing_tags)
            if n_images:
                for _ in range(n_images):
                    extracted.notes.append(SKIP_IMAGE)
                    print(SKIP_IMAGE, file=sys.stderr)
            text = para.text.strip()
            level = _heading_level(para.style.name if para.style is not None else "")
            if not text:
                lines.append("")
                continue
            if level and heading_marks:
                lines.append("{} {}".format("#" * min(level, 6), text))
            else:
                lines.append(text)
        elif tag == qn("w:tbl"):
            table = Table(child, document)
            for row in table.rows:
                cells = [(c.text or "").strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))

    text = normalize_newlines("\n".join(lines)).strip("\n")
    extracted.pages.append(Page(index=0, text=text))
    if not text.strip():
        extracted.notes.append(WARN_NO_TEXT)
        print(WARN_NO_TEXT, file=sys.stderr)
    return extracted


# --------------------------------------------------------------------------- #
# pdf
# --------------------------------------------------------------------------- #
def extract_pdf(path: str) -> Extracted:
    from pypdf import PdfReader

    reader = PdfReader(path)
    extracted = Extracted(source=path, kind="pdf")
    for i, page in enumerate(reader.pages):
        try:
            raw = page.extract_text() or ""
        except Exception as exc:                      # 破损页 / 加密页
            extracted.notes.append("[warn] 第 {} 页提取失败：{}".format(i + 1, exc))
            print(extracted.notes[-1], file=sys.stderr)
            raw = ""
        extracted.pages.append(Page(index=i, text=normalize_newlines(raw).strip("\n")))

    if not extracted.text.strip():
        extracted.notes.append(WARN_NO_TEXT)
        print(WARN_NO_TEXT, file=sys.stderr)
    return extracted


# --------------------------------------------------------------------------- #
# txt / md / 其它
# --------------------------------------------------------------------------- #
def extract_text(path: str) -> Extracted:
    extracted = Extracted(source=path, kind="text")
    text = normalize_newlines(read_text_file(path))
    extracted.pages.append(Page(index=0, text=text.strip("\n")))
    if not text.strip():
        extracted.notes.append(WARN_NO_TEXT)
        print(WARN_NO_TEXT, file=sys.stderr)
    return extracted


def extract(path: str, heading_marks: bool = True) -> Extracted:
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    if ext == ".docx":
        return extract_docx(path, heading_marks=heading_marks)
    if ext == ".pdf":
        return extract_pdf(path)
    if ext == ".doc":
        raise ValueError(".doc（Word 97-2003）请先另存为 .docx，再用本脚本提取")
    if ext in TEXT_EXTS or ext == "":
        return extract_text(path)
    print("[warn] 未知扩展名 {}，按纯文本处理".format(ext), file=sys.stderr)
    return extract_text(path)


def to_json(extracted: Extracted) -> dict:
    return {
        "source": extracted.source,
        "pages": [{"index": p.index, "text": p.text} for p in extracted.pages],
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="docx/pdf/md/txt -> 结构化文本")
    ap.add_argument("input", help="输入文件")
    ap.add_argument("--out", choices=("text", "json"), default="text", help="输出格式（默认 text）")
    ap.add_argument("--json", action="store_true", help="等价于 --out json")
    ap.add_argument("-o", "--output", default=None, help="写文件（默认 stdout）")
    ap.add_argument("--no-heading-marks", action="store_true", help="docx 标题不加 # 前缀")
    ap.add_argument("--strict-empty", action="store_true", help="提取不到文本时 exit 4")
    args = ap.parse_args(argv)

    try:
        extracted = extract(args.input, heading_marks=not args.no_heading_marks)
    except FileNotFoundError:
        print("[error] 输入文件不存在：{}".format(args.input), file=sys.stderr)
        return 3
    except ValueError as exc:
        print("[error] {}".format(exc), file=sys.stderr)
        return 3

    fmt = "json" if args.json else args.out
    if fmt == "json":
        payload = json.dumps(to_json(extracted), ensure_ascii=False, indent=2)
    else:
        payload = extracted.text

    if args.output:
        out_dir = os.path.dirname(os.path.abspath(args.output))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.output, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(payload)
        if not payload.endswith("\n"):
            with open(args.output, "a", encoding="utf-8", newline="\n") as fp:
                fp.write("\n")
        print("[extract] 已写入 {}".format(args.output), file=sys.stderr)
    else:
        print(payload)

    st = extracted.stats()
    print("[extract] {} kind={} 字符数={} 段落数={} 页数={}".format(
        os.path.basename(args.input), extracted.kind,
        st["chars"], st["paragraphs"], st["pages"]), file=sys.stderr)

    if args.strict_empty and st["chars_nonspace"] == 0:
        print("[error] --strict-empty：没有提取到任何文字", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())