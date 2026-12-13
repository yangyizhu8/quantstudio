#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Generate / verify `.agents/rules/quantstudio-overflow.md` — Antigravity truncation mirror.

Why this exists
---------------
Antigravity truncates any single rule file above 24,000 bytes (official
antigravity.google/docs/rules, "Size limits and token budgets"). For longer files Antigravity loses the tail. A short committed root needs
only a marker, never a duplicate of its final section. This generator produces an `always_on`
rule file carrying exactly that lost tail, so Antigravity sees the full set
while every other agent (DSH / Codex / ZCode) keeps reading AGENTS.md itself.

Source of truth
---------------
`HEAD:AGENTS.md` — the committed state, not the worktree. Rationale: this is a
versioned artifact and must track committed rule text; a dirty worktree usually
means another session has an in-flight edit that must not leak into the mirror.

Boundary (dynamic anchor, NO hardcoded offsets)
-----------------------------------------------
The last heading line starting with `## 【铁律】` whose offset is strictly below
the 24,000-byte limit. Starting the mirror there means the mirror and the
truncated head overlap by a few hundred bytes at worst — intentional: overlap
loses nothing, while a byte-exact cut could split a line or a UTF-8 character.

Usage
-----
    python scripts/gen-antigravity-overflow.py --write   # (re)generate mirror
    python scripts/gen-antigravity-overflow.py --check   # verify; exit 1 on drift
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SOURCE_SPEC = "HEAD:AGENTS.md"
LIMIT = 24_000
MIRROR = REPO / ".agents" / "rules" / "quantstudio-overflow.md"
ANCHOR_PREFIX = "## 【铁律】"

FRONTMATTER = (
    "---\n"
    "trigger: always_on\n"
    "description: QuantStudio AGENTS.md 溢出镜像——根件超 Antigravity 24,000B 单文件限的尾部逐字补全（机器生成，禁手改）\n"
    "---\n"
    "<!-- 机器生成：scripts/gen-antigravity-overflow.py --write；源=HEAD:AGENTS.md；"
    "边界=最后一个「## 【铁律】」标题(<24000B)；禁手改 -->\n"
)


def read_source() -> bytes:
    """Committed AGENTS.md bytes via `git show`."""
    proc = subprocess.run(
        ["git", "-C", str(REPO), "show", SOURCE_SPEC],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise SystemExit(
            "gen-antigravity-overflow: 读取 %s 失败（%s）"
            % (SOURCE_SPEC, proc.stderr.decode("utf-8", "replace").strip())
        )
    return proc.stdout


def find_anchor(source: bytes) -> int:
    """Offset of the last `## 【铁律】` heading strictly below LIMIT."""
    prefix = ANCHOR_PREFIX.encode("utf-8")
    offsets = []
    start = 0
    while True:
        idx = source.find(prefix, start)
        if idx < 0:
            break
        # heading must begin a line
        if idx == 0 or source[idx - 1:idx] in (b"\n", b"\r"):
            offsets.append(idx)
        start = idx + len(prefix)
    candidates = [o for o in offsets if o < LIMIT]
    if not candidates:
        raise SystemExit(
            "gen-antigravity-overflow: 在 %s 中找不到偏移 < %d 的「%s」标题"
            % (SOURCE_SPEC, LIMIT, ANCHOR_PREFIX)
        )
    return candidates[-1]


def expected_text(source: bytes) -> tuple[str, int, int]:
    """(expected full text, anchor offset, mirror body bytes)."""
    if len(source) <= LIMIT:
        marker = ("---\ntrigger: always_on\n---\n"
                  "<!-- 机器生成，HEAD:AGENTS.md 未超限，无需补充。 -->\n")
        return marker, len(source), 0
    offset = find_anchor(source)
    body = source[offset:].decode("utf-8")
    return FRONTMATTER + body, offset, len(source) - offset


def cmd_write() -> int:
    source = read_source()
    text, offset, body_len = expected_text(source)
    MIRROR.parent.mkdir(parents=True, exist_ok=True)
    MIRROR.write_bytes(text.encode("utf-8"))
    print(
        "[gen-overflow] written %s | source %s %s B | anchor offset %s B | "
        "mirror body %s B | overlap %s B"
        % (
            MIRROR.relative_to(REPO),
            SOURCE_SPEC,
            format(len(source), ","),
            format(offset, ","),
            format(body_len, ","),
            format(LIMIT - offset if body_len else 0, ","),
        )
    )
    return 0


def cmd_check() -> int:
    source = read_source()
    text, offset, body_len = expected_text(source)
    expected = text.encode("utf-8")
    if not MIRROR.is_file():
        print("[gen-overflow] FAIL 镜像缺失：%s（先跑 --write）" % MIRROR.relative_to(REPO))
        return 1
    actual = MIRROR.read_bytes()
    if actual == expected:
        print(
            "[gen-overflow] PASS 镜像零漂移：源 %s %s B / 锚 offset %s B / 镜像体 %s B / 重叠 %s B"
            % (
                SOURCE_SPEC,
                format(len(source), ","),
                format(offset, ","),
                format(body_len, ","),
                format(LIMIT - offset if body_len else 0, ","),
            )
        )
        return 0
    # drift detail: first differing byte
    n = min(len(actual), len(expected))
    diff_at = next((i for i in range(n) if actual[i] != expected[i]), n)
    print(
        "[gen-overflow] FAIL 镜像漂移：磁盘 %s B ≠ 期望 %s B，首个差异字节 offset %s（跑 --write 重建）"
        % (format(len(actual), ","), format(len(expected), ","), format(diff_at, ","))
    )
    return 1


def main() -> int:
    args = sys.argv[1:]
    if "--write" in args:
        return cmd_write()
    if "--check" in args:
        return cmd_check()
    print(__doc__)
    print("用法：--write 生成 / --check 对拍（exit 1 = 漂移）")
    return 2


if __name__ == "__main__":
    sys.exit(main())
