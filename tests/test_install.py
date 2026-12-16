"""安装器覆盖、回滚与发布清单的回归验证。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import install
from scripts.release_files import release_files


class InstallationTests(unittest.TestCase):
    def setUp(self):
        output = ROOT / "out"
        output.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="install-test-", dir=output)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.stage = self.root / "stage"
        self.source.mkdir()
        self.target.mkdir()
        self.stage.mkdir()
        self.files = [Path("SKILL.md"), Path("install.py")]
        for path in self.files:
            (self.source / path).write_text("name: handwriting\nnew", encoding="utf-8")
            (self.target / path).write_text("name: handwriting\nold", encoding="utf-8")
        source_patch = patch.object(install, "SRC", self.source)
        source_patch.start()
        self.addCleanup(source_patch.stop)

    def test_upgrade_preserves_local_files(self):
        private_font = self.target / "fonts/local/private.ttf"
        private_font.parent.mkdir(parents=True)
        private_font.write_bytes(b"local font")
        venv = self.target / ".venv"
        venv.mkdir()
        (venv / "pyvenv.cfg").write_bytes(b"existing")
        install._copy_payload(self.target, self.files, self.stage)
        self.assertIn("new", (self.target / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(private_font.read_bytes(), b"local font")
        self.assertEqual((venv / "pyvenv.cfg").read_bytes(), b"existing")

    def test_source_and_ancestor_rejected(self):
        for target in (self.source, self.root):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "源码"):
                install._validate_target(target, self.files, True)

    def test_failed_update_restores_files(self):
        replace = os.replace

        def replace_with_failure(source, destination):
            if source.parent.name == "incoming" and source.name == "install.py":
                raise PermissionError("simulate locked destination")
            replace(source, destination)

        with patch.object(install.os, "replace", side_effect=replace_with_failure):
            with self.assertRaises(PermissionError):
                install._copy_payload(self.target, self.files, self.stage)
        for path in self.files:
            self.assertIn("old", (self.target / path).read_text(encoding="utf-8"))

    def test_release_only_includes_distributable_font_files(self):
        files = release_files(ROOT)
        fonts = {p.name for p in files if p.suffix == ".ttf"}
        self.assertEqual(fonts, {"ChillZhuo.ttf", "JasonHandwriting8.ttf", "JasonHandwriting9.ttf",
                                 "LXGWWenKai-Regular.ttf", "Yozai-Regular.ttf"})
        self.assertFalse(any("local" in p.parts or "out" in p.parts for p in files))
        self.assertIn(Path("scripts/photo_capture.py"), files)


if __name__ == "__main__":
    unittest.main()
