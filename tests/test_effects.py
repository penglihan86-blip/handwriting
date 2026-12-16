"""Regression tests for the optional typography, camera effects and Agent entry point."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.handwriting_layout import (
    Page, Slot, Token, _take_line, draw_ink, glyph_group, insert_corrections, plan_pages, tokenize,
)
from scripts.handwriting_tool import HANDWRITING_TOOL, generate_handwriting_homework
from scripts.page_effects import _gutter, _multiply, require_opencv
from scripts.photo_capture import _lens_dof, arch_paper, photo_camera
from scripts.render_profiles import Effects

FONT = str(ROOT / "fonts" / "JasonHandwriting8.ttf")


class TypographyTests(unittest.TestCase):
    def test_notation_keeps_identifiers_and_tracks_deletion_groups(self):
        tokens = tokenize(r"H_2O x^{10}_i font_size \^x [del:错字] 新", True, True)
        self.assertEqual(tokens[:2], [Token("H", lower="2"), Token("O")])
        self.assertIn(Token("x", upper="10", lower="i"), tokens)
        self.assertIn("font_size ^x 错字 新", "".join(t.char for t in tokens))
        crossed_out = [t for t in tokens if t.deletion is not None]
        self.assertEqual("".join(t.char for t in crossed_out), "错字")
        self.assertEqual(crossed_out[0].deletion, crossed_out[1].deletion)

    def test_squeeze_fits_a_sentence_ending_inside_the_margin(self):
        tokens = [Token(char) for char in "甲乙丙丁。"]

        def width(token, squeezed):
            return 25 if token.char == "。" else 42.5 if squeezed else 50

        row, next_index = _take_line(tokens, 0, 0, 250, 10, width, frozenset("。"), True)
        self.assertEqual(next_index, len(tokens))
        self.assertEqual([slot.token.char for slot in row if slot.squeezed], ["丙", "丁"])
        self.assertAlmostEqual(row[-1].x - row[-2].x - row[-2].width, 6)
        self.assertLessEqual(row[-1].x + row[-1].width, 250)
        _, next_index = _take_line(tokens, 0, 0, 250, 10, width, frozenset("。"), False)
        self.assertLess(next_index, len(tokens))

    def test_script_scale_and_baseline(self):
        glyphs, _ = glyph_group(Token("x", upper="2", lower="i"), 50, FONT, {})
        self.assertEqual([g.size for g in glyphs], [50, 30, 30])
        self.assertAlmostEqual(glyphs[1].y - glyphs[0].y, -17.5)
        self.assertAlmostEqual(glyphs[2].y - glyphs[0].y, 17.5)

    def test_automatic_correction_reserves_space_and_preserves_the_original_ink(self):
        tokens = tokenize("温度 H_2O [del:错]新", True, True)
        corrected = insert_corrections(tokens, 1, 42)
        self.assertEqual([token.char for token in corrected], [token.char for token in tokens])
        self.assertTrue(all(1 <= len(token.typo) <= 2 and token.char not in token.typo
                            for token in corrected[:2]))
        self.assertFalse(next(t for t in corrected if t.char == "H").typo)
        self.assertFalse(next(t for t in corrected if t.deletion is not None).typo)

        params = json.loads((ROOT / "presets" / "default.json").read_text(encoding="utf-8"))
        params.update(left_margin=24, right_margin=24, top_margin=20, bottom_margin=20)
        for key in params:
            if key.endswith("_sigma"):
                params[key] = 0
        token = corrected[0]
        plain = Token(token.char)
        glyphs, width = glyph_group(token, 56, FONT, {}, 2)
        original, original_width = glyph_group(plain, 56, FONT, {}, 2)
        advance = glyphs[0].x - original[0].x
        self.assertGreater(width, original_width)
        self.assertTrue(all(g.x < glyphs[0].x for g in glyphs[1:]))

        geometry = {"grid_layout": False, "end_chars": "。"}
        effects = Effects(scratch_rate=1)
        before = Page("", (420, 220), params, ((Slot(plain, 24 + advance, original_width, False),),),
                      104, 42, 0, 0, 0)
        after = Page("", (420, 220), params, ((Slot(token, 24, width, False),),),
                     104, 42, 0, 0, 0)
        original_ink, _ = draw_ink(before, FONT, {}, geometry, effects)
        corrected_ink, stats = draw_ink(after, FONT, {}, geometry, effects)
        left = original_ink.getbbox()[0]
        self.assertEqual(corrected_ink.crop((left, 0, 420, 220)).tobytes(),
                         original_ink.crop((left, 0, 420, 220)).tobytes())
        self.assertTrue(corrected_ink.crop((0, 0, left, 220)).getbbox())
        self.assertEqual(stats["scratches"], 1)
        self.assertEqual(stats["inserted_typo_glyphs"], len(token.typo))

        narrow = {"img": "", "size": (118, 220), "params": params, "meta": {}}
        page = next(plan_pages([token], [narrow], FONT, {}, geometry, effects, 42))
        self.assertEqual(page.rows[0][0].token, plain)


class EffectPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            require_opencv()
        except ImportError as exc:
            raise unittest.SkipTest("需要 requirements-effects.txt 才能测试拍摄效果") from exc
        test_dir = (ROOT / "out").resolve()
        if not test_dir.is_relative_to(ROOT):
            raise RuntimeError("测试输出目录必须在工作区内")
        test_dir.mkdir(exist_ok=True)
        work = tempfile.TemporaryDirectory(prefix="effects-test-", dir=test_dir)
        cls.addClassCleanup(work.cleanup)
        cls.work = Path(work.name)
        cls.paper = cls.work / "paper.json"
        Image.new("RGB", (480, 420), (249, 247, 237)).save(cls.paper.with_suffix(".png"))
        cls.paper.write_text(json.dumps({
            "style": "blank", "font_size": 32, "line_spacing": 43, "word_spacing": 2,
            "left_margin": 48, "right_margin": 48, "top_margin": 40, "bottom_margin": 38,
        }), encoding="utf-8")

    def render(self, name, text, preset, *options):
        out = self.work / name
        proc = subprocess.run([
            sys.executable, "-B", str(ROOT / "scripts" / "render.py"),
            f"--text={text}", "--paper", str(self.paper), "--preset", preset,
            "--seed", "13", "--out", str(out), *options,
        ], env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True,
            encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return out, json.loads((out / "render_summary.json").read_text(encoding="utf-8"))

    def test_continuity_camera_and_worker_determinism(self):
        text = "笔记连续书写。相邻页面光照角度不同。\n" * 10
        pdf = self.work / "multi.pdf"
        out, one = self.render("serial", text, "normal_homework", "--pdf", str(pdf))
        _, parallel = self.render("parallel", text, "normal_homework", "--jobs", "2")
        self.assertGreater(len(one["pages"]), 1)
        self.assertEqual(one["pages"], parallel["pages"])
        from pypdf import PdfReader
        with pdf.open("rb") as file:
            self.assertEqual(len(PdfReader(file).pages), len(one["pages"]))
        first, second = one["pages"][:2]
        self.assertAlmostEqual(first["fatigue_end"], second["fatigue_start"])
        self.assertGreater(second["fatigue_end"], second["fatigue_start"])
        self.assertNotEqual(first["page_seed"], second["page_seed"])
        self.assertNotEqual(first["baseline_phase"], second["baseline_phase"])
        self.assertNotEqual(first["camera"]["corners"], second["camera"]["corners"])
        self.assertNotEqual(first["camera"]["light_angle_deg"], second["camera"]["light_angle_deg"])
        self.assertEqual(first["camera"]["lighting"], "natural")
        self.assertEqual(first["camera"]["version"], 2)
        self.assertEqual(second["bleed_source"], "previous_page")
        self.assertTrue(all(0.04 <= page["bleed_opacity"] <= 0.06 for page in one["pages"]))
        with Image.open(out / first["name"]) as a, Image.open(out / second["name"]) as b:
            self.assertNotEqual(a.crop((110, 25, 270, 45)).tobytes(), b.crop((110, 25, 270, 45)).tobytes())

    def test_scanner_removes_black_borders_and_allows_cli_overrides(self):
        overrides = self.work / "overrides.json"
        overrides.write_text(json.dumps({"font_size": 27, "fatigue_start": 0.4,
                                         "scratch_markup": True}), encoding="utf-8")
        out, summary = self.render("scan", "测试工整扫描稿 H_2O", "careful_student",
                                   "--param-json", str(overrides), "--font-size", "29",
                                   "--fatigue-start", "0.2", "--no-scratch-markup")
        self.assertEqual(summary["params"]["font_size"], 29)
        self.assertEqual(summary["param_origin"]["font_size"], "cli")
        self.assertEqual(summary["pages"][0]["fatigue_start"], 0.2)
        self.assertFalse(summary["effects"]["scratch_markup"])
        self.assertEqual(summary["pages"][0]["scratches"], 0)
        with Image.open(out / "page_001.png") as image:
            self.assertEqual(image.size, (480, 420))
            for x, y in ((0, 0), (479, 0), (0, 419), (479, 419)):
                self.assertGreater(min(image.getpixel((x, y))), 225)

    def test_rush_marks_text_and_accepts_page_recovery(self):
        _, summary = self.render("rush", "[del:错误内容] 更正。\n" + "新" * 150,
                                 "rush_ddl", "--fatigue-page-recovery", "0.2",
                                 "--no-bleed-through")
        pages = summary["pages"]
        self.assertEqual(pages[0]["marked_deletions"], 1)
        self.assertGreater(sum(page["ligatures"] for page in pages), 0)
        self.assertEqual(summary["effects"]["scratch_rate"], 0.015)
        self.assertEqual(pages[0]["camera"]["lighting"], "lamp")
        self.assertAlmostEqual(pages[1]["fatigue_start"], 0.8 * pages[0]["fatigue_end"])
        self.assertNotIn("bleed_opacity", pages[0])

    def test_tool_returns_output_paths(self):
        out = self.work / "agent"
        result = generate_handwriting_homework(
            "记录 H_2O 和 [del:旧值] 新值。", str(out), paper=str(self.paper), seed=42,
            capture_style="plain")
        self.assertEqual(HANDWRITING_TOOL["parameters"]["required"], ["text", "out"])
        self.assertEqual(result["seed"], 42)
        self.assertEqual(result["pages"], [str(out / "page_001.png")])
        self.assertTrue(Path(result["pages"][0]).is_file())
        self.assertTrue(Path(result["summary"]).is_file())

    def test_multiply_preserves_channel_order_and_gutter_is_local(self):
        import cv2
        import numpy as np

        paper = np.full((3, 4, 3), (220, 230, 240), dtype=np.float32)
        alpha = np.full((3, 4), 0.92, dtype=np.float32)
        _multiply(paper, alpha, (35, 25, 20), np)
        expected = np.float32([220, 230, 240]) * (0.08 + 0.92 * np.float32([35, 25, 20]) / 255)
        np.testing.assert_allclose(paper[0, 0], expected, rtol=1e-6)
        page = np.full((120, 200, 3), 250, dtype=np.float32)
        _gutter(page, "right", cv2, np)
        np.testing.assert_array_equal(page[:, :-12], 250)
        self.assertLess(page[60, -1, 0], 200)

    def test_photo_roll_framing_and_cylindrical_ruling(self):
        import cv2
        import numpy as np

        size = (480, 680)
        ink = (70, 110, 410, 530)
        for seed in range(12):
            camera = photo_camera(size, ink, random.Random(seed), cv2, np)
            self.assertTrue(1.8 <= abs(camera["rotation_deg"]) <= 3.8)
            self.assertTrue(0.03 <= camera["perspective_offset"] <= 0.06)
            self.assertEqual(len(camera["clipped_edges"]), 2)
            w, h = size
            points = np.float32(camera["corners"]) * np.float32([w - 1, h - 1])
            page_mask = np.zeros((h, w), dtype=np.uint8)
            cv2.fillConvexPoly(page_mask, points.round().astype(np.int32), 1)
            self.assertTrue(0.85 < page_mask.mean() < 0.99)
        ruling = np.full((h, w), 255, dtype=np.uint8)
        ruling[250:253, :] = 0
        bent = arch_paper(ruling, camera, cv2, np)
        self.assertGreater(bent[:, 0].argmin() - bent[:, w // 2].argmin(), 8)
        self.assertEqual(bent[:, 0].argmin(), bent[:, -1].argmin())

    def test_daylight_white_balance_shaped_shadow_and_edge_only_defocus(self):
        import cv2
        import numpy as np

        out, summary = self.render("natural", "自然光", "normal_homework", "--no-bleed-through")
        with Image.open(out / "page_001.png") as photo:
            image = np.asarray(photo)
        white = np.median(image[26:52, 110:365], axis=(0, 1))
        self.assertTrue(230 < white[0] <= 245)
        self.assertGreaterEqual(white[2], white[0] + 2)
        lower = image[270:395, 75:405, 1]
        self.assertGreater(((lower > 150) & (lower < 205)).mean(), 0.05)
        self.assertTrue(0.72 <= summary["pages"][0]["camera"]["shadow_transmittance"] <= 0.80)

        impulse = np.zeros((180, 200, 3), dtype=np.float32)
        impulse[90, 100] = impulse[5, 5] = 255
        _lens_dof(impulse, cv2, np)
        np.testing.assert_array_equal(impulse[90, 100], 255)
        self.assertTrue(np.all(impulse[5, 5] < 240))


if __name__ == "__main__":
    unittest.main()
