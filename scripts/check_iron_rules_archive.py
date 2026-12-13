#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""按索引逐条核验铁律归档。登记表和常驻保护由 check-iron-rules-budget.py 另行检查。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MIN_BYTES = 200
ROW = re.compile(r"^\|\s*(\d{2})\s*\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]+)\|$")


def visible_lines(text):
    """忽略 HTML 注释、围栏示例和缩进代码，保留行内标识符。"""
    fence = ""
    for line in re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.S).splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
            continue
        match = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if match:
            fence = match[1]
        elif not line.startswith(("    ", "\t")):
            yield line.strip()


def inspect_archive(text, directory):
    """只从指定目录读取文件，索引条目不能跳转到仓外。"""
    files = {p.name: p for p in directory.glob("*.md") if p.is_file()}
    fails, rows, indexed, count = [], set(), set(), 0
    for line in visible_lines(text):
        if not re.match(r"^\|\s*\d", line):
            continue
        match = ROW.fullmatch(line)
        if not match:
            fails.append("铁律索引行格式错误：" + line[:60])
            continue
        num, name, trigger, tier, ptr = (v.strip() for v in match.groups())
        if num in rows:
            fails.append(f"#{num} 索引编号重复")
            continue
        rows.add(num)
        if not name or not trigger or tier not in ("A", "B", "C"):
            fails.append(f"#{num} 名称、触发条件或档位无效")
            continue
        filename = ptr.rsplit("/", 1)[-1]
        if (ptr != f"knowledge/iron-rules/{filename}" or not filename.startswith(num + "-")
                or filename not in files or files[filename].is_symlink()):
            fails.append(f"#{num} 指针缺失或编号不符：{ptr}")
            continue
        indexed.add(filename)
        body = files[filename].read_bytes()
        if len(body) < MIN_BYTES:
            fails.append(f"#{num} 归档过小：{len(body)} B")
            continue
        first = body.decode("utf-8-sig").partition("\n")[0].strip()
        # 01–25 沿用旧标题，后续归档要求标题内的编号与索引一致。
        if int(num) <= 25:
            valid = first.startswith("## 【铁律】") and bool(first[8:].strip())
        else:
            valid = re.fullmatch(rf"# (?:铁律 )?{num}(?: 完整版：| · )\S.*", first)
        if not valid:
            fails.append(f"#{num} 标题或编号不符：{first[:50]}")
            continue
        count += 1
    if not rows:
        fails.append("未找到铁律索引")
    if rows != {f"{i:02}" for i in range(1, len(rows) + 1)}:
        fails.append("铁律编号须从 01 连续登记")
    for filename in sorted(files.keys() - indexed):
        fails.append("未被索引引用：" + filename)
    return {"index_rows": len(rows), "archive_files": len(files), "ok_count": count,
            "warns": [], "fails": fails, "result": "FAIL" if fails else "PASS"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true", help="兼容旧入口，默认即严格检查")
    parser.add_argument("--agents", type=Path, default=ROOT / "AGENTS.md")
    parser.add_argument("--archive-dir", type=Path, default=ROOT / "knowledge/iron-rules")
    args = parser.parse_args()
    text = args.agents.read_text(encoding="utf-8-sig") if args.agents.is_file() else ""
    res = inspect_archive(text, args.archive_dir)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("[iron-rules] index={index_rows} archive={archive_files} ok={ok_count}".format(**res))
        for failure in res["fails"]:
            print("  FAIL", failure)
        print("[iron-rules] RESULT=" + res["result"])
    return int(bool(res["fails"]))


if __name__ == "__main__":
    raise SystemExit(main())
