#!/usr/bin/env python3
"""Natural, pixel-budget text wrapping and pagination for generated glyphs."""
from __future__ import annotations

import math
import re
from typing import Any

CLOSING = set("，。；：、！？）》】”’…,.!?;:)）〕〉」』】")
OPENING = set("（《【“‘〔〈「『(")


def is_ascii_word_char(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch in "._-/%+#")


def make_cells(paragraphs: list[str]) -> list[dict[str, Any]]:
    """Flatten paragraphs while retaining original spaces and para boundaries."""
    cells: list[dict[str, Any]] = []
    for pi, para in enumerate(paragraphs):
        for ch in para:
            if ch.isspace():
                cells.append({"kind": "space", "text": " ", "para": pi})
            else:
                cells.append({"kind": "char", "ch": ch, "para": pi, "entry": None})
    return cells


def _units_for_line(cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group an ASCII word/digit run as one unbreakable unit; CJK is breakable."""
    units: list[dict[str, Any]] = []
    i = 0
    while i < len(cells):
        c = cells[i]
        if c["kind"] == "space":
            units.append({"type": "space", "cells": [c]})
            i += 1
        elif is_ascii_word_char(c["ch"]):
            j = i + 1
            while j < len(cells) and cells[j]["kind"] == "char" and is_ascii_word_char(cells[j]["ch"]):
                j += 1
            units.append({"type": "word", "cells": cells[i:j]})
            i = j
        else:
            units.append({"type": "char", "cells": [c]})
            i += 1
    return units


def _spacing_after(cell: dict[str, Any], spacing_px: float) -> float:
    if cell["kind"] == "space":
        return 0.0
    if cell["ch"] in CLOSING:
        return spacing_px * 0.45
    if cell["ch"] in OPENING:
        return spacing_px * 0.35
    return spacing_px


def _unit_width(unit: dict[str, Any], spacing_px: float) -> float:
    if unit["type"] == "space":
        return spacing_px * 1.1
    total = 0.0
    for k, cell in enumerate(unit["cells"]):
        total += float(cell["entry"]["width"])
        if k + 1 < len(unit["cells"]):
            total += spacing_px * (0.15 if cell["ch"] in CLOSING or cell["ch"] in OPENING else 0.8)
    return total


def layout_pages(
    cells: list[dict[str, Any]],
    *,
    page_width: int,
    page_height: int | None,
    left_margin: int,
    right_margin: int,
    top_margin: int,
    bottom_margin: int,
    base_h: float,
    line_pitch: float,
    spacing_px: float,
    indent_chars: float,
    indent_first_paragraph: bool = False,
) -> dict[str, Any]:
    """Wrap at pixel width, avoid leading closing punctuation, then paginate."""
    # Split cells into paragraphs (cells from the same paragraph are contiguous).
    paragraphs: list[list[dict[str, Any]]] = []
    for cell in cells:
        pi = cell["para"]
        while len(paragraphs) <= pi:
            paragraphs.append([])
        paragraphs[pi].append(cell)
    content_right = page_width - right_margin
    lines: list[dict[str, Any]] = []
    indent_px = float(indent_chars) * (48.0)  # overwritten by caller through base_w-like spacing
    # Caller stores the intended absolute indent in cells[0] metadata if present.
    if cells and "_indent_px" in cells[0]:
        indent_px = float(cells[0]["_indent_px"])
    for p_idx, pcells in enumerate(paragraphs):
        units = _units_for_line(pcells)
        line_units: list[dict[str, Any]] = []
        x = left_margin
        first_line = True
        indented = p_idx > 0 or indent_first_paragraph
        if indented:
            x += indent_px

        def finish_line() -> None:
            nonlocal line_units, x, first_line
            if not line_units:
                return
            placed = []
            cx = left_margin + (indent_px if first_line and indented else 0.0)
            for unit in line_units:
                if unit["type"] == "space":
                    continue
                for k, cell in enumerate(unit["cells"]):
                    w = float(cell["entry"]["width"])
                    placed.append(
                        {
                            "kind": "char",
                            "ch": cell["ch"],
                            "x": round(cx, 2),
                            "width": round(w, 2),
                            "height": float(cell["entry"]["height"]),
                            "entry": cell["entry"],
                        }
                    )
                    cx += w
                    if k + 1 < len(unit["cells"]):
                        cx += spacing_px * (0.15 if cell["ch"] in CLOSING or cell["ch"] in OPENING else 0.8)
                if unit["type"] in ("char", "word") and unit["cells"]:
                    cx += _spacing_after(unit["cells"][-1], spacing_px)
            lines.append({"paragraph": p_idx, "placed": placed, "x_end": round(cx, 2)})
            line_units = []
            x = left_margin
            first_line = False

        for unit in units:
            uw = _unit_width(unit, spacing_px)
            if unit["type"] == "space":
                if line_units:
                    line_units.append(unit)
                    x += uw
                continue
            # Leading closing punctuation is avoided in normal wrapping by hanging
            # a single closing mark just beyond the right edge where possible.
            over = x + uw > content_right
            hang_ok = (
                unit["type"] == "char"
                and len(unit["cells"]) == 1
                and unit["cells"][0]["ch"] in CLOSING
                and x + uw <= content_right + 0.72 * 48.0
            )
            if over and line_units and not hang_ok:
                finish_line()
                if indented:
                    x += indent_px
                if unit["type"] == "space":
                    continue
            # If even a single word is wider than the line, it still stays intact.
            line_units.append(unit)
            x += uw
        # Remove a trailing space from the line record.
        while line_units and line_units[-1]["type"] == "space":
            line_units.pop()
        finish_line()

    if page_height is None:
        n = max(1, len(lines))
        page_height = int(math.ceil(top_margin + (n - 1) * line_pitch + base_h + bottom_margin))
        lines_per_page = n
    else:
        usable = page_height - top_margin - bottom_margin - base_h
        lines_per_page = max(1, int(math.floor(usable / line_pitch)) + 1)
    pages = []
    for pi in range(0, max(1, len(lines)), lines_per_page):
        chunk = lines[pi : pi + lines_per_page]
        if not chunk:
            chunk = [{"paragraph": 0, "placed": [], "x_end": left_margin}]
        pages.append(
            {
                "page_index": len(pages) + 1,
                "width": int(page_width),
                "height": int(page_height),
                "lines": [
                    {
                        **ln,
                        "line_index_in_page": li,
                        "line_index_global": pi + li,
                        "top": round(top_margin + li * line_pitch, 2),
                        "baseline": round(top_margin + li * line_pitch + base_h, 2),
                    }
                    for li, ln in enumerate(chunk)
                ],
            }
        )
    return {
        "page_width": int(page_width),
        "page_height": int(page_height),
        "lines_per_page": int(lines_per_page),
        "n_lines": len(lines),
        "pages": pages,
        "right_margin": right_margin,
        "left_margin": left_margin,
        "top_margin": top_margin,
        "bottom_margin": bottom_margin,
    }

