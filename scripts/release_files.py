"""安装和发布包共用的文件清单。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "fonts/fonts.manifest.json"
FILES = (
    ".gitattributes", ".gitignore", "DEPLOY.md", "LICENSE", "README.md", "docs/preview.png",
    "SKILL.md", "THIRD_PARTY_NOTICES.md", "install.py",
    "requirements.txt", "requirements.lock.txt", "requirements-effects.txt",
    MANIFEST, "fonts/README.md", "fonts/OPTIONAL-FONTS.md",
    "fonts/samples/liguofu.png", "fonts/samples/qingye-handwriting.png",
    "fonts/samples/yiqi-handwriting.png", "fonts/samples/yunyan.png",
    "presets/default.json", "presets/profiles.json",
    "scripts/doctor.py", "scripts/extract.py", "scripts/fetch_fonts.py",
    "scripts/handwriting_layout.py", "scripts/handwriting_tool.py", "scripts/make_papers.py",
    "scripts/page_effects.py", "scripts/photo_capture.py", "scripts/release_files.py",
    "scripts/render.py", "scripts/render_profiles.py",
    "references/effects.md", "references/fonts.md", "references/paper.md",
    "references/params.md", "references/troubleshooting.md",
    "references/writing-math.md", "references/writing-text.md",
    "evals/README.md", "evals/tasks.json", "evals/font_matrix.py", "evals/run_evals.py",
    "tests/check_alignment.py", "tests/check_links.py", "tests/make_contact_sheet.py",
    "tests/make_test_inputs.py", "tests/test_effects.py", "tests/test_install.py", "tests/verify_all.py",
)


def is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def local_path(root: Path, relative: Path) -> Path:
    """不跟随清单中的链接或 Windows 重解析点。"""
    path = root
    for part in relative.parts:
        path = path / part
        if is_link(path):
            raise ValueError(f"路径经过链接：{path}")
    return path


def release_files(root: Path) -> list[Path]:
    files = {Path(name) for name in FILES}
    for style in ("lined", "grid", "blank"):
        files.update(Path(f"papers/a4_{style}.{suffix}") for suffix in ("png", "json"))

    manifest = json.loads(local_path(root, Path(MANIFEST)).read_text(encoding="utf-8"))
    for entry in manifest["fonts"]:
        if entry.get("redistributable") is not True or entry.get("bundled") is False:
            continue
        font = Path(entry["file"])
        licenses = [Path(name) for name in entry["license_files"]]
        if (font.parent != Path("fonts") or font.suffix.lower() not in (".ttf", ".otf", ".ttc")
                or not licenses or any(path.parent != Path("fonts/licenses") for path in licenses)):
            raise ValueError(f"字体清单路径或许可不完整：{font}")
        with local_path(root, font).open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != entry["sha256"].lower():
            raise ValueError(f"随包字体哈希与清单不符：{font}")
        files.update([font, *licenses])

    for relative in files:
        if not local_path(root, relative).is_file():
            raise FileNotFoundError(f"缺少发布文件：{relative}")
    return sorted(files)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 GitHub 发布 ZIP")
    parser.add_argument("--out", type=Path, default=ROOT / "out" / "handwriting-skill-github.zip")
    args = parser.parse_args()
    try:
        files = release_files(ROOT)
        target = args.out.resolve()
        if target.suffix.lower() != ".zip":
            raise ValueError("--out 必须指向 .zip 文件")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".release-", dir=target.parent) as temporary:
            archive = Path(temporary) / target.name
            with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
                for path in files:
                    bundle.write(ROOT / path, f"handwriting-skill/{path.as_posix()}")
            os.replace(archive, target)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"[error] {exc}\n")
    print(f"{target}（{len(files)} 个文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
