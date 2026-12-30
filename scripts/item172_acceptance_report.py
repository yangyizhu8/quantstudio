# -*- coding: utf-8 -*-
"""Item 172 C4b · T1 offline acceptance report renderer (7-section Chinese HTML + JSON).

Pure standard library; read-only over ``acceptance.json`` + ``tables/*.csv``;
never imports converters/engine/network modules, never reads a database or the
wall clock. HTML is self-contained (inline CSS + inline SVG, zero external
links, no scripts) and every external string is HTML-escaped.

T1-A / T1-B boundary (C4):
    T1-A = zero-history-db run: 6-cell real conversion + static/dual-track/
           lookahead/QMT static checks; when PTrade shadow slice is absent the
           shadow is explicitly UNKNOWN / SHADOW_SLICE_NOT_PROVIDED.
    T1-B = consumes a ``frozen_slice_v1`` frozen offline slice; this contract
           must be aligned by the coordinator and the waterline role before a
           real T1-B run; until aligned only T1-A may run.

C4a errata #3 reference: the frozen metric-rules identity check is grounded in
``quantstudio/strategy_compiler/validators/w5_acceptance.py:294-295``.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Mapping

SCHEMA_VERSION = "item172_t1_report_v1"
TOOL_VERSION = "item172-c4b-report-v1"
ACCEPTANCE_SCHEMA_VERSION = "item172_t1_acceptance_v1"
DISALLOWED_FORMAL_CLAIMS = ("正式 W5 通过", "阶段 1A 收敛")
ERRATA3_BASIS = "w5_acceptance.py:294-295"

CSP_CONTENT = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "font-src 'none'; connect-src 'none'; script-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)

SECTION_IDS = (
    "sec-1-matrix",
    "sec-2-artifacts",
    "sec-3-checks",
    "sec-4-trades",
    "sec-5-curve",
    "sec-6-blockers",
    "sec-7-repro",
)
SECTION_TITLES = (
    "① 红绿灯总览矩阵（3 标杆 × 2 平台）",
    "② 转换产物与哈希清单",
    "③ 静态 / 语法 / 编码 / 前视安检战报",
    "④ 逐笔信号 / 标的 / 方向 / 数量 / 价格比对表",
    "⑤ 净值曲线与仓位偏差摘要",
    "⑥ 阻断 / 降级与精准归因定责单",
    "⑦ 复现命令与证据索引",
)

STRATEGY_ORDER = ("canslim", "weekly_smallcap", "tech_etf")
TARGET_ORDER = ("ptrade", "qmt")
EXPECTED_CELL_PAIRS = tuple(
    (sid, target) for sid in STRATEGY_ORDER for target in TARGET_ORDER
)
STRATEGY_LABELS = {
    "canslim": "CANSLIM",
    "weekly_smallcap": "周频小市值（三层止损）",
    "tech_etf": "tech_etf",
}
TARGET_LABELS = {"ptrade": "PTrade", "qmt": "QMT"}
STATUS_ZH = {
    "PASS": "通过",
    "BLOCK": "阻断",
    "FAIL": "失败",
    "UNKNOWN": "待补/未知",
    "ENV_ERROR": "环境错误",
    "WARN": "警告",
    "INFO": "信息",
    "SKIPPED": "跳过",
    "NOT_PROVIDED": "未提供切片",
    "NOT_APPLICABLE": "不适用",
    "NOT_RUN_PENDING_T2": "待 T2",
    "T1_OFFLINE_PASS": "T1 离线验收通过",
    "T1_BLOCKED": "T1 离线验收存在阻断",
    "T1_PARTIAL": "T1 离线验收部分完成",
}
EXIT_CODE_ZH = {
    0: "0 = 6/6 通过（仅 T1 离线验收，不代表正式 W5 结论）",
    1: "1 = 存在阻断（BLOCK）或失败（FAIL）",
    2: "2 = 存在未知/待补（UNKNOWN），且无阻断/失败",
    3: "3 = 输入或环境错误",
}
ATTRIBUTION_ZH = {
    "CONVERSION_FRAMEWORK": "转换框架",
    "PLATFORM_CAPABILITY": "平台能力",
    "DATA_CALIBRATION": "数据口径",
    "STRATEGY_SOURCE": "策略本身",
    "ENVIRONMENT": "环境/运行宿主",
    "UNKNOWN_UPSTREAM": "未知上游",
}
ATTRIBUTION_ORDER = (
    "CONVERSION_FRAMEWORK",
    "PLATFORM_CAPABILITY",
    "DATA_CALIBRATION",
    "STRATEGY_SOURCE",
    "ENVIRONMENT",
    "UNKNOWN_UPSTREAM",
)

T1_A_SCOPE = (
    "T1-A（零历史库立跑）：6 格真实转换 + 静态/双轨/前视/QMT 静检；"
    "PTrade 影子未提供时记 UNKNOWN/SHADOW_SLICE_NOT_PROVIDED"
)
T1_B_SCOPE = (
    "T1-B（消费 frozen_slice_v1 冻结离线切片）：该契约须在实跑 T1-B 前由总控"
    "与水位线岗确认对齐；未对齐前仅跑 T1-A"
)
NOT_FORMAL_W5 = "T1 离线验收不构成正式 W5 结论；正式 W5 结论须待 T2 真平台对账"
QMT_PENDING_LINE = "QMT 真平台未运行（待 T2）；本报告不构成正式 W5 结论"

REQUIRED_ACCEPTANCE_KEYS = (
    "schema_version",
    "tool_version",
    "suite_id",
    "window",
    "generated_at",
    "cells",
    "overall",
    "overall_zh",
    "exit_code",
    "counts",
    "inputs",
    "evidence_manifest_path",
)
CELL_REQUIRED_KEYS = (
    "strategy_id",
    "target",
    "status",
    "conversion_status",
    "checks",
    "blocking_rules",
    "warnings",
    "shadow",
    "qmt_real_status",
    "attribution",
)

_PAYLOAD_KEYS = (
    "<script>alert(1)</script>",
    "\"><img src=x onerror=alert(1)>",
    "javascript:alert(1)",
    "</style><script>",
    "' onmouseover=alert(1)",
)

_CRED_PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"), "[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(?:api[_-]?key|token|secret|password|passwd|pwd|"
            r"access_key|secret_key)\s*[:=]\s*[^\s,;]+"
        ),
        "[REDACTED]",
    ),
    (re.compile(r"(?i)\b(?:sk|pk)[-_][A-Za-z0-9_-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED]"),
    (re.compile(r"(?i)\bhttps?://[^\s\"'<>]+"), "[REDACTED_URL]"),
    (
        re.compile(
            r"(?i)\b(?:\d{1,3}\.){3}\d{1,3}:\d{1,5}\b"
        ),
        "[REDACTED_IP]",
    ),
    (re.compile(r"(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)
_ABS_PATH_RE = re.compile(r"(?i)(?:[A-Z]:[\\/]|/Users/|/home/)[^\s\"'<>|,;)]+")
_PATH_MARKERS = (
    "quantstudio/",
    "scripts/",
    "tests/",
    "config/",
    "docs/",
    "canslim/",
    "weekly_smallcap/",
    "tech_etf/",
    "00_summary/",
    "tables/",
    "evidence/",
)


def _display_path_token(raw: str) -> str:
    text = raw.replace("\\", "/")
    if not (re.match(r"^[A-Za-z]:/", text) or text.startswith("/")):
        return text
    lower = text.lower()
    for marker in _PATH_MARKERS:
        idx = lower.find("/" + marker)
        if idx >= 0:
            return text[idx + 1:]
    return text.rsplit("/", 1)[-1] or "<path>"


def _redact(value: Any) -> str:
    text = "" if value is None else str(value)

    def _abs_sub(match: re.Match[str]) -> str:
        return _display_path_token(match.group(0))

    text = _ABS_PATH_RE.sub(_abs_sub, text)
    for pattern, replacement in _CRED_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def display_path(value: Any) -> str:
    """Convert absolute paths to relative/basename form and redact secrets."""
    text = _redact(value)
    if re.match(r"^[A-Za-z]:/", text.replace("\\", "/")) or text.startswith("/"):
        return _display_path_token(text)
    return text


def _esc_plain(value: Any) -> str:
    text = _redact(value)
    out = html.escape(text, quote=True)
    out = re.sub(r"(?i)javascript:", "javascript&#58;", out)
    return out


def esc(value: Any) -> str:
    return _esc_plain(value)


def _json_safe_str(value: Any) -> str:
    return _esc_plain(value)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def validate_acceptance(acceptance: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(acceptance, Mapping):
        return ["acceptance_root_not_object"]
    for key in REQUIRED_ACCEPTANCE_KEYS:
        if key not in acceptance:
            errors.append(f"missing:{key}")
    if acceptance.get("schema_version") != ACCEPTANCE_SCHEMA_VERSION:
        errors.append("schema_version_mismatch")
    if acceptance.get("overall") not in ("T1_OFFLINE_PASS", "T1_BLOCKED", "T1_PARTIAL"):
        errors.append("overall_invalid")
    if not isinstance(acceptance.get("exit_code"), int) or isinstance(
        acceptance.get("exit_code"), bool
    ):
        errors.append("exit_code_invalid")
    if not isinstance(acceptance.get("window"), Mapping):
        errors.append("window_invalid")
    if not isinstance(acceptance.get("counts"), Mapping):
        errors.append("counts_invalid")
    if not isinstance(acceptance.get("inputs"), Mapping):
        errors.append("inputs_invalid")
    if not isinstance(acceptance.get("generated_at"), str):
        errors.append("generated_at_invalid")
    if not isinstance(acceptance.get("evidence_manifest_path"), str):
        errors.append("evidence_manifest_path_invalid")
    cells = acceptance.get("cells")
    if not isinstance(cells, list) or len(cells) != 6:
        errors.append("cells_not_6")
        return errors
    pairs: list[tuple[Any, Any]] = []
    for idx, cell in enumerate(cells):
        if not isinstance(cell, Mapping):
            errors.append(f"cell[{idx}]_not_object")
            continue
        for key in CELL_REQUIRED_KEYS:
            if key not in cell:
                errors.append(f"cell[{idx}]:missing:{key}")
        if cell.get("status") not in (
            "PASS", "BLOCK", "FAIL", "UNKNOWN", "ENV_ERROR"
        ):
            errors.append(f"cell[{idx}]:status_invalid")
        if not isinstance(cell.get("checks"), list):
            errors.append(f"cell[{idx}]:checks_invalid")
        if not isinstance(cell.get("blocking_rules"), list):
            errors.append(f"cell[{idx}]:blocking_rules_invalid")
        if not isinstance(cell.get("warnings"), list):
            errors.append(f"cell[{idx}]:warnings_invalid")
        if not isinstance(cell.get("shadow"), Mapping):
            errors.append(f"cell[{idx}]:shadow_invalid")
        if not isinstance(cell.get("attribution"), Mapping):
            errors.append(f"cell[{idx}]:attribution_invalid")
        pairs.append((cell.get("strategy_id"), cell.get("target")))
    if tuple(pairs) != EXPECTED_CELL_PAIRS:
        errors.append("cells_order_or_pairs_mismatch")
    return errors


def _status_badge(status: Any, label: str | None = None) -> str:
    key = str(status or "UNKNOWN")
    zh = label if label is not None else STATUS_ZH.get(key, key)
    css = re.sub(r"[^a-z0-9_-]", "", key.lower()) or "unknown"
    return (
        f'<span class="badge badge-{css}">'
        f'<span aria-hidden="true">●</span> {esc(zh)}</span>'
    )


def _table_html(headers: list[str], rows: list[list[str]], table_class: str = "") -> str:
    out = [f'<table class="data {esc(table_class)}">', "<thead><tr>"]
    for h in headers:
        out.append(f"<th>{esc(h)}</th>")
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        for cell in row:
            out.append(f"<td>{cell}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def _cell_lookup(acceptance: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
    out: dict[tuple[str, str], Mapping[str, Any]] = {}
    for cell in _as_list(acceptance.get("cells")):
        if isinstance(cell, Mapping):
            out[(str(cell.get("strategy_id")), str(cell.get("target")))] = cell
    return out


def _primary_cause(cell: Mapping[str, Any]) -> str:
    rules = _as_list(cell.get("blocking_rules"))
    for rule in rules:
        if isinstance(rule, Mapping):
            code = rule.get("rule_id") or rule.get("code") or ""
            severity = rule.get("severity") or ""
            if code:
                return f"{severity} {code}".strip()
    shadow = _as_mapping(cell.get("shadow"))
    if cell.get("status") == "UNKNOWN" and shadow.get("reason"):
        return str(shadow.get("reason"))
    attr = _as_mapping(cell.get("attribution"))
    primary = attr.get("primary")
    if primary:
        return str(primary)
    return str(cell.get("status") or "UNKNOWN")


OVERALL_BADGE_ZH = {
    "T1_OFFLINE_PASS": "T1 离线验收通过（不代表正式 W5 结论）",
    "T1_BLOCKED": "存在阻断，请看⑥",
    "T1_PARTIAL": "部分完成：影子待切片或待 T2",
}


def _render_top_card(acceptance: Mapping[str, Any]) -> str:
    overall = str(acceptance.get("overall"))
    overall_zh = str(acceptance.get("overall_zh") or "")
    counts = _as_mapping(acceptance.get("counts"))
    exit_code = acceptance.get("exit_code")
    window = _as_mapping(acceptance.get("window"))
    stages = _as_mapping(acceptance.get("t1_stages"))
    html_parts = [
        '<section id="conclusion-card" class="card top-card">',
        "<h1>10 秒结论卡</h1>",
        f'<p class="big-badge">{_status_badge(overall, OVERALL_BADGE_ZH.get(overall))}</p>',
        f'<p class="overall-zh">{esc(overall_zh or STATUS_ZH.get(overall, overall))}</p>',
        '<div class="counts">',
    ]
    count_labels = (
        ("total", "总格数"),
        ("pass", "通过"),
        ("block", "阻断"),
        ("fail", "失败"),
        ("unknown", "未知/待补"),
        ("env_error", "环境错误"),
        ("warnings", "警告"),
    )
    for key, label in count_labels:
        val = counts.get(key, 0)
        html_parts.append(
            f'<div class="count-card"><div class="count-num">{esc(val)}</div>'
            f'<div class="count-lbl">{esc(label)}</div></div>'
        )
    html_parts.append("</div>")
    html_parts.append(
        f'<p><strong>退出码：</strong>{esc(EXIT_CODE_ZH.get(exit_code, "未知退出码"))}</p>'
    )
    html_parts.append(f'<p class="disclosure">{esc(QMT_PENDING_LINE)}</p>')
    html_parts.append(f'<p class="disclosure">{esc(NOT_FORMAL_W5)}</p>')
    html_parts.append(
        f'<p><strong>生成时间（审计出处）：</strong>{esc(acceptance.get("generated_at"))}；'
        f'<strong>套件：</strong>{esc(acceptance.get("suite_id"))}；'
        f'<strong>基线：</strong>{esc(acceptance.get("run_baseline_commit", "UNKNOWN"))}</p>'
    )
    html_parts.append(
        f'<p><strong>窗口：</strong>{esc(window.get("start"))} ~ {esc(window.get("end"))}</p>'
    )
    html_parts.append(
        f'<p class="stage-note"><strong>T1-A：</strong>{esc(stages.get("t1_a", T1_A_SCOPE))}</p>'
    )
    html_parts.append(
        f'<p class="stage-note"><strong>T1-B：</strong>{esc(stages.get("t1_b", T1_B_SCOPE))}</p>'
    )
    html_parts.append("</section>")
    return "\n".join(html_parts)


def _render_matrix(acceptance: Mapping[str, Any]) -> str:
    lookup = _cell_lookup(acceptance)
    parts = [
        f'<section id="{SECTION_IDS[0]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[0])}</h2>",
        '<table class="matrix"><thead><tr><th>策略</th><th>PTrade</th><th>QMT</th></tr></thead><tbody>',
    ]
    for sid in STRATEGY_ORDER:
        parts.append(f'<tr><th scope="row">{esc(STRATEGY_LABELS[sid])}</th>')
        for target in TARGET_ORDER:
            cell = lookup.get((sid, target), {})
            status = str(cell.get("status", "UNKNOWN"))
            css = re.sub(r"[^a-z0-9_-]", "", status.lower()) or "unknown"
            cause = _primary_cause(cell)
            parts.append(
                f'<td class="status-cell" data-strategy="{esc(sid)}" '
                f'data-target="{esc(target)}" data-status="{esc(status)}">'
                f'<span class="light light-{css}" aria-hidden="true">●</span> '
                f'<span class="cell-status">{esc(status)} · {esc(STATUS_ZH.get(status, status))}</span>'
                f'<div class="cell-cause">{esc(cause)}</div></td>'
            )
        parts.append("</tr>")
    parts.append("</tbody></table>")
    parts.append(
        '<p class="legend">图例：绿=通过（PASS），红=阻断（BLOCK），'
        "橙=失败（FAIL），黄=未知/待补（UNKNOWN），灰=环境错误（ENV_ERROR）；"
        "状态同时以文字和图形标注，不仅依赖颜色。</p>"
    )
    parts.append(
        '<p class="legend">PTrade 影子：需 T1-B 冻结离线切片；QMT 真平台：'
        "待 T2 真平台对账（本报告仅静态检查）；退出码口径：0/1/2/3。</p>"
    )
    parts.append("</section>")
    return "\n".join(parts)


def _render_artifacts(
    acceptance: Mapping[str, Any], tables: Mapping[str, list[dict[str, str]]]
) -> str:
    lookup = _cell_lookup(acceptance)
    rows: list[list[str]] = []
    for sid, target in EXPECTED_CELL_PAIRS:
        cell = lookup.get((sid, target), {})
        art = cell.get("artifact_path")
        sha = str(cell.get("artifact_sha256") or "")
        art_cell = (
            f'<code title="{esc(sha)}">{esc(art) if art else "—"}</code>'
            f'<div class="mono small" title="{esc(sha)}">{esc(sha[:16] + "…" if sha else "—")}</div>'
        )
        rows.append([
            esc(STRATEGY_LABELS[sid]),
            esc(TARGET_LABELS[target]),
            art_cell,
            esc(cell.get("artifact_bytes", "")),
            esc(cell.get("artifact_encoding", "")),
            f'<code>{esc(cell.get("run_card_path") or "—")}</code>',
            f'<code>{esc(cell.get("source_import_report_path") or "—")}</code>',
            f'<code>{esc(cell.get("stdout_path") or "—")}</code> / '
            f'<code>{esc(cell.get("stderr_path") or "—")}</code>',
        ])
    parts = [
        f'<section id="{SECTION_IDS[1]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[1])}</h2>",
        "<details open><summary>每格产物与哈希</summary>",
        _table_html(
            [
                "策略", "平台", "产物路径（SHA-256 完整值见 title）", "字节",
                "编码", "run_card", "source_import_report", "stdout / stderr",
            ],
            rows,
        ),
        "</details>",
    ]
    inputs = _as_mapping(acceptance.get("inputs"))
    sources = _as_list(inputs.get("strategy_sources"))
    if sources:
        src_rows: list[list[str]] = []
        for item in sources:
            if not isinstance(item, Mapping):
                continue
            src_rows.append([
                esc(item.get("id")),
                f'<code>{esc(item.get("path"))}</code>',
                esc(item.get("raw_bytes", "")),
                f'<code title="{esc(item.get("raw_sha256"))}">{esc(str(item.get("raw_sha256", ""))[:16])}</code>',
                f'<code title="{esc(item.get("lf_sha256"))}">{esc(str(item.get("lf_sha256", ""))[:16])}</code>',
                f'<code title="{esc(item.get("suite_sha256"))}">{esc(str(item.get("suite_sha256", ""))[:16])}</code>',
                esc("匹配" if item.get("match") else "不一致"),
            ])
        parts.append("<details><summary>三源策略哈希与套件冻结值对照</summary>")
        parts.append(
            _table_html(
                ["策略 id", "源路径", "字节", "raw SHA-256", "LF SHA-256", "套件冻结 SHA-256", "对照"],
                src_rows,
            )
        )
        parts.append("</details>")
    art_table = tables.get("artifacts") if isinstance(tables, Mapping) else None
    if art_table:
        arows = [
            [
                esc(r.get("strategy_id")), esc(r.get("target")), esc(r.get("role")),
                f'<code>{esc(r.get("rel_path"))}</code>', esc(r.get("bytes")),
                f'<code title="{esc(r.get("sha256"))}">{esc(str(r.get("sha256", ""))[:16])}</code>',
                esc(r.get("encoding")), esc(r.get("note")),
            ]
            for r in art_table
            if isinstance(r, Mapping)
        ]
        parts.append("<details><summary>证据文件角色清单（artifacts.csv）</summary>")
        parts.append(
            _table_html(
                ["策略", "平台", "角色", "相对路径", "字节", "SHA-256", "编码", "备注"],
                arows,
            )
        )
        parts.append("</details>")
    parts.append("</section>")
    return "\n".join(parts)


def _render_checks(acceptance: Mapping[str, Any]) -> str:
    lookup = _cell_lookup(acceptance)
    rows: list[list[str]] = []
    qmt_warn_rows: list[list[str]] = []
    for sid, target in EXPECTED_CELL_PAIRS:
        cell = lookup.get((sid, target), {})
        for chk in _as_list(cell.get("checks")):
            if not isinstance(chk, Mapping):
                continue
            status = str(chk.get("status", "UNKNOWN"))
            rule_ids = ", ".join(str(x) for x in _as_list(chk.get("rule_ids")))
            locations = ", ".join(str(x) for x in _as_list(chk.get("locations")))
            messages = "；".join(
                str(x) for x in (_as_list(chk.get("messages")) or _as_list(chk.get("warnings")))
            )
            rows.append([
                esc(STRATEGY_LABELS.get(sid, sid)),
                esc(TARGET_LABELS.get(target, target)),
                f'<code>{esc(chk.get("check_id"))}</code>',
                esc(chk.get("label_zh")),
                _status_badge(status),
                esc("是" if chk.get("blocking") else "否"),
                f"<code>{esc(rule_ids or '—')}</code>",
                f"<code>{esc(locations or '—')}</code>",
                esc(messages or chk.get("summary") or "—"),
            ])
            if target == "qmt" and str(chk.get("check_id")) in (
                "T1-QMT-WARN-T1", "T1-QMT-REAL"
            ):
                qmt_warn_rows.append([
                    esc(STRATEGY_LABELS.get(sid, sid)),
                    f'<code>{esc(chk.get("check_id"))}</code>',
                    _status_badge(status),
                    esc(messages or chk.get("summary") or "—"),
                ])
    parts = [
        f'<section id="{SECTION_IDS[2]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[2])}</h2>",
        _table_html(
            [
                "策略", "平台", "检查项", "中文标签", "状态", "阻断", "规则码",
                "位置", "说明",
            ],
            rows,
        ),
    ]
    parts.append("<details open><summary>QMT 八 WARN 与 T+1 披露（静态参照，不宣称真机复测）</summary>")
    if qmt_warn_rows:
        parts.append(
            _table_html(["策略", "检查项", "状态", "说明"], qmt_warn_rows)
        )
    else:
        parts.append("<p>未生成 QMT WARN/T+1 记录（UNKNOWN/未生成）。</p>")
    parts.append("</details>")
    parts.append("</section>")
    return "\n".join(parts)


def _render_trades(tables: Mapping[str, list[dict[str, str]]]) -> str:
    trades = tables.get("trades_compare") if isinstance(tables, Mapping) else None
    signals = tables.get("signals_compare") if isinstance(tables, Mapping) else None
    parts = [
        f'<section id="{SECTION_IDS[3]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[3])}</h2>",
    ]
    if trades:
        rows = [
            [
                esc(r.get("strategy_id")), esc(r.get("row_index")),
                esc(r.get("datetime")), esc(r.get("code")), esc(r.get("action")),
                esc(r.get("volume")), esc(r.get("price")), esc(r.get("commission")),
                esc(r.get("tax")), esc(r.get("pnl")), esc(r.get("amount")),
                esc(r.get("fields_diff")), _status_badge(r.get("match_status")),
                esc(r.get("reason")),
            ]
            for r in trades if isinstance(r, Mapping)
        ]
        parts.append("<details><summary>逐笔成交比对（无影子时为占位/原因行，不填假数）</summary>")
        parts.append(
            _table_html(
                [
                    "策略", "行号", "时间", "代码", "方向", "数量", "价格",
                    "佣金", "印花税", "盈亏", "金额", "差异字段", "匹配状态", "原因",
                ],
                rows,
            )
        )
        parts.append("</details>")
    else:
        parts.append("<p>逐笔信号/成交比对表未生成（UNKNOWN/未生成）。</p>")
    parts.append("<h3>信号 / 选股证据单列</h3>")
    if signals:
        srows = [
            [
                esc(r.get("strategy_id")), esc(r.get("date")),
                esc(r.get("signal_type")), esc(r.get("orig_value")),
                esc(r.get("conv_value")), _status_badge(r.get("match_status")),
                esc(r.get("reason")),
            ]
            for r in signals if isinstance(r, Mapping)
        ]
        parts.append(
            _table_html(
                ["策略", "日期", "信号类型", "原始值", "转换值", "匹配状态", "原因"],
                srows,
            )
        )
    else:
        parts.append("<p>信号比对表未生成（UNKNOWN/未生成）。</p>")
    parts.append(
        "<p class=\"note\">CANSLIM 与周频小市值结构性缺少选股清单日志（T2 另核）；"
        "tech_etf 仅在影子两端均可抽取评分排名/目标权重日志时逐日对比，否则记为 UNKNOWN。</p>"
    )
    parts.append("</section>")
    return "\n".join(parts)


def _parse_float(value: Any) -> float | None:
    """Strict float() parse (E3): any failure -> None (curve skipped, never faked)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(str(value).strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _svg_curve(nav_rows: list[Mapping[str, str]]) -> tuple[str | None, str]:
    dates: list[str] = []
    orig: list[float] = []
    conv: list[float] = []
    for row in nav_rows:
        if not isinstance(row, Mapping):
            continue
        d = str(row.get("date") or "").strip()
        o = _parse_float(row.get("orig_total_asset"))
        c = _parse_float(row.get("conv_total_asset"))
        if not d or o is None or c is None:
            return None, "净值数据含无法解析的数值（float 解析失败），不绘制曲线（UNKNOWN）"
        dates.append(d)
        orig.append(o)
        conv.append(c)
    if len(dates) < 2:
        return None, "有效净值点不足，不绘制曲线（UNKNOWN）"
    width, height, pad = 720, 260, 42
    ymin = min(min(orig), min(conv))
    ymax = max(max(orig), max(conv))
    if ymax == ymin:
        ymax = ymin + 1.0
    count = len(dates)

    def _point(idx: int, val: float) -> tuple[float, float]:
        x = pad + (width - 2 * pad) * idx / max(1, count - 1)
        y = height - pad - (height - 2 * pad) * (val - ymin) / (ymax - ymin)
        return round(x, 2), round(y, 2)

    def _poly(values: list[float]) -> str:
        return " ".join(
            f"{x:.2f},{y:.2f}"
            for x, y in (_point(i, v) for i, v in enumerate(values))
        )

    parts = [
        f'<svg role="img" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        f"<title>原策略与转换产物总资产曲线（{esc(dates[0])} ~ {esc(dates[-1])}）</title>",
        "<desc>两条折线：原策略（蓝色）与转换产物（橙色）总资产；数据来自影子导出 daily_stats.csv。</desc>",
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<line x1="{pad}" y1="{height - pad}" x2="{width - pad}" y2="{height - pad}" stroke="#94a3b8"/>',
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{height - pad}" stroke="#94a3b8"/>',
        f'<polyline fill="none" stroke="#2563eb" stroke-width="2" points="{_poly(orig)}"/>',
        f'<polyline fill="none" stroke="#ea580c" stroke-width="2" points="{_poly(conv)}"/>',
        f'<text x="{pad}" y="{height - 12}" font-size="11" fill="#475569">{esc(dates[0])}</text>',
        f'<text x="{width - pad - 60}" y="{height - 12}" font-size="11" fill="#475569">{esc(dates[-1])}</text>',
        f'<text x="{pad + 4}" y="{pad - 8}" font-size="11" fill="#475569">原策略（蓝）</text>',
        f'<text x="{pad + 100}" y="{pad - 8}" font-size="11" fill="#475569">转换产物（橙）</text>',
        "</svg>",
    ]
    return "\n".join(parts), ""


def _render_curve(
    acceptance: Mapping[str, Any], tables: Mapping[str, list[dict[str, str]]]
) -> str:
    nav = tables.get("nav_diff") if isinstance(tables, Mapping) else None
    pos = tables.get("position_diff") if isinstance(tables, Mapping) else None
    lookup = _cell_lookup(acceptance)
    parts = [
        f'<section id="{SECTION_IDS[4]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[4])}</h2>",
    ]
    data_rows = [r for r in (nav or []) if isinstance(r, Mapping)]
    svg, reason = _svg_curve(data_rows) if data_rows else (None, "")
    if svg:
        parts.append(svg)
        diffs: list[float] = []
        for r in data_rows:
            val = _parse_float(r.get("diff_pp"))
            if val is None:
                diffs = []
                break
            diffs.append(val)
        if diffs:
            max_abs = max(abs(x) for x in diffs)
            rms = math.sqrt(sum(x * x for x in diffs) / len(diffs))
            last = diffs[-1]
            parts.append(
                '<div class="summary-grid">'
                f'<div class="summary-card"><strong>最大绝对偏差（pp）</strong><div>{esc(f"{max_abs:.6f}")}</div></div>'
                f'<div class="summary-card"><strong>RMS（pp）</strong><div>{esc(f"{rms:.6f}")}</div></div>'
                f'<div class="summary-card"><strong>末日偏差（pp）</strong><div>{esc(f"{last:.6f}")}</div></div>'
                "</div>"
            )
        else:
            parts.append("<p>偏差指标解析失败（UNKNOWN），不推算。</p>")
    else:
        parts.append(
            "<p>未运行（待 T1-B 冻结切片 / T2）；不绘制假曲线。"
            + (esc(" 原因：" + reason) if reason else "")
            + "</p>"
        )
    shadow_rows: list[list[str]] = []
    for sid, target in EXPECTED_CELL_PAIRS:
        if target != "ptrade":
            continue
        cell = lookup.get((sid, target), {})
        shadow = _as_mapping(cell.get("shadow"))
        if not shadow:
            continue
        shadow_rows.append([
            esc(STRATEGY_LABELS[sid]),
            esc(shadow.get("status")),
            esc(shadow.get("reason")),
            esc(shadow.get("max_abs_pp")),
            esc(shadow.get("rms_pp")),
            esc(shadow.get("trades_diffs")),
            esc(shadow.get("nav_diffs")),
        ])
    if shadow_rows:
        parts.append(
            _table_html(
                ["策略", "影子状态", "原因", "最大绝对偏差(pp)", "RMS(pp)", "成交差异", "净值差异"],
                shadow_rows,
            )
        )
    pos_rows = [r for r in (pos or []) if isinstance(r, Mapping)]
    if pos_rows:
        diff_days = sum(
            1 for r in pos_rows
            if str(r.get("status") or "") not in ("MATCH", "WITHIN", "")
        )
        first_diff = next(
            (str(r.get("date")) for r in pos_rows if str(r.get("status") or "") not in ("MATCH", "WITHIN", "")),
            "—",
        )
        parts.append(
            f"<p>仓位/现金/持仓市值差异天数：{esc(diff_days)}；首差日期：{esc(first_diff)}。</p>"
        )
    else:
        parts.append("<p>仓位偏差摘要：UNKNOWN/未生成（待 T1-B 冻结切片 / T2）。</p>")
    parts.append("</section>")
    return "\n".join(parts)


def _render_blockers(
    acceptance: Mapping[str, Any], tables: Mapping[str, list[dict[str, str]]]
) -> str:
    lookup = _cell_lookup(acceptance)
    attr_counts = {key: 0 for key in ATTRIBUTION_ORDER}
    rows: list[list[str]] = []
    warn_rows: list[list[str]] = []
    for sid, target in EXPECTED_CELL_PAIRS:
        cell = lookup.get((sid, target), {})
        for rule in _as_list(cell.get("blocking_rules")):
            if not isinstance(rule, Mapping):
                continue
            attr = _as_mapping(rule.get("attribution"))
            primary = str(attr.get("primary") or "UNKNOWN_UPSTREAM")
            if primary in attr_counts:
                attr_counts[primary] += 1
            secondary = ", ".join(str(x) for x in _as_list(attr.get("secondary")))
            row = [
                esc(STRATEGY_LABELS.get(sid, sid)),
                esc(TARGET_LABELS.get(target, target)),
                esc(rule.get("code") or rule.get("rule_id")),
                _status_badge(rule.get("severity")),
                esc(rule.get("phase")),
                f"<code>{esc(rule.get('rule_id'))}</code>",
                esc(rule.get("location")),
                esc(rule.get("message")),
                esc(f"{primary}（{ATTRIBUTION_ZH.get(primary, primary)}）"),
                esc(secondary or "—"),
                esc("是" if rule.get("c3_followup_candidate") else "否"),
                esc(rule.get("next_action")),
            ]
            if str(rule.get("severity") or "").upper() in ("WARN", "INFO"):
                warn_rows.append([esc(rule.get("severity")), row[0], row[1], row[2], row[5], row[7]])
            else:
                rows.append(row)
        shadow = _as_mapping(cell.get("shadow"))
        if target == "ptrade" and shadow.get("status") in ("NOT_PROVIDED", "UNKNOWN", "SKIPPED_CONVERSION_BLOCK"):
            reason = str(shadow.get("reason") or shadow.get("status"))
            if reason in ("SHADOW_SLICE_NOT_PROVIDED", "SHADOW_ENGINE_ERROR"):
                rows.append([
                    esc(STRATEGY_LABELS[sid]), esc(TARGET_LABELS[target]),
                    esc(reason), _status_badge("UNKNOWN"), esc("T1-PT-SHADOW"),
                    f"<code>{esc(reason)}</code>", esc("—"),
                    esc("影子未运行或引擎错误（不掩盖、不刷绿）"),
                    esc("DATA_CALIBRATION（数据口径）"), esc("—"), esc("否"),
                    esc(cell.get("next_action")),
                ])
        if target == "qmt":
            rows.append([
                esc(STRATEGY_LABELS[sid]), esc(TARGET_LABELS[target]),
                esc("QMT_REAL_NOT_RUN_T2"), _status_badge("WARN"), esc("T1-QMT-REAL"),
                f"<code>{esc('QMT_REAL_NOT_RUN_T2')}</code>", esc("—"),
                esc("QMT 真平台未运行（待 T2 真平台对账）；仅静态检查"),
                esc("PLATFORM_CAPABILITY（平台能力）"), esc("—"), esc("否"),
                esc("待 T2 另批窗口只读核验"),
            ])
    parts = [
        f'<section id="{SECTION_IDS[5]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[5])}</h2>",
        '<div class="summary-grid">',
    ]
    for key in ATTRIBUTION_ORDER:
        parts.append(
            f'<div class="summary-card"><strong>{esc(ATTRIBUTION_ZH[key])}</strong>'
            f'<div>{esc(attr_counts[key])}</div></div>'
        )
    parts.append("</div>")
    parts.append(
        _table_html(
            [
                "策略", "平台", "代码", "严重度", "阶段", "规则码", "位置",
                "原文消息", "归因主类", "次要归因", "C3-FOLLOWUP 候选", "下一步",
            ],
            rows,
        )
    )
    blockers_table = tables.get("blockers") if isinstance(tables, Mapping) else None
    if blockers_table:
        brows = [
            [
                esc(r.get("strategy_id")), esc(r.get("target")), esc(r.get("code")),
                _status_badge(r.get("severity")), esc(r.get("phase")),
                f"<code>{esc(r.get('rule_id'))}</code>", esc(r.get("location")),
                esc(r.get("message")), esc(r.get("attribution_primary")),
                esc(r.get("attribution_secondary")),
                esc(r.get("c3_followup_candidate")), esc(r.get("next_action")),
            ]
            for r in blockers_table if isinstance(r, Mapping)
        ]
        parts.append("<details><summary>blockers.csv 定责明细</summary>")
        parts.append(
            _table_html(
                [
                    "策略", "平台", "代码", "严重度", "阶段", "规则码", "位置",
                    "消息", "归因主类", "次要归因", "C3-FOLLOWUP", "下一步",
                ],
                brows,
            )
        )
        parts.append("</details>")
    if warn_rows:
        parts.append("<details><summary>非阻断警告折叠</summary>")
        parts.append(
            _table_html(["严重度", "策略", "平台", "代码", "规则码", "消息"], warn_rows)
        )
        parts.append("</details>")
    parts.append("</section>")
    return "\n".join(parts)


def _render_repro(acceptance: Mapping[str, Any]) -> str:
    manifest = str(acceptance.get("evidence_manifest_path") or "evidence/MANIFEST-SHA256.txt")
    if acceptance.get("shadow_slice", {}).get("provided"):
        shadow_opt = " --shadow-slice <SLICE_DIR>"
    else:
        shadow_opt = " [--shadow-slice <SLICE_DIR>]"
    run_cmd = (
        "python -B scripts/item172_conversion_acceptance.py "
        "--suite config/item172_test_suite.json --out <T1_DIR>"
        + shadow_opt
        + " [--generated-at <YYYY-MM-DDTHH:MM:SSZ>]"
    )
    render_cmd = (
        "python -B scripts/item172_acceptance_report.py "
        "--acceptance <T1_DIR>/00_summary/acceptance.json "
        "--tables <T1_DIR>/tables --out <T1_DIR>/01_T1_主人可视化验收包.html "
        "--json-out <T1_DIR>/00_summary/acceptance_report.json"
    )
    verify_cmd = (
        "python -B -c \"import hashlib,pathlib; root=pathlib.Path('<T1_DIR>'); "
        "[print((hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.relative_to(root).as_posix())) "
        "for p in sorted(root.rglob('*'), key=lambda x: x.relative_to(root).as_posix()) "
        "if p.is_file() and p.relative_to(root).as_posix()!='evidence/MANIFEST-SHA256.txt']\""
    )
    host = _as_mapping(acceptance.get("host"))
    parts = [
        f'<section id="{SECTION_IDS[6]}" class="card">',
        f"<h2>{esc(SECTION_TITLES[6])}</h2>",
        "<h3>复现命令</h3>",
        f"<pre>{esc(run_cmd)}\n{esc(render_cmd)}</pre>",
        f"<p>证据清单：<code>{esc(manifest)}</code>；独立校验命令：</p>",
        f"<pre>{esc(verify_cmd)}</pre>",
        "<p><strong>运行环境：</strong>Python "
        f"{esc(host.get('python_version', 'UNKNOWN'))} / {esc(host.get('platform', 'UNKNOWN'))}</p>",
        f"<p><strong>C4a 勘误 #3 依据：</strong><code>{ERRATA3_BASIS}</code>（冻结 "
        "metric_rules identity；支持 canonical 对象与精确 METRIC_RULES_ID 字符串）。</p>",
        f"<p class=\"disclosure\">{esc(NOT_FORMAL_W5)}</p>",
        f"<p><strong>T1-A：</strong>{esc(T1_A_SCOPE)}</p>",
        f"<p><strong>T1-B：</strong>{esc(T1_B_SCOPE)}</p>",
        "<p>证据文件树与角色：见第②段与 <code>evidence/MANIFEST-SHA256.txt</code>；"
        "所有哈希可在离线环境用标准库 SHA-256 复算。</p>",
        "</section>",
    ]
    return "\n".join(parts)


_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; background: #f8fafc; color: #0f172a; line-height: 1.55; }
main { max-width: 1180px; margin: 0 auto; }
.card { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 10px; padding: 18px 20px; margin: 0 0 18px; }
h1 { font-size: 1.4rem; margin: 0 0 10px; }
h2 { font-size: 1.2rem; margin: 0 0 12px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px; }
h3 { font-size: 1rem; margin: 14px 0 8px; }
table.data, table.matrix { width: 100%; border-collapse: collapse; margin: 8px 0 12px; font-size: 0.86rem; }
th, td { border: 1px solid #cbd5e1; padding: 5px 7px; vertical-align: top; text-align: left; }
thead th { background: #f1f5f9; }
code, pre, .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
pre { background: #0f172a; color: #e2e8f0; padding: 10px 12px; border-radius: 8px; overflow-x: auto; white-space: pre-wrap; word-break: break-all; font-size: 0.8rem; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 0.78rem; border: 1px solid #94a3b8; background: #f8fafc; white-space: nowrap; }
.badge-pass { background: #dcfce7; border-color: #16a34a; color: #14532d; }
.badge-block { background: #fee2e2; border-color: #dc2626; color: #7f1d1d; }
.badge-fail { background: #ffedd5; border-color: #ea580c; color: #7c2d12; }
.badge-unknown, .badge-warn { background: #fef9c3; border-color: #ca8a04; color: #713f12; }
.badge-env_error { background: #e2e8f0; border-color: #64748b; color: #1e293b; }
.badge-t1_offline_pass { background: #dcfce7; border-color: #16a34a; color: #14532d; font-size: 1rem; }
.badge-t1_blocked { background: #fee2e2; border-color: #dc2626; color: #7f1d1d; font-size: 1rem; }
.badge-t1_partial { background: #fef9c3; border-color: #ca8a04; color: #713f12; font-size: 1rem; }
.big-badge { font-size: 1.1rem; margin: 6px 0; }
.overall-zh { font-weight: 600; }
.counts, .summary-grid { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0; }
.count-card, .summary-card { border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px 12px; min-width: 96px; background: #f8fafc; }
.count-num, .summary-card div { font-size: 1.1rem; font-weight: 700; }
.count-lbl, .summary-card strong { font-size: 0.78rem; color: #475569; }
.disclosure { background: #fff7ed; border-left: 4px solid #ea580c; padding: 6px 10px; }
.stage-note { background: #eff6ff; border-left: 4px solid #2563eb; padding: 6px 10px; }
.matrix .status-cell { min-width: 220px; }
.light { font-size: 1.15rem; }
.light-pass { color: #16a34a; }
.light-block { color: #dc2626; }
.light-fail { color: #ea580c; }
.light-unknown { color: #ca8a04; }
.light-env_error { color: #64748b; }
.cell-status { font-weight: 700; }
.cell-cause { color: #475569; font-size: 0.8rem; margin-top: 3px; }
.legend, .note { color: #475569; font-size: 0.82rem; }
details { margin: 8px 0; }
summary { cursor: pointer; font-weight: 600; }
.small { font-size: 0.75rem; color: #475569; }
@media print { body { background: #ffffff; } .card { break-inside: avoid; } details { open: open; } }
""".strip()


def _build_sections_item_counts(
    acceptance: Mapping[str, Any], tables: Mapping[str, list[dict[str, str]]]
) -> list[int]:
    cells = [c for c in _as_list(acceptance.get("cells")) if isinstance(c, Mapping)]
    checks = sum(len(_as_list(c.get("checks"))) for c in cells)
    trades = len(tables.get("trades_compare") or []) if isinstance(tables, Mapping) else 0
    signals = len(tables.get("signals_compare") or []) if isinstance(tables, Mapping) else 0
    nav = len(tables.get("nav_diff") or []) if isinstance(tables, Mapping) else 0
    blockers = sum(len(_as_list(c.get("blocking_rules"))) for c in cells)
    artifacts = len(tables.get("artifacts") or []) if isinstance(tables, Mapping) else 0
    return [6, artifacts, checks, trades + signals, nav, blockers, 1]


def build_json_report(
    acceptance: Mapping[str, Any],
    tables: Mapping[str, list[dict[str, str]]],
    *,
    rendered_at: str | None = None,
    source_acceptance_path: str = "",
    source_acceptance_sha256: str = "",
) -> dict[str, Any]:
    counts = _as_mapping(acceptance.get("counts"))
    cells_json: list[dict[str, Any]] = []
    for cell in _as_list(acceptance.get("cells")):
        if not isinstance(cell, Mapping):
            continue
        shadow = _as_mapping(cell.get("shadow"))
        attr = _as_mapping(cell.get("attribution"))
        cells_json.append(
            {
                "strategy_id": _json_safe_str(cell.get("strategy_id")),
                "strategy_name": _json_safe_str(cell.get("strategy_name")),
                "target": _json_safe_str(cell.get("target")),
                "status": _json_safe_str(cell.get("status")),
                "conversion_status": _json_safe_str(cell.get("conversion_status")),
                "shadow_status": _json_safe_str(shadow.get("status")),
                "qmt_real_status": _json_safe_str(cell.get("qmt_real_status")),
                "attribution_primary": _json_safe_str(attr.get("primary")),
                "next_action": _json_safe_str(cell.get("next_action")),
            }
        )
    item_counts = _build_sections_item_counts(acceptance, tables)
    sections = [
        {
            "id": SECTION_IDS[i],
            "title": SECTION_TITLES[i],
            "item_count": item_counts[i],
        }
        for i in range(7)
    ]
    stages = _as_mapping(acceptance.get("t1_stages"))
    report = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "source_acceptance_path": _json_safe_str(source_acceptance_path),
        "source_acceptance_sha256": _json_safe_str(source_acceptance_sha256),
        "source_acceptance_note": _json_safe_str(
            "渲染源为占位版 acceptance.json；最终版哈希见 evidence/MANIFEST-SHA256.txt"
        ),
        "generated_at": _json_safe_str(
            rendered_at if rendered_at is not None else acceptance.get("generated_at")
        ),
        "overall": _json_safe_str(acceptance.get("overall")),
        "exit_code": acceptance.get("exit_code"),
        "counts": {
            k: counts.get(k, 0)
            for k in ("total", "pass", "block", "fail", "unknown", "env_error", "warnings")
        },
        "cells": cells_json,
        "sections": sections,
        "disclosures": {
            "not_formal_w5_advisory": _json_safe_str(NOT_FORMAL_W5),
            "qmt_real_status": _json_safe_str(QMT_PENDING_LINE),
            "t1_shadow_scope": _json_safe_str(
                "T1-A: " + str(stages.get("t1_a", T1_A_SCOPE))
                + " | T1-B: " + str(stages.get("t1_b", T1_B_SCOPE))
            ),
            "t1_a_scope": _json_safe_str(stages.get("t1_a", T1_A_SCOPE)),
            "t1_b_scope": _json_safe_str(stages.get("t1_b", T1_B_SCOPE)),
            "errata3_basis": ERRATA3_BASIS,
        },
        "self_check": {"none": True},
    }
    return report


def render_report(
    acceptance: dict[str, Any],
    tables: dict[str, list[dict[str, str]]] | None = None,
    rendered_at: str | None = None,
    *,
    source_acceptance_path: str = "",
    source_acceptance_sha256: str = "",
) -> tuple[str, dict[str, Any]]:
    errors = validate_acceptance(acceptance)
    if errors:
        raise ValueError("acceptance schema invalid: " + ",".join(errors))
    safe_tables: dict[str, list[dict[str, str]]] = {}
    if isinstance(tables, Mapping):
        for name, rows in tables.items():
            safe_tables[str(name)] = [
                {str(k): ("" if v is None else str(v)) for k, v in row.items()}
                for row in _as_list(rows)
                if isinstance(row, Mapping)
            ]
    body_parts = [
        _render_top_card(acceptance),
        _render_matrix(acceptance),
        _render_artifacts(acceptance, safe_tables),
        _render_checks(acceptance),
        _render_trades(safe_tables),
        _render_curve(acceptance, safe_tables),
        _render_blockers(acceptance, safe_tables),
        _render_repro(acceptance),
    ]
    html_text = "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="zh-CN">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{CSP_CONTENT}">',
            "<title>T1 离线验收报告（7 段中文可视化）</title>",
            "<style>",
            _CSS,
            "</style>",
            "</head>",
            "<body>",
            "<main>",
            *body_parts,
            "</main>",
            "</body>",
            "</html>",
            "",
        ]
    )
    report = build_json_report(
        acceptance,
        safe_tables,
        rendered_at=rendered_at,
        source_acceptance_path=source_acceptance_path,
        source_acceptance_sha256=source_acceptance_sha256,
    )
    return html_text, report


class _TagAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.bad_attrs: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        self.tags.append(tag.lower())
        for name, _value in attrs:
            if str(name).lower().startswith("on"):
                self.bad_attrs.append(f"{tag}.{name}")

    handle_startendtag = handle_starttag


def detect_issues(html_text: str) -> list[str]:
    issues: list[str] = []
    if not isinstance(html_text, str) or not html_text:
        return ["empty_html"]
    if 'id="conclusion-card"' not in html_text:
        issues.append("missing:conclusion-card")
    for sec_id, title in zip(SECTION_IDS, SECTION_TITLES):
        if f'id="{sec_id}"' not in html_text:
            issues.append(f"missing:{sec_id}")
        if html_text.count(title) != 1:
            issues.append(f"title_count:{sec_id}:{html_text.count(title)}")
    pairs = re.findall(
        r'data-strategy="([^"]+)"\s+data-target="([^"]+)"\s+data-status="([^"]+)"',
        html_text,
    )
    if len(pairs) != 6 or tuple((a, b) for a, b, _ in pairs) != EXPECTED_CELL_PAIRS:
        issues.append(f"matrix_cells:{len(pairs)}")
    if QMT_PENDING_LINE not in html_text:
        issues.append("missing:qmt_pending")
    if 'charset="utf-8"' not in html_text.lower().replace("'", '"'):
        issues.append("missing:charset")
    if '<html lang="zh-CN">' not in html_text:
        issues.append("missing:lang")
    if "<style>" not in html_text or "</style>" not in html_text:
        issues.append("missing:inline_style")
    if f'Content-Security-Policy" content="{CSP_CONTENT}"' not in html_text:
        issues.append("csp_mismatch")
    if "default-src 'none'" not in html_text:
        issues.append("csp_missing_default_none")
    for forbidden in DISALLOWED_FORMAL_CLAIMS:
        if forbidden in html_text:
            issues.append(f"forbidden_claim:{forbidden}")
    parser = _TagAuditParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:  # noqa: BLE001
        issues.append("forbidden:unparseable_html")
    forbidden_tags = {"script", "link", "iframe", "object", "embed", "form", "base"}
    found_forbidden_tags = sorted(set(parser.tags) & forbidden_tags)
    for tag in found_forbidden_tags:
        issues.append(f"forbidden_tag:{tag}")
    if parser.bad_attrs:
        issues.append("forbidden:event_handler")
    text_patterns = (
        (r"(?i)javascript:", "javascript_scheme"),
        (r"@import", "css_import"),
        (r"(?i)url\(\s*['\"]?https?:", "css_external_url"),
        (r"fetch\(", "fetch"),
        (r"XMLHttpRequest", "xhr"),
        (r"https?://", "http_url"),
    )
    for pattern, name in text_patterns:
        if re.search(pattern, html_text):
            issues.append(f"forbidden:{name}")
    return issues


def _raw_values_check(html_text: str) -> list[str]:
    issues: list[str] = []
    for payload in _PAYLOAD_KEYS:
        if payload in html_text:
            issues.append(f"raw_payload_present:{payload[:24]}")
    if "&lt;script&gt;" not in html_text:
        issues.append("escaped_script_missing")
    if "&lt;img" not in html_text:
        issues.append("escaped_img_missing")
    return issues


def _sanitize_for_json_dump(obj: Any) -> Any:
    if isinstance(obj, str):
        return _esc_plain(obj)
    if isinstance(obj, list):
        return [_sanitize_for_json_dump(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _sanitize_for_json_dump(v) for k, v in obj.items()}
    return obj


def _write_json(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    data_bytes = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data_bytes)


def _write_html(path: Path, html_text: str) -> None:
    data = html_text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def load_tables(tables_dir: Path) -> dict[str, list[dict[str, str]]]:
    tables: dict[str, list[dict[str, str]]] = {}
    if not tables_dir.is_dir():
        return tables
    for path in sorted(tables_dir.glob("*.csv")):
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                tables[path.stem] = [
                    {str(k): ("" if v is None else str(v)) for k, v in row.items() if k is not None}
                    for row in reader
                ]
        except (OSError, UnicodeDecodeError, csv.Error):
            tables[path.stem] = []
    return tables


def build_sample_acceptance() -> dict[str, Any]:
    payloads = list(_PAYLOAD_KEYS)

    def _cell(sid: str, target: str, status: str, idx: int) -> dict[str, Any]:
        name_map = {
            "canslim": "CANSLIM突破成长选股策略",
            "weekly_smallcap": "周频小市值成长动量（三层止损）",
            "tech_etf": "tech_etf_mvo_rotation_quantstudio",
        }
        shadow_status = (
            "NOT_PROVIDED" if target == "ptrade" and status == "UNKNOWN"
            else ("PASS" if target == "ptrade" and status == "PASS" else "NOT_APPLICABLE")
        )
        checks = [
            {
                "check_id": "T1-CONV",
                "label_zh": "转换执行与产物",
                "status": "PASS" if status != "BLOCK" else "BLOCK",
                "blocking": True,
                "rule_ids": [] if status != "BLOCK" else ["PORTABILITY-SYNTAX"],
                "locations": [] if status != "BLOCK" else [f"line 12, col 4 {payloads[idx % len(payloads)]}"],
                "messages": [] if status != "BLOCK" else [f"f-string 双轨门 {payloads[(idx + 1) % len(payloads)]}"],
                "warnings": [f"警告 & 引号 ' \" {payloads[(idx + 2) % len(payloads)]}"],
                "summary": f"转换摘要 {payloads[(idx + 3) % len(payloads)]}",
            }
        ]
        blocking_rules: list[dict[str, Any]] = []
        if status == "BLOCK":
            blocking_rules.append(
                {
                    "code": "PORTABILITY-SYNTAX",
                    "severity": "BLOCK",
                    "phase": "T1-PT-SYNTAX-DUAL",
                    "rule_id": "PORTABILITY-SYNTAX",
                    "location": "line 12, col 4",
                    "message": f"f-string 在 3.5 轨不兼容 {payloads[(idx + 4) % len(payloads)]}",
                    "attribution": {
                        "primary": "CONVERSION_FRAMEWORK",
                        "secondary": ["STRATEGY_SOURCE"],
                        "rationale": "源策略 f-string 透传触发 F-1 双轨门；按 U-CONV-25 走 C3-FOLLOWUP",
                    },
                    "c3_followup_candidate": True,
                    "next_action": "另案 C3-FOLLOWUP 修复后复跑 T1",
                }
            )
        elif status == "UNKNOWN":
            blocking_rules.append(
                {
                    "code": "SHADOW_SLICE_NOT_PROVIDED",
                    "severity": "UNKNOWN",
                    "phase": "T1-PT-SHADOW",
                    "rule_id": "SHADOW_SLICE_NOT_PROVIDED",
                    "location": "",
                    "message": "冻结切片未提供，PTrade 影子未运行",
                    "attribution": {
                        "primary": "DATA_CALIBRATION",
                        "secondary": [],
                        "rationale": "T1-A 零历史库立跑；影子待 T1-B 冻结切片",
                    },
                    "c3_followup_candidate": False,
                    "next_action": "补齐冻结切片后以新 --out 目录复跑 T1-B",
                }
            )
        return {
            "strategy_id": sid,
            "strategy_name": name_map[sid] + f" {payloads[idx % len(payloads)]}",
            "source_path": f"quantstudio/backtest/strategies/{name_map[sid]}.py",
            "source_sha256": f"{idx + 1}" * 64,
            "target": target,
            "tool_strategy_id": name_map[sid].replace("_quantstudio", ""),
            "stage": "STATIC_VALIDATED",
            "status": status,
            "conversion_status": "PASS" if status != "BLOCK" else "BLOCK",
            "checks": checks,
            "blocking_rules": blocking_rules,
            "warnings": [f"示例警告 {payloads[idx % len(payloads)]}"],
            "artifact_path": f"{sid}/{target}/artifact.py {payloads[idx % len(payloads)]}",
            "artifact_sha256": f"{idx % 9 + 1}" * 64,
            "artifact_bytes": 1234 + idx,
            "artifact_encoding": "gbk" if target == "qmt" else "utf-8",
            "run_card_path": f"{sid}/{target}/run_card.json",
            "source_import_report_path": None if status == "BLOCK" else f"{sid}/{target}/source_import_report.json",
            "stdout_path": f"{sid}/{target}/stdout.txt",
            "stderr_path": f"{sid}/{target}/stderr.txt",
            "shadow": {
                "status": shadow_status,
                "reason": "SHADOW_SLICE_NOT_PROVIDED" if shadow_status == "NOT_PROVIDED" else (
                    "影子通过" if shadow_status == "PASS" else "QMT 不适用影子"
                ),
                "compare": None,
                "max_abs_pp": "0" if shadow_status == "PASS" else None,
                "rms_pp": "0" if shadow_status == "PASS" else None,
                "trades_diffs": 0 if shadow_status == "PASS" else None,
                "nav_diffs": 0 if shadow_status == "PASS" else None,
            },
            "qmt_real_status": "NOT_RUN_PENDING_T2",
            "qmt_numeric_shadow": "NOT_APPLICABLE",
            "attribution": {
                "primary": "CONVERSION_FRAMEWORK" if status == "BLOCK" else (
                    "DATA_CALIBRATION" if status == "UNKNOWN" else "UNKNOWN_UPSTREAM"
                ),
                "secondary": ["STRATEGY_SOURCE"] if status == "BLOCK" else [],
                "rationale": f"示例归因 {payloads[idx % len(payloads)]}",
            },
            "next_action": "按归因处理后以新 --out 目录复跑；不得调阈值刷绿",
        }

    cells = [
        _cell("canslim", "ptrade", "BLOCK", 0),
        _cell("canslim", "qmt", "PASS", 1),
        _cell("weekly_smallcap", "ptrade", "UNKNOWN", 2),
        _cell("weekly_smallcap", "qmt", "PASS", 3),
        _cell("tech_etf", "ptrade", "PASS", 4),
        _cell("tech_etf", "qmt", "PASS", 5),
    ]
    counts = {
        "total": 6, "pass": 3, "block": 1, "fail": 0,
        "unknown": 2, "env_error": 0, "warnings": 6,
    }
    return {
        "schema_version": ACCEPTANCE_SCHEMA_VERSION,
        "tool_version": "item172-c4b-t1-v1",
        "label": "P0_SYNTHETIC_SMOKE（脱敏样本离线自检，非真实 T1 结果）",
        "formal_w5_pass": False,
        "suite_id": "item172_c4a_test_suite_v1",
        "suite_baseline_commit": "a2d2d7376a1a36a7e4a12f78c77629024899cc3b",
        "run_baseline_commit": "91d2ce4942d29bf1de5877da23bb3399c38aef8c",
        "window": {"start": "2026-07-01", "end": "2026-07-31"},
        "generated_at": "2026-12-30T00:00:00Z",
        "host": {"python_version": "3.11.9", "platform": "win32"},
        "shadow_slice": {
            "provided": False, "backup_id": None, "wal_closed": None,
            "db_sha256": None, "window_match": None,
        },
        "t1_stages": {
            "t1_a": T1_A_SCOPE,
            "t1_b": T1_B_SCOPE,
            "current_mode": "T1-A",
        },
        "cells": cells,
        "overall": "T1_BLOCKED",
        "overall_zh": "T1 离线验收：存在阻断（见⑥定责单）；正式 W5 结论须待 T2 真平台对账",
        "exit_code": 1,
        "counts": counts,
        "inputs": {
            "suite_path": "config/item172_test_suite.json",
            "suite_sha256": "a" * 64,
            "suite_bytes": 5374,
            "extra": {},
            "strategy_sources": [
                {
                    "id": "canslim", "path": "quantstudio/backtest/strategies/CANSLIM突破成长选股策略.py",
                    "raw_bytes": 21181, "raw_sha256": "1" * 64, "lf_sha256": "2" * 64,
                    "suite_sha256": "2" * 64, "match": True,
                }
            ],
        },
        "evidence_manifest_path": "evidence/MANIFEST-SHA256.txt",
        "evidence_manifest_sha256": "",
        "inputs_readonly_verified": True,
    }


def build_sample_tables() -> dict[str, list[dict[str, str]]]:
    return {
        "cells": [],
        "checks": [],
        "artifacts": [
            {
                "strategy_id": "tech_etf", "target": "ptrade", "role": "converted_artifact",
                "rel_path": "tech_etf/ptrade/tech_etf_mvo_rotation_ptrade.py", "bytes": "1234",
                "sha256": "a" * 64, "encoding": "utf-8", "bom": "False",
                "line_endings": "lf", "note": "<script>alert(1)</script>",
            }
        ],
        "blockers": [],
        "trades_compare": [
            {
                "strategy_id": "tech_etf", "row_index": "0", "datetime": "2026-07-01 09:35:00",
                "code": "510300.SH", "action": "buy", "volume": "100", "price": "4.000",
                "commission": "5.0", "tax": "0", "pnl": "0", "amount": "400",
                "fields_diff": "", "match_status": "MATCH", "reason": "",
            }
        ],
        "nav_diff": [],
        "position_diff": [],
        "signals_compare": [
            {
                "strategy_id": "canslim", "date": "2026-07-01", "signal_type": "selection",
                "orig_value": "", "conv_value": "", "match_status": "UNKNOWN",
                "reason": "结构性缺选股日志（T2 另核）",
            }
        ],
    }


def samples() -> tuple[dict[str, Any], dict[str, list[dict[str, str]]]]:
    return build_sample_acceptance(), build_sample_tables()


def _sample_check(out_html: Path, out_json: Path | None) -> int:
    acceptance, tables = samples()
    try:
        html_text, report = render_report(
            acceptance,
            tables,
            rendered_at="2026-12-30T00:00:00Z",
            source_acceptance_path="00_summary/acceptance.json",
            source_acceptance_sha256="b" * 64,
        )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: sample render failed ({type(exc).__name__})\n")
        return 1
    issues = detect_issues(html_text)
    issues.extend(_raw_values_check(html_text))
    for forbidden in DISALLOWED_FORMAL_CLAIMS:
        if forbidden in json.dumps(report, ensure_ascii=False):
            issues.append(f"forbidden_report_claim:{forbidden}")
    if report.get("schema_version") != SCHEMA_VERSION:
        issues.append("report_schema_mismatch")
    if report.get("tool_version") != TOOL_VERSION:
        issues.append("report_tool_mismatch")
    if len(report.get("sections", [])) != 7:
        issues.append("report_sections_not_7")
    if len(report.get("cells", [])) != 6:
        issues.append("report_cells_not_6")
    if issues:
        sys.stderr.write("ERROR: sample-check failed: " + ",".join(issues) + "\n")
        return 1
    _write_html(out_html, html_text)
    if out_json is not None:
        _write_json(out_json, report)
    return 0


class _ArgParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401
        raise ValueError(f"argument error: {message}")

    def exit(self, status: int = 0, message: str | None = None) -> None:
        if status == 0:
            raise SystemExit(0)
        raise ValueError("argument error")


def _build_parser() -> _ArgParser:
    p = _ArgParser(prog="item172_acceptance_report.py", add_help=True)
    p.add_argument("--acceptance", default=None)
    p.add_argument("--tables", default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--json-out", default=None)
    p.add_argument("--sample-check", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 3
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: {exc}\n")
        return 3
    out_html = Path(args.out)
    out_json = Path(args.json_out) if args.json_out else None
    if args.sample_check:
        try:
            return _sample_check(out_html, out_json)
        except OSError as exc:
            sys.stderr.write(f"ERROR: write failed ({type(exc).__name__})\n")
            return 3
    if not args.acceptance or not args.tables:
        sys.stderr.write("ERROR: --acceptance and --tables are required without --sample-check\n")
        return 3
    acceptance_path = Path(args.acceptance)
    tables_dir = Path(args.tables)
    if not acceptance_path.is_file() or not tables_dir.is_dir():
        sys.stderr.write("ERROR: acceptance file or tables directory missing\n")
        return 3
    try:
        raw = acceptance_path.read_bytes()
        acceptance = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        sys.stderr.write("ERROR: acceptance JSON unreadable or invalid\n")
        return 3
    errors = validate_acceptance(acceptance)
    if errors:
        sys.stderr.write("ERROR: acceptance schema invalid: " + ",".join(errors) + "\n")
        return 3
    tables = load_tables(tables_dir)
    try:
        html_text, report = render_report(
            acceptance,
            tables,
            rendered_at=None,
            source_acceptance_path=acceptance_path.name,
            source_acceptance_sha256=hashlib.sha256(raw).hexdigest(),
        )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: render failed ({type(exc).__name__})\n")
        return 3
    issues = detect_issues(html_text)
    if issues:
        sys.stderr.write("ERROR: rendered HTML failed self-check: " + ",".join(issues) + "\n")
        return 3
    try:
        _write_html(out_html, html_text)
        if out_json is not None:
            _write_json(out_json, report)
    except OSError as exc:
        sys.stderr.write(f"ERROR: write failed ({type(exc).__name__})\n")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
