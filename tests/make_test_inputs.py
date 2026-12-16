#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tests/make_test_inputs.py —— 现场造测试输入，不依赖任何外部素材。

产物（都写在 tests/ 下）：
    input_sample.docx        标题（h1/h2）+ 两段中文 + 2×2 表格
    input_with_image.docx    同上，另外插一张 8×8 的小图（验证 [skip] image）
    input_sample.md          标题 + 段落 + 列表 + 引用
    input_sample.txt         纯文本
"""
from __future__ import annotations

import io
import os
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(SKILL_DIR, "tests")

PARA_1 = (
    "手写风格排版练习：把一段文字变成看起来像手写稿的图片，关键不在字体本身，"
    "而在于每一笔的抖动、每一行的呼吸感，以及字形和纸面横线之间的对齐关系。"
    "如果字号大于行距，字就会压到下一行；如果页宽小于左边距加字号加右边距，"
    "整页就一个字也放不下。"
)
PARA_2 = (
    "这份样本用来验证提取脚本：段落要按原顺序保留，空行要保留，标题层级要能映射成井号前缀，"
    "表格要按行拼成用竖线分隔的文本。图片无法转写，跳过并提示即可。"
)

MD_TEXT = """# 手写排版说明

这是第一段中文。段落之间保留一个空行，渲染时 turn 成新的自然段。

## 一、参数优先级

1. presets/default.json 提供基线
2. 纸张 json 的线距与边距覆盖基线
3. --param-json 覆盖前两者
4. 显式 CLI 参数最后生效

> 引用块只是普通文本，手写稿里不需要特殊渲染。

## 二、注意

- 公式请先转成文字，图片会被跳过
- 表格按行拼成「列1 | 列2」
"""

TXT_TEXT = """纯文本输入测试。

第二段：中文与 ASCII 混排 abc 123，标点符号，。？！
第三段：换行符统一规范成 LF。
"""


def build_docx(path: str, with_image: bool = False) -> None:
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    doc.add_heading("第一章 手写排版测试", level=1)
    doc.add_heading("1.1 中文段落", level=2)
    doc.add_paragraph(PARA_1)
    doc.add_paragraph(PARA_2)
    doc.add_heading("1.2 二乘二表格", level=2)
    table = doc.add_table(rows=2, cols=2)
    table.style = "Table Grid"
    cells = [("参数", "含义"), ("line_spacing", "行距，单位像素"), ]
    for r, row in enumerate(cells):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    if with_image:
        from PIL import Image as PILImage
        buf = io.BytesIO()
        PILImage.new("RGB", (8, 8), (200, 30, 30)).save(buf, format="PNG")
        buf.seek(0)
        doc.add_paragraph("上面这张图会被跳过：")
        doc.add_picture(buf, width=Inches(1))
    doc.save(path)


def main() -> int:
    os.makedirs(TESTS_DIR, exist_ok=True)
    build_docx(os.path.join(TESTS_DIR, "input_sample.docx"))
    build_docx(os.path.join(TESTS_DIR, "input_with_image.docx"), with_image=True)
    with open(os.path.join(TESTS_DIR, "input_sample.md"), "w", encoding="utf-8", newline="\n") as fp:
        fp.write(MD_TEXT)
    with open(os.path.join(TESTS_DIR, "input_sample.txt"), "w", encoding="utf-8", newline="\n") as fp:
        fp.write(TXT_TEXT)
    # 长文本：用来验证多页 PNG 序列 + 多页 PDF 合成
    with open(os.path.join(TESTS_DIR, "input_long.md"), "w", encoding="utf-8", newline="\n") as fp:
        fp.write("\n\n".join([MD_TEXT.strip()] + [PARA_1 + PARA_2 for _ in range(9)]))

    for name in ("input_sample.docx", "input_with_image.docx",
                 "input_sample.md", "input_sample.txt", "input_long.md"):
        p = os.path.join(TESTS_DIR, name)
        print("[input] {:<26} {:>7} bytes".format(name, os.path.getsize(p)))
    return 0


if __name__ == "__main__":
    sys.exit(main())