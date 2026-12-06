#!/usr/bin/env python
"""从 GUI 皮肤层生成 Web 设计 token（单一来源：quantstudio/gui/skin.py）。

M0-7 的“逐值一致”要求此文件必须由脚本生成、禁止手改；
本脚本输出 src/styles/tokens.css，并在头部写入来源文件哈希。
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

WEBAPP = Path(__file__).resolve().parents[1]
REPO = WEBAPP.parent
sys.path.insert(0, str(REPO))

from quantstudio.gui import skin  # noqa: E402

TOKENS = [
    ("--qs-bg-page", skin.BG_PAGE),
    ("--qs-bg-sidebar", skin.BG_SIDEBAR),
    ("--qs-sidebar-border", skin.SIDEBAR_BORDER),
    ("--qs-bg-card", skin.BG_CARD),
    ("--qs-bg-elevated", skin.BG_ELEVATED),
    ("--qs-border", skin.BORDER),
    ("--qs-text-1", skin.TEXT_1),
    ("--qs-text-2", skin.TEXT_2),
    ("--qs-text-3", skin.TEXT_3),
    ("--qs-accent", skin.ACCENT),
    ("--qs-accent-hover", skin.ACCENT_HOVER),
    ("--qs-success", skin.SUCCESS),
    ("--qs-warning", skin.WARNING),
    ("--qs-danger", skin.DANGER),
    ("--qs-mono", skin.MONO_FAMILY),
]


def main() -> int:
    skin_path = Path(skin.__file__)
    digest = hashlib.sha256(skin_path.read_bytes()).hexdigest()
    lines = [
        "/* 自动生成：tools/gen_tokens_css.py —— 禁止手改。",
        f" * 来源：quantstudio/gui/skin.py sha256={digest}",
        " */",
        ":root {",
    ]
    lines += [f"  {name}: {value};" for name, value in TOKENS]
    lines.append("}")
    out = WEBAPP / "src" / "styles" / "tokens.css"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(TOKENS)} tokens, skin sha256={digest[:12]}…)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
