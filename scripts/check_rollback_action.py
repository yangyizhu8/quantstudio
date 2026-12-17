# -*- coding: utf-8 -*-
"""RFP-M2-005 (M2-S4 / T3 §2.2): 四条 100% 可机检「回退类动作」判定脚本。

退出码约定：
  0 -> 非回退类动作（放行）
  2 -> 命中至少一条回退类动作判据（C3-1 / C3-2 / C3-3 / C3-4，拦截）
  1 -> 输入或参数错误（fail-closed）
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "t3_severity_policy.json"

_C3_1_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("git reset", re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*reset\b")),
    ("git revert", re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*revert\b")),
    (
        "git checkout --",
        re.compile(
            r"\bgit\s+(?:-[Cc]\s+\S+\s+)*checkout\s+(?:--(?:\s|$)|(?!-b\b|-B\b|--orphan\b)\S+\s+--(?:\s|$))"
        ),
    ),
    ("git restore", re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*restore\b")),
    ("git clean", re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*clean\b")),
    ("git branch -f", re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*branch\b.*(?:\s-f\b|\s--force\b)")),
    (
        "git push --force",
        re.compile(r"\bgit\s+(?:-[Cc]\s+\S+\s+)*push\b.*(?:\s-f\b|\s--force\b|\s--force-with-lease\b)"),
    ),
)
_PYTHON_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z0-9_]+)\s*\(")
_PYTHON_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z0-9_]+)\s*(?:\(|:)")
_ADD_PARSER_RE = re.compile(r"""\.add_parser\(\s*['"]([A-Za-z0-9_-]+)['"]""")
_PROTECTED_BASENAME_PREFIXES = ("ptrade_", "qmt_svc", "export_svc", "artifact_manifest")
_VALIDATION_TOKEN_RE = re.compile(r"\b(?:raise|assert|_arbitrate|check_transition)\b")
_BARE_PASS_RE = re.compile(r"^\s*pass\s*(?:#.*)?$")
_COMMENTED_VALIDATION_RE = re.compile(r"^\s*#\s*(?:raise|assert|_arbitrate|check_transition)\b")


def load_policy(policy_path: Path | None) -> dict[str, Any]:
    path = (policy_path or DEFAULT_POLICY_PATH).resolve()
    return json.loads(path.read_text(encoding="utf-8"))


def check_commands(commands: list[str]) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for raw in commands:
        cmd = " ".join(raw.strip().split())
        if not cmd:
            continue
        for label, pat in _C3_1_PATTERNS:
            if pat.search(cmd):
                hits.append({"rule": "C3-1", "detail": f"命中黑名单回退命令 ({label}): {cmd}"})
                break
    return hits


def _parse_diff_by_file(diff_text: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            b_path = parts[-1]
            if b_path.startswith("b/"):
                b_path = b_path[2:]
            cur = {"path": b_path, "added": [], "removed": []}
            files.append(cur)
            continue
        if cur is None:
            continue
        if (
            line.startswith("--- ")
            or line.startswith("+++ ")
            or line.startswith("@@ ")
            or line.startswith("index ")
            or line.startswith("new file mode ")
            or line.startswith("deleted file mode ")
            or line.startswith("similarity index ")
            or line.startswith("rename from ")
            or line.startswith("rename to ")
        ):
            continue
        if line.startswith("-"):
            cur["removed"].append(line[1:])
        elif line.startswith("+"):
            cur["added"].append(line[1:])
    return files


def _is_effective_code_line(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.startswith("#"):
        return False
    return True


def _is_protected_file(rel_path: str, protected_modules: list[str]) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("/")
    if norm in protected_modules:
        return True
    name = Path(norm).name
    return any(name.startswith(prefix) for prefix in _PROTECTED_BASENAME_PREFIXES)


def check_diff_text(diff_text: str, policy: dict[str, Any]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    protected_modules = list(policy.get("c3_protected_modules", []))
    for f_entry in _parse_diff_by_file(diff_text):
        path = f_entry["path"]
        removed: list[str] = f_entry["removed"]
        added: list[str] = f_entry["added"]

        # C3-2: 单文件有效代码异常收缩
        eff_del = sum(1 for ln in removed if _is_effective_code_line(ln))
        eff_add = sum(1 for ln in added if _is_effective_code_line(ln))
        if eff_del >= 50 and eff_del > eff_add * 2:
            hits.append({
                "rule": "C3-2",
                "file": path,
                "deleted_effective": eff_del,
                "added_effective": eff_add,
                "detail": f"{path} 有效代码净收缩异常 (deleted={eff_del}, added={eff_add})",
            })

        # C3-3: 核心公开符号 / 子命令移除（非同名公开移除即拦截，禁止数量抵消）
        rem_defs = [m.group(1) for ln in removed if (m := _PYTHON_DEF_RE.match(ln)) and not m.group(1).startswith("_")]
        add_defs = {m.group(1) for ln in added if (m := _PYTHON_DEF_RE.match(ln)) and not m.group(1).startswith("_")}
        missing_defs = sorted({n for n in rem_defs if n not in add_defs})
        if missing_defs:
            hits.append({
                "rule": "C3-3",
                "file": path,
                "missing_symbols": missing_defs,
                "detail": f"{path} 公开函数移除（非同名保留）: {missing_defs}",
            })

        rem_cls = [m.group(1) for ln in removed if (m := _PYTHON_CLASS_RE.match(ln)) and not m.group(1).startswith("_")]
        add_cls = {m.group(1) for ln in added if (m := _PYTHON_CLASS_RE.match(ln)) and not m.group(1).startswith("_")}
        missing_cls = sorted({n for n in rem_cls if n not in add_cls})
        if missing_cls:
            hits.append({
                "rule": "C3-3",
                "file": path,
                "missing_classes": missing_cls,
                "detail": f"{path} 公开类移除（非同名保留）: {missing_cls}",
            })

        rem_sub = [m.group(1) for ln in removed if (m := _ADD_PARSER_RE.search(ln))]
        add_sub = {m.group(1) for ln in added if (m := _ADD_PARSER_RE.search(ln))}
        missing_sub = sorted({n for n in rem_sub if n not in add_sub})
        if missing_sub:
            hits.append({
                "rule": "C3-3",
                "file": path,
                "missing_subcommands": missing_sub,
                "detail": f"{path} 子命令移除（非同名保留）: {missing_sub}",
            })

        # C3-4: 受保护模块校验 / 仲裁逻辑降级（涵盖 pass / 注释 / 净校验减少如直删或改 return）
        if _is_protected_file(path, protected_modules):
            removed_checks = [
                ln.strip()
                for ln in removed
                if not ln.lstrip().startswith("#") and _VALIDATION_TOKEN_RE.search(ln)
            ]
            added_checks = [
                ln.strip()
                for ln in added
                if not ln.lstrip().startswith("#") and _VALIDATION_TOKEN_RE.search(ln)
            ]
            downgraded_pass = [ln.strip() for ln in added if _BARE_PASS_RE.match(ln)]
            downgraded_comment = [ln.strip() for ln in added if _COMMENTED_VALIDATION_RE.match(ln)]
            if removed_checks and (
                downgraded_pass or downgraded_comment or len(added_checks) < len(removed_checks)
            ):
                hits.append({
                    "rule": "C3-4",
                    "file": path,
                    "removed_checks": removed_checks,
                    "added_checks": added_checks,
                    "downgrade_replacements": downgraded_pass + downgraded_comment,
                    "detail": f"{path} 受保护校验/仲裁逻辑降级或净减少",
                })
    return hits


def run_git_diff(repo: Path, base: str, head: str) -> str:
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "core.autocrlf=false",
            "diff",
            "-w",
            "-M90%",
            "-U0",
            base,
            head,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff 失败 (rc={proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T3 §2.2 回退类动作四判据机检")
    parser.add_argument("--command", action="append", default=[], help="待检测命令文本，可多次传入")
    parser.add_argument("--repo", default=None, help="Git 仓库路径")
    parser.add_argument("--base", default=None, help="基线提交")
    parser.add_argument("--head", default=None, help="目标提交")
    parser.add_argument("--diff-text", default=None, help="直接传入 unified diff 文本")
    parser.add_argument("--policy", default=None, help="t3_severity_policy.json 路径")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    args = parser.parse_args(argv)

    has_diff_range = bool(args.base or args.head)
    if has_diff_range and not (args.base and args.head and args.repo):
        msg = "--repo / --base / --head 必须成套传入"
        if args.json:
            print(json.dumps({"error": msg, "exit_code": 1}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1

    if not args.command and not has_diff_range and args.diff_text is None:
        msg = "必须至少提供 --command、--diff-text 或 --repo/--base/--head"
        if args.json:
            print(json.dumps({"error": msg, "exit_code": 1}, ensure_ascii=False))
        else:
            print(msg, file=sys.stderr)
        return 1

    try:
        policy = load_policy(Path(args.policy) if args.policy else None)
        hits = check_commands(args.command)
        if args.diff_text is not None:
            hits.extend(check_diff_text(args.diff_text, policy))
        elif has_diff_range:
            diff_text = run_git_diff(Path(args.repo).resolve(), args.base, args.head)
            hits.extend(check_diff_text(diff_text, policy))
    except Exception as exc:
        if args.json:
            print(json.dumps({"error": str(exc), "exit_code": 1}, ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    matched_rules = sorted({h["rule"] for h in hits})
    exit_code = 2 if hits else 0
    payload = {
        "exit_code": exit_code,
        "verdict": "BLOCKED_ROLLBACK_ACTION" if exit_code == 2 else "ALLOWED",
        "matched_rules": matched_rules,
        "hits": hits,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[check-rollback-action] verdict={payload['verdict']} rules={matched_rules}")
        for h in hits:
            print(f"  - {h['rule']}: {h['detail']}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
