#!/usr/bin/env python3
"""PNG page container -> single multi-page PDF export."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Iterable

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def build_pdf(pdf_path: Path, png_files: Iterable[Path], dpi: float = 150.0) -> Path:
    files = [Path(p) for p in png_files]
    if not files:
        raise ValueError("No page images supplied")
    with Image.open(files[0]) as im0:
        w, h = im0.size
    pw, ph = w * 72.0 / dpi, h * 72.0 / dpi
    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(pdf_path), pagesize=(pw, ph), pageCompression=1)
    c.setTitle("handwriting-replica generated handwriting")
    c.setAuthor("handwriting-replica")
    for p in files:
        with Image.open(p) as im:
            iw, ih = im.size
        # Each generated page is produced at the same pixel dimensions; future
        # callers with mixed pages are placed proportionally at the top.
        draw_h = ph * ih / h
        draw_w = pw * iw / w
        c.drawImage(ImageReader(str(p)), 0, ph - draw_h, width=draw_w, height=draw_h, preserveAspectRatio=True, mask=None)
        c.showPage()
    c.save()
    return pdf_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Combine generated handwriting PNG pages into a PDF.")
    ap.add_argument("--output", required=True)
    ap.add_argument("pages", nargs="+")
    args = ap.parse_args(argv)
    out = build_pdf(Path(args.output), [Path(p) for p in args.pages])
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
