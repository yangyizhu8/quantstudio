# -*- coding: utf-8 -*-
"""缺省事实件取最新已登记修订，再调用 lint_readonly.py（不改回执登记过指纹的 lint_readonly.py）。

R6 回执把 lint_readonly.py 的指纹登记为 77501cc6…，其 --facts 缺省仍指 r5（task-registration-facts.json），
无参运行恒报 1 条名册指纹不符。本包装器挑出修订号最大、且 status 不含 DRAFT 的事实件作为缺省输入；
--include-drafts 才把草案算进来；显式 --facts 时原样透传，不做挑选。

用法（仓库根）：python docs/evidence/web-agent/n23-review-fix-20261125/lint_default.py [--include-drafts] [其余参数同 lint_readonly.py]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
LINT = ROOT / "docs/evidence/web-agent/node23-admission-20261124/lint_readonly.py"
SEARCH = (ROOT / "docs/evidence/web-agent/node23-admission-20261124",
          ROOT / "docs/evidence/web-agent/n23-review-fix-20261125")
_REV = re.compile(r"N23-(\d{8})-r(\d+)")


def newest_facts(include_drafts: bool) -> Path:
    best = None
    for folder in SEARCH:
        for path in sorted(folder.glob("task-registration-facts*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            m = _REV.match(str(doc.get("revision", "")))
            if not m:
                continue
            if not include_drafts and "DRAFT" in str(doc.get("status", "")):
                continue
            key = (m.group(1), int(m.group(2)))
            if best is None or key > best[0]:
                best = (key, path)
    if best is None:
        raise SystemExit("no eligible task-registration-facts*.json found")
    return best[1]


def main() -> int:
    args = sys.argv[1:]
    include_drafts = "--include-drafts" in args
    args = [a for a in args if a != "--include-drafts"]
    if "--facts" not in args:
        args = ["--facts", newest_facts(include_drafts).resolve().relative_to(ROOT).as_posix(), *args]
    return subprocess.call([sys.executable, str(LINT), *args], cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
