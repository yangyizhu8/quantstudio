#!/usr/bin/env python
"""隔离门（批次 0 补正）：**纯标准库**、**不导入 quantstudio**。

存在理由：`quantstudio/__init__.py` 在导入时会尝试读取 `config/secrets.env`。
本入口刻意不做包导入，从而在不读取项目凭据的前提下完成隔离前置检查；
内核一致性（`_paths.DATA_ROOT`）由应用启动与测试另行断言。

用法：
    python webapp/tools/verify_isolation.py --root <临时根> --path <资源> [--path ...]

退出码：0 通过；2 失败（缺少变量 / 越界 / 临时根不存在）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

DATA_ROOT_ENV = "QUANTSTUDIO_DATA_ROOT"


def _within(path: Path, base: Path) -> bool:
    target = path.resolve()
    root = base.resolve()
    return target == root or root in target.parents


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--path", action="append", default=[])
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    tmp_base = Path(tempfile.gettempdir()).resolve()
    report = {"root": str(root), "checked": [], "pass": True, "errors": []}

    if root == tmp_base or tmp_base not in root.parents:
        report["pass"] = False
        report["errors"].append(
            f"隔离根必须是系统临时目录下的专用子目录：{root}（临时根 {tmp_base}）")
    if not root.exists():
        report["pass"] = False
        report["errors"].append(f"临时根不存在：{root}")

    data_root = os.environ.get(DATA_ROOT_ENV)
    if not data_root or not data_root.strip():
        report["pass"] = False
        report["errors"].append(f"缺少 {DATA_ROOT_ENV}（拒绝回落项目默认路径）")
    else:
        resolved = Path(data_root).resolve()
        report["data_root"] = str(resolved)
        if not _within(resolved, root):
            report["pass"] = False
            report["errors"].append(f"数据根越界：{resolved} 不在 {root} 之下")

    for item in args.path:
        target = Path(item).resolve()
        ok = _within(target, root)
        report["checked"].append({"path": str(target), "ok": ok})
        if not ok:
            report["pass"] = False
            report["errors"].append(f"资源越界：{target}")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
