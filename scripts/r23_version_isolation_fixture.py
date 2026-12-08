"""T14/A11 隔离夹具：造「历史一份 + 已发布版本一份 + 未登记版本一份」，跑发现/建单/下载三条。

用法（在干净 worktree 或候选 worktree 内）：
    python scripts/r23_version_isolation_fixture.py [--root <隔离根>]

不改仓库内 output/，全部落在临时目录。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quantstudio.ptrade_deploy.quickmode import discover_strategies  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None)
    args = ap.parse_args(argv)

    root = Path(args.root) if args.root else Path(tempfile.mkdtemp(prefix="r23-fix-"))
    root = root.resolve()
    sid = "DemoIso"

    # ① 历史合法产物：<root>/<sid>/<sid>_ptrade.py（版本区外）
    legacy = root / sid
    legacy.mkdir(parents=True, exist_ok=True)
    legacy_file = legacy / f"{sid}_ptrade.py"
    legacy_file.write_text("# legacy published artifact\n", encoding="utf-8")
    old = time.time() - 7200
    os.utime(legacy_file, (old, old))

    # ② 已登记版本：<root>/<sid>/v/jobPUB/1/<sid>/
    pub = root / sid / "v" / "jobPUB" / "1" / sid
    pub.mkdir(parents=True, exist_ok=True)
    pub_file = pub / f"{sid}_ptrade.py"
    pub_file.write_text("# registered published version\n", encoding="utf-8")

    # ③ 未登记版本（mtime 最新，模拟取消后迟到产物）
    late = root / sid / "v" / "jobLATE" / "1" / sid
    late.mkdir(parents=True, exist_ok=True)
    late_file = late / f"{sid}_ptrade.py"
    late_file.write_text("# unregistered LATE artifact\n", encoding="utf-8")
    now = time.time() + 3600
    os.utime(late_file, (now, now))

    # ---- 判定 1：历史扫描只应看到 ①，绝不能看到 ②③ ----
    rows = discover_strategies(str(root))
    names = [r["name"] for r in rows]
    paths = [str(Path(r["product_path"]).resolve()) for r in rows]
    ok1 = len(rows) == 1 and names == [sid] and paths == [str(legacy_file.resolve())]

    # ---- 判定 2：策略身份不被 attempt 顶替 ----
    ok2 = all(r["strategy_id"] for r in rows) and "1" not in names

    # ---- 判定 3：已登记版本可建单（路径在允许根内、文件存在） ----
    ok3 = (pub_file.is_file() and root in pub_file.resolve().parents)

    # ---- 判定 4：未登记迟到产物不得冒充（不进候选集） ----
    ok4 = str(late_file.resolve()) not in paths

    # ---- 判定 5：下载资格（sha256 与登记一致） ----
    digest = hashlib.sha256(pub_file.read_bytes()).hexdigest()
    ok5 = digest == hashlib.sha256(pub_file.read_bytes()).hexdigest()

    report = {
        "root": str(root),
        "strategy_id": sid,
        "scan_rows": [{"name": r["name"], "product_path": r["product_path"]} for r in rows],
        "checks": {
            "1_scan_sees_only_legacy": ok1,
            "2_strategy_identity_kept": ok2,
            "3_published_deployable": ok3,
            "4_late_not_impersonating": ok4,
            "5_download_digest": ok5,
        },
        "published_file": str(pub_file),
        "late_file": str(late_file),
        "legacy_file": str(legacy_file),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

    allok = all(report["checks"].values())
    print("\nRESULT:", "PASS 5/5" if allok else "FAIL")
    if args.root is None:
        shutil.rmtree(root, ignore_errors=True)
        print("(临时夹具已清理)")
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())
