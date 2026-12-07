#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""通过路径 parith：深层读数比对（CLI vs Web 报告）。

比对 tables（按 name 集合）、state_counts、attention、table_set、
warnings 逐字。全部一致才算通过。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def cli_result(bundle: str) -> dict:
    out = subprocess.run(
        [sys.executable, "-m", "quantstudio.delivery.cli", "verify",
         "--import-dir", bundle, "--json"],
        capture_output=True, text=True, encoding="utf-8")
    return json.loads(out.stdout)["result"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--report", required=True, help="Web 侧 report.json 路径")
    args = ap.parse_args(argv)

    cli = cli_result(args.bundle)
    web = json.loads(Path(args.report).read_text(encoding="utf-8"))

    bad = 0

    print("=== 深层读数 ===")
    # tables：按 name 字符串集合比较（name 可能为 None ⇒ 一律字符串化）
    def names(doc):
        return sorted(str((t or {}).get("name")) for t in (doc.get("tables") or [])
                      if isinstance(t, dict))

    an, bn = names(cli), names(web)
    same = an == bn
    bad += 0 if same else 1
    print(f"  tables           CLI={len(an)} WEB={len(bn)}  一致={same}")

    for k in ("state_counts", "attention", "table_set"):
        a, b = cli.get(k), web.get(k)
        if k == "state_counts":
            # CLI 的 _state_counts()（cli.py:196）按「固定键序、零值也显示」补齐键；
            # 内核 report.state_counts 是 table_set 原值，不含零值键。
            # 这是展示层补键，非判据差异 ⇒ 只比较非零项。
            a_nz = {x: y for x, y in (a or {}).items() if y}
            b_nz = {x: y for x, y in (b or {}).items() if y}
            same = a_nz == b_nz
            note = "（仅比非零项：CLI 展示层补零键）"
        else:
            same = a == b
            note = ""
        bad += 0 if same else 1
        print(f"  {k:16} 一致={same}{note}")
        if k == "state_counts":
            print(f"    CLI 非零: {json.dumps(a_nz, ensure_ascii=False, sort_keys=True)}")
            print(f"    WEB 非零: {json.dumps(b_nz, ensure_ascii=False, sort_keys=True)}")
            only_cli = sorted(set((a or {})) - set((b or {})))
            zero_added = all((a or {}).get(x) == 0 for x in only_cli)
            print(f"    CLI 独有键={only_cli}  全为零值={zero_added}")

    print("=== warnings 逐字 ===")
    aw, bw = cli.get("warnings") or [], web.get("warnings") or []
    same = aw == bw
    bad += 0 if same else 1
    if aw:
        print(f"  CLI: {aw[0][:120]}")
        if bw:
            print(f"  WEB: {bw[0][:120]}")
    print(f"  逐字一致={same}（CLI {len(aw)} 条 / WEB {len(bw)} 条）")

    print()
    print(f"DEEP_PARITY: {'PASS' if bad == 0 else 'FAIL(%d)' % bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
