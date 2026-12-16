#!/usr/bin/env python3
"""安装本地 Handwriting Skill，并在目标目录配置 Python 环境。"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.release_files import is_link, local_path, release_files

SKILL_NAME = "handwriting"
SRC = Path(__file__).resolve().parent
AGENT_DIRS = {name: Path(directory) / "skills" for name, directory in
              (("claude", ".claude"), ("agents", ".agents"), ("dsh", ".dsh"))}


def _validate_target(target: Path, files: list[Path], force: bool) -> Path:
    target = target.expanduser().absolute()
    if is_link(target):
        raise ValueError(f"目标是链接：{target}")
    target = target.resolve()
    if target == SRC or SRC.is_relative_to(target):
        raise ValueError("目标不能是源码目录或它的上级")
    if any(target.is_relative_to(SRC / relative.parts[0]) for relative in files):
        raise ValueError("目标不能位于随包文件或资源目录内")
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"目标不是目录：{target}")
        if force and any(target.iterdir()):
            marker = local_path(target, Path("SKILL.md"))
            if not marker.is_file() or "name: handwriting" not in marker.read_text(encoding="utf-8").splitlines():
                raise ValueError("覆盖安装要求目标是现有的 handwriting Skill 或空目录")
    return target


def _copy_payload(target: Path, files: list[Path], work: Path) -> None:
    incoming = work / "incoming"
    for relative in files:
        path = incoming / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC / relative, path)
    if not target.exists():
        incoming.rename(target)
        return

    backup = work / "backup"
    changes = []
    for relative in files:
        path = local_path(target, relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            old = backup / relative
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, old)
        changes.append((relative, path))
    applied = []
    try:
        for relative, path in changes:
            os.replace(incoming / relative, path)
            applied.append((relative, path))
    except (OSError, KeyboardInterrupt):
        try:
            for relative, path in reversed(applied):
                old = backup / relative
                if old.exists():
                    os.replace(old, path)
                else:
                    path.unlink()
        except OSError as exc:
            recovery = work.parent / f"{work.name}-recovery"
            backup.rename(recovery)
            raise RuntimeError(f"覆盖失败，部分文件需要从 {recovery} 恢复") from exc
        raise


def _run(command: list[str], target: Path, work: Path, timeout: int = 600) -> str:
    env = dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work),
               PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(command, cwd=target, env=env, capture_output=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise RuntimeError(f"{' '.join(command[1:])} 退出 {result.returncode}：{detail}")
    return result.stdout


def _prepare_python(target: Path, work: Path, effects: bool) -> Path:
    venv = local_path(target, Path(".venv"))
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.is_file():
        _run([sys.executable, "-m", "venv", str(venv)], target, work)
    try:
        _run([str(py), "-m", "pip", "--version"], target, work)
    except RuntimeError:
        _run([str(py), "-m", "ensurepip", "--upgrade"], target, work)
    pip = [str(py), "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check"]
    _run(pip + ["--no-deps", "-r", "requirements.lock.txt"], target, work)
    if effects:
        _run(pip + ["-r", "requirements-effects.txt"], target, work)
    return py


def _install(target: Path, files: list[Path], args: argparse.Namespace) -> dict:
    if args.dry_run:
        return {"target": str(target), "result": "dry-run"}
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_name(f".{target.name}.install-lock")
    lock.mkdir()
    state = {"target": str(target), "result": "failed"}
    try:
        if target.exists() and not args.force and any(target.iterdir()):
            return {**state, "result": "skipped", "reason": "目录已存在，可用 --force 更新 Skill 文件"}
        _validate_target(target, files, args.force)
        with tempfile.TemporaryDirectory(prefix=".handwriting-install-", dir=target.parent) as temporary:
            work = Path(temporary)
            _copy_payload(target, files, work)
            state["files_copied"] = True
            if args.copy_only:
                return {**state, "result": "copied", "ready": None}
            py = _prepare_python(target, work, args.effects)
            state["python"] = str(py)
            if args.no_check:
                return {**state, "result": "installed", "ready": None}
            command = [str(py), "-X", "utf8", "scripts/doctor.py", "--json",
                       "--mode", "all" if args.effects else "plain"]
            state["check"] = json.loads(_run(command, target, work, timeout=180))
            return {**state, "result": "installed", "ready": state["check"]["ok"]}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        return {**state, "error": str(exc), "ready": False}
    finally:
        lock.rmdir()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("project", "user"), default="project")
    parser.add_argument("--agent", choices=("auto", *AGENT_DIRS), default="auto")
    parser.add_argument("--dest", type=Path, help="指定安装目录，覆盖 --scope 和 --agent")
    parser.add_argument("--force", action="store_true", help="更新现有 Skill，保留虚拟环境和用户文件")
    parser.add_argument("--effects", action="store_true", help="安装并检查实拍与纸面效果依赖")
    parser.add_argument("--copy-only", action="store_true", help="只复制发布文件，适合离线部署")
    parser.add_argument("--no-check", action="store_true", help="配置依赖后跳过自检")
    parser.add_argument("--dry-run", action="store_true", help="预览目标路径")
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        parser.error("请使用 Python 3.12 或更新版本")
    if args.copy_only and args.effects:
        parser.error("--copy-only 和 --effects 不能同时使用")

    base = Path.cwd() if args.scope == "project" else Path.home()
    picked = [args.agent] if args.agent != "auto" else [
        name for name, relative in AGENT_DIRS.items() if (base / relative).parent.exists()
    ] or ["claude", "agents"]
    targets = [args.dest] if args.dest else [base / AGENT_DIRS[name] / SKILL_NAME for name in picked]
    report = {"skill": SKILL_NAME, "source": str(SRC), "scope": args.scope,
              "agents": ["dest"] if args.dest else picked, "installed_to": [], "results": []}
    try:
        files = release_files(SRC)
        for target in targets:
            try:
                target = _validate_target(target, files, args.force)
                result = _install(target, files, args)
            except (OSError, ValueError) as exc:
                result = {"target": str(target), "result": "failed", "error": str(exc)}
            report["results"].append(result)
            if result["result"] in ("installed", "copied"):
                report["installed_to"].append(str(target))
    except (OSError, ValueError, KeyError) as exc:
        report["error"] = str(exc)

    report["ok"] = bool(report["results"]) and all(
        result["result"] in ("installed", "copied", "dry-run") and result.get("ready") is not False
        for result in report["results"]
    )
    report["checks"] = [{"target": item["target"], "check": item.pop("check")}
                        for item in report["results"] if "check" in item]
    if not report["ok"]:
        report["next"] = "根据各目标的错误修复后重试。"
    elif args.dry_run:
        report["next"] = "这是目标预览。"
    elif args.copy_only:
        report["next"] = "文件已复制。按 DEPLOY.md 在目标目录配置运行环境。"
    elif args.no_check:
        report["next"] = "依赖已配置。可运行 scripts/doctor.py 完成自检。"
    else:
        report["next"] = "自检已通过。让 Agent 重新扫描 Skill 后按 SKILL.md 调用。"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
