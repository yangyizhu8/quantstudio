#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""三端 parity 比对（CLI / GUI-worker / Web）——依 P4-IMPL-PLAN v2 §7。

三端的准确含义：
  CLI        —— `qs-deliver verify --json`（子进程，外层信封含 exit_code）
  GUI        —— `DeliveryVerifyWorker.run()` 主进程内调 `verify_bundle`（不启图形界面）
  Web        —— `POST /api/deliveries/verify` → 子进程 → `GET .../report`（真实 HTTP）

用法：
    python webapp/tools/parity_delivery.py --bundle <包> --base-url <Web> \
        --token <token> --job-id <id> [--with-gui]

判据分层：
  语义字段   —— 必须一致
  集合字段   —— 排序后比较
  执行元数据 —— 排除，仅验存在
  交付对象身份路径 —— 必须比较（Web 侧仅允许用户名脱敏前缀差异）
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request

SEMANTIC = ("ok", "exit_code", "failure_kind", "manifest_schema_version",
            "files_checked")
COLLECTION = ("reasons", "warnings")
EXCLUDED = ("elapsed_sec", "route", "tables", "table_set", "state_counts",
            "attention", "subcommand", "package_dir")


def run_cli(bundle: str) -> dict:
    """CLI 把 exit_code 放信封层，内核 result 内没有；比对前统一位置。"""
    out = subprocess.run(
        [sys.executable, "-m", "quantstudio.delivery.cli", "verify",
         "--import-dir", bundle, "--json"],
        capture_output=True, text=True, encoding="utf-8")
    doc = json.loads(out.stdout)
    result = dict(doc["result"])
    if "exit_code" not in result:
        result["exit_code"] = doc.get("exit_code")
    return result


def run_gui(bundle: str) -> dict:
    """复刻 DeliveryVerifyWorker.run() 的取数与 emit 字段（不启图形界面）。"""
    from pathlib import Path

    from quantstudio.delivery.verify import verify_bundle

    r = verify_bundle(import_dir=Path(bundle), config_dir=None, data_root=None)
    return {
        "ok": r.ok,
        "package_dir": str(r.package_dir),
        "state_counts": getattr(r, "state_counts", {}) or {},
        "attention": getattr(r, "attention", []) or [],
        "failure_kind": r.failure_kind,
        "reasons": r.reasons,
        "warnings": r.warnings,
        "tables": r.tables,
        "table_set": r.table_set,
        "files_checked": r.files_checked,
        "manifest_schema_version": getattr(r, "manifest_schema_version", None),
        "exit_code": getattr(r, "exit_code", None),
    }


def run_web(base_url: str, token: str, job_id: str) -> dict:
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/deliveries/{job_id}/report",
        headers={"X-Web-Token": token})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def tail_name(p: str) -> str:
    return str(p).replace("\\", "/").rstrip("/").split("/")[-1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--token", required=True)
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--with-gui", action="store_true")
    args = ap.parse_args(argv)

    ends: dict[str, dict] = {
        "CLI": run_cli(args.bundle),
        "WEB": run_web(args.base_url, args.token, args.job_id),
    }
    if args.with_gui:
        ends["GUI"] = run_gui(args.bundle)

    names = list(ends)
    bad = 0

    print("=== 语义字段（必须一致）===")
    for k in SEMANTIC:
        vals = {n: ends[n].get(k) for n in names}
        uniq = {repr(v) for v in vals.values()}
        same = len(uniq) == 1
        bad += 0 if same else 1
        row = "  ".join(f"{n}={vals[n]!r}" for n in names)
        print(f"  {k:26} {row}  {'OK' if same else 'DIFF'}")

    print("=== 集合字段（排序后比较）===")
    for k in COLLECTION:
        sets = {n: sorted(map(str, ends[n].get(k) or [])) for n in names}
        uniq = {tuple(v) for v in sets.values()}
        same = len(uniq) == 1
        bad += 0 if same else 1
        row = "  ".join(f"{n}={len(sets[n])}" for n in names)
        print(f"  {k:26} {row}  {'OK' if same else 'DIFF'}")

    print("=== 交付对象身份路径（必须比较）===")
    tails = {n: tail_name(ends[n].get("package_dir", "")) for n in names}
    same = len({*tails.values()}) == 1
    bad += 0 if same else 1
    row = "  ".join(f"{n}={tails[n]!r}" for n in names)
    print(f"  包目录尾名 {row}  {'OK' if same else 'DIFF'}")
    web_pkg = str(ends["WEB"].get("package_dir", "")).replace("\\", "/")
    print(f"  Web 侧用户名脱敏: {'/Users/***/' in web_pkg}")

    print("=== 执行元数据（排除，仅验存在）===")
    for k in EXCLUDED:
        row = "  ".join(f"{n}={'有' if k in ends[n] else '无'}" for n in names)
        print(f"  {k:26} {row}")

    print()
    print(f"PARITY_RESULT: {'PASS' if bad == 0 else 'FAIL(%d)' % bad}  端={names}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
