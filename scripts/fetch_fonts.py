#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fetch_fonts.py —— 按 fonts/fonts.manifest.json 校验字体：有没有、对不对、许可能不能带。

本脚本**不下载任何东西**（离线可用，也不替你决定字体授权）。它做三件事：

1. 清单里 `redistributable: true` 且 `bundled` 不为 false 的字体：文件是否存在、大小与 SHA256 是否与
   清单一致、许可副本是否随包保留；
2. `redistributable: false` 的字体（商业字库 / 仅个人使用）：只提示「本机有就能用 --font 指定」，
   永远不作为缺失项报错；
3. 给出可直接照抄的 `--font` 用法，以及缺字体时的下一步。

用法：
    python scripts/fetch_fonts.py            # 人读报告
    python scripts/fetch_fonts.py --json     # 机器读
    python scripts/fetch_fonts.py --no-hash  # 跳过 SHA256（大字体文件校验较慢）
退出码：0 = 随包字体全部校验通过（或用户自己放的文件不影响）；1 = 随包字体缺失/哈希不符/缺许可副本
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(SKILL_DIR, "fonts", "fonts.manifest.json")


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def check_font(entry: dict, verify_hash: bool) -> dict:
    fid = entry.get("id", "?")
    rel = entry.get("file")
    bundled_expected = entry.get("redistributable") is True and entry.get("bundled") is not False
    out = {
        "id": fid,
        "display": entry.get("display", fid),
        "license": entry.get("license", "?"),
        "redistributable": bool(entry.get("redistributable")),
        "expected": bool(bundled_expected),
        "path": None,
        "exists": False,
        "bytes_ok": None,
        "hash_ok": None,
        "licenses_ok": None,
        "problems": [],
    }
    if not rel:
        if bundled_expected:
            out["problems"].append("缺少随包字体的文件路径")
        return out

    path = os.path.join(SKILL_DIR, rel.replace("/", os.sep))
    out["path"] = path
    out["exists"] = os.path.exists(path)
    if not out["exists"]:
        if bundled_expected:
            out["problems"].append("文件缺失：{}".format(rel))
        return out

    size = os.path.getsize(path)
    if entry.get("bytes") is not None:
        out["bytes_ok"] = size == int(entry["bytes"])
        if not out["bytes_ok"]:
            out["problems"].append("大小不符：清单 {} vs 实际 {}".format(entry["bytes"], size))
    if verify_hash and entry.get("sha256"):
        digest = sha256_of(path)
        out["hash_ok"] = digest.upper() == str(entry["sha256"]).upper()
        if not out["hash_ok"]:
            out["problems"].append("SHA256 不符：清单 {} vs 实际 {}".format(
                str(entry["sha256"])[:16] + "…", digest[:16] + "…"))

    lic = entry.get("license_files") or []
    if bundled_expected:
        missing = [p for p in lic
                   if not os.path.exists(os.path.join(SKILL_DIR, p.replace("/", os.sep)))]
        out["licenses_ok"] = bool(lic) and not missing
        if not lic:
            out["problems"].append("清单未登记许可副本")
        if missing:
            out["problems"].append("许可副本缺失：{}".format(", ".join(missing)))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按 manifest 校验字体（不下载、不判断授权归属）")
    ap.add_argument("--manifest", default=MANIFEST, help="manifest 路径")
    ap.add_argument("--json", action="store_true", help="输出 json")
    ap.add_argument("--no-hash", action="store_true", help="跳过 SHA256 校验")
    args = ap.parse_args(argv)

    if not os.path.exists(args.manifest):
        print("[error] 找不到清单：{}（本 skill 的字体是可选的，没有清单就全都用 --font 自己指定）".format(
            args.manifest), file=sys.stderr)
        return 1

    with open(args.manifest, encoding="utf-8") as fp:
        manifest = json.load(fp)

    results = [check_font(e, not args.no_hash) for e in manifest.get("fonts", [])]
    bundled = [r for r in results if r["expected"]]
    local_only = [r for r in results if not r["expected"]]
    bad = [r for r in bundled if r["problems"]]

    if args.json:
        print(json.dumps({"bundled": bundled, "local_only": local_only,
                          "ok": not bad}, ensure_ascii=False, indent=2))
        return 0 if not bad else 1

    print("[manifest] {} 条字体记录（随包 {} / 仅提示 {}）".format(
        len(results), len(bundled), len(local_only)))
    print()
    print("随包可用（redistributable: true）")
    for r in bundled:
        mark = "OK  " if not r["problems"] else "BAD "
        print("  {} {:<24} {:<10} {}".format(mark, r["display"], r["license"],
                                             os.path.basename(r["path"] or "-")))
        for p in r["problems"]:
            print("        - {}".format(p))
        if r["exists"] and not r["problems"]:
            print("        --font \"{}\"".format(r["path"]))

    if local_only:
        print()
        print("自备字体（本机已有时可用 --font 指定）")
        for r in local_only:
            if r["path"] is None:
                state = "未随包（清单未给路径）"
                usage = "由使用者 --font 指定（见 fonts/README.md）"
            elif r["exists"]:
                state = "本机已有"
                usage = "--font \"{}\"".format(r["path"])
            else:
                state = "本机没有"
                usage = "需自备，见 fonts/README.md"
            print("  {:<24} {:<16} {}  {}".format(r["display"], r["license"], state, usage))

    print()
    if bad:
        print("[result] {} 项随包字体有问题，见上面 BAD 行".format(len(bad)))
        return 1
    print("[result] 随包字体校验通过；{} 条仅提示项不影响使用".format(len(local_only)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
