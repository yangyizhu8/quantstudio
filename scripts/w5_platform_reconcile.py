# -*- coding: utf-8 -*-
"""Item 172 C4a · W5 dual-end reconciliation CLI (PTrade primary; QMT diagnostic only).

Exit codes:
    0 PASS | 1 FAIL | 2 UNKNOWN/BLOCKED | 3 input/environment error

Reads local backtest exports + platform exports + frozen params + suite config;
never modifies inputs; writes only into a new/empty ``--out`` directory.
Only the Python standard library is used; ``scripts/ptrade_log_parse.py`` is
imported read-only for platform Log.txt parsing and code normalization.

``tech_etf`` log extractor (K-2):
    The same function ``extract_tech_etf_log`` parses both local stderr lines
    (``HH:MM:SS LEVEL quantstudio.backtest.ptrade_api: [sid] ...``) and platform
    Log.txt lines (``YYYY-MM-DD HH:MM:SS - INFO - [sid] ...``). Bare ``[sid]``
    lines are accepted for compatibility only; ``[sid]`` must equal
    ``tech_etf_mvo_rotation``. ``委托失败:`` intentionally also matches the
    strategy's sell-side ``清仓委托失败:`` line (documented conservative block).
    ``top_n`` must be bound to frozen parameters (and local config.csv when the
    column exists), never to a hard-coded default.

CANSLIM / weekly three-layer strategies structurally lack selection evidence:
``extract_selection_evidence`` returns status UNKNOWN with reason
``NO_SELECTION_EVIDENCE_STRUCTURAL``; the formal verdict can never be PASS.

Metric rules (K-3) are recomputed on both ends from daily_stats/trades using the
frozen rules aligned with ``quantstudio/backtest/ptrade_metrics.py``; self-reported
metrics (``ptrade_metrics.json`` / platform ``summary.json``) are display-only.

``generated_at`` in ``verdict.json`` is an audit provenance timestamp only: it
is recorded and never participates in the verdict/threshold computation. For
deterministic tests either inject a fixed value with ``--generated-at
YYYY-MM-DDTHH:MM:SSZ`` or exclude that field when comparing ``verdict.json``.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ptrade_log_parse  # noqa: E402  (read-only import)
from quantstudio.strategy_compiler.validators import w5_acceptance as w5a  # noqa: E402

TOOL_VERSION = "item172-c4a-v1"
CASE_SCHEMA_VERSION = w5a.CASE_SCHEMA_VERSION
REPORTER_VERSION = "item172-c4a-v1"

TECH_ETF_SID = "tech_etf_mvo_rotation"
DEFAULT_TOP_N = None  # never silently default; must be bound to frozen params

_DEC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_UINT_RE = re.compile(r"^\d+$")

# K-2 optional logger prefix patterns (local stderr + platform Log.txt).
_PREFIX_RE = (
    r"(?:(?:\d{2}:\d{2}:\d{2}\s+[A-Za-z]+\s+[A-Za-z0-9_.]+:\s+)"
    r"|(?:\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+-\s+[A-Za-z]+\s+-\s+))?"
)
_CODE_PAT = r"(?P<code>\d{6}\.(?:SS|SZ|SH|BJ))"
_RANK_LINE_RE = re.compile(
    r"^" + _PREFIX_RE + r"\[(?P<sid>[^\]]+)\]\s+(?P<date>\d{4}-\d{2}-\d{2})\s+"
    r"评分排名:\s*(?P<items>.+?)\s*$"
)
_RANK_ITEM_RE = re.compile(
    r"^(?P<code>\d{6}\.(?:SS|SZ|SH|BJ))=(?P<score>-?\d+\.\d{3})$"
)
_WEIGHT_LINE_RE = re.compile(
    r"^" + _PREFIX_RE + r"\[(?P<sid>[^\]]+)\]\s+调仓:\s+"
    + _CODE_PAT
    + r"\s+目标权重\s+(?P<weight>-?\d+\.\d{3})\s+市值\s+(?P<mv>-?\d+(?:\.\d+)?)\s*$"
)
_OTHER_MARKERS = (
    "委托失败:",
    "MVO 回退等权:",
    "MACD死叉，权重减半 ->",
    "组合总仓位收紧至",
    "清仓:",
)
_TARGET_MARKERS = ("评分排名:", "调仓:", "委托失败:", "MVO 回退等权:", "MACD死叉，权重减半 ->", "组合总仓位收紧至", "清仓:")

DEFAULT_ADAPTERS = {
    "allowed_files": {
        "log": ["Log.txt"],
        "trades_csv": ["trades.csv", "成交明细.csv", "委托成交明细.csv"],
        "daily_csv": ["daily.csv", "净值曲线.csv", "每日净值.csv"],
        "summary_json": ["summary.json"],
    },
    "trades_columns": {
        "time": ["time", "datetime", "成交时间"],
        "code": ["code", "证券代码", "股票代码"],
        "side": ["side", "direction", "买卖方向", "操作"],
        "price": ["price", "成交价", "成交价格"],
        "qty": ["qty", "volume", "成交数量", "数量"],
        "amount": ["amount", "成交金额"],
        "fee": ["fee", "费用", "手续费", "佣金"],
        "pnl": ["pnl", "盈亏", "已实现盈亏"],
        "status": ["status", "状态"],
    },
    "trades_required": ["time", "code", "side", "price", "qty"],
    "daily_columns": {
        "date": ["date", "日期"],
        "equity": ["equity", "total_asset", "组合净值", "总资产"],
        "benchmark": ["benchmark", "基准", "基准点位"],
    },
    "daily_required": ["date", "equity"],
}

EXPECTED_THRESHOLDS = {
    "selection_symmetric_diff": 0,
    "selection_order_errors": 0,
    "weight_exact_at_decision_precision": True,
    "curve_max_abs_pp": "0.01",
    "curve_rms_pp": "0.005",
    "metric_pct_abs_pp": "0.01",
    "sharpe_abs": "0.01",
    "trades_diff": 0,
}
EXPECTED_EXIT_CODES = {"PASS": 0, "FAIL": 1, "UNKNOWN": 2, "INPUT_ERROR": 3}
EXPECTED_STRATEGY_IDS = ("canslim", "weekly_smallcap", "tech_etf")
LOCAL_SELF_REPORTED_KEYS = (
    "strategy_return_pct",
    "excess_return_pct",
    "max_drawdown_pct",
    "annual_return_pct",
    "win_rate_pct",
    "sharpe_ratio",
    "trade_days",
    "start_date",
    "end_date",
)


class InputError(Exception):
    """Input/environment error -> CLI exit 3 (no half-written output)."""


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _is_mapping(v: Any) -> bool:
    return isinstance(v, Mapping)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_iso_date(v: Any) -> bool:
    if not isinstance(v, str) or not _DATE_RE.fullmatch(v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _is_hex64(v: Any) -> bool:
    return isinstance(v, str) and bool(_HEX64_RE.fullmatch(v))


def _parse_dec(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, str):
        s = v.strip()
        if not s or not _DEC_RE.fullmatch(s):
            return None
        try:
            d = Decimal(s)
        except (InvalidOperation, ValueError):
            return None
        return d if d.is_finite() else None
    return None


def _parse_nonneg_int(v: Any) -> int | None:
    if _is_int(v):
        return v if v >= 0 else None
    if isinstance(v, str) and _UINT_RE.fullmatch(v.strip()):
        return int(v.strip())
    return None


def _dec_from_fraction(v: Fraction) -> Decimal:
    if v == 0:
        return Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 50
        return Decimal(v.numerator) / Decimal(v.denominator)


def _fmt_dec(d: Decimal) -> str:
    if d == 0:
        return "0"
    with localcontext() as ctx:
        ctx.prec = 50
        s = format(+d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _fmt_fraction(v: Fraction) -> str:
    return _fmt_dec(_dec_from_fraction(v))


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        if not path.exists():
            raise InputError(f"{label}: missing input file")
        if path.is_dir():
            raise InputError(f"{label}: input path is a directory")
        return path.read_bytes()
    except InputError:
        raise
    except OSError as exc:
        raise InputError(f"{label}: unreadable input file ({type(exc).__name__})") from exc


def _decode_utf8_sig(raw: bytes, label: str) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{label}: invalid UTF-8 encoding") from exc


def _load_json(raw: bytes, label: str) -> Any:
    text = _decode_utf8_sig(raw, label)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"{label}: invalid JSON") from exc


def _parse_csv(raw: bytes, label: str) -> tuple[list[str], list[list[str]]]:
    text = _decode_utf8_sig(raw, label)
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        rows = [row for row in reader]
    except csv.Error as exc:
        raise InputError(f"{label}: CSV syntax error") from exc
    if not rows:
        return [], []
    headers = rows[0]
    for idx, row in enumerate(rows[1:], start=2):
        if len(row) != len(headers):
            raise InputError(f"{label}: CSV row {idx} field count mismatch")
    return headers, rows[1:]


def _norm_side(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip().lower()
    if s in ("buy", "b", "买入"):
        return "buy"
    if s in ("sell", "s", "卖出"):
        return "sell"
    return None


def _date_prefix(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip()
    if len(s) >= 10 and _is_iso_date(s[:10]):
        return s[:10]
    return None


def _resolve_columns(
    headers: list[str],
    aliases: Mapping[str, list[str]],
    required: list[str],
    strict_unknown: bool,
) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    if len(set(headers)) != len(headers):
        errors.append("DUPLICATE_COLUMN")
    canon_for_header: dict[str, str] = {}
    for h in headers:
        matched = [canon for canon, names in aliases.items() if h in names]
        if not matched:
            if strict_unknown:
                errors.append("UNKNOWN_COLUMN")
        elif len(matched) > 1:
            errors.append("ALIAS_CONFLICT")
        else:
            canon = matched[0]
            if canon in canon_for_header:
                errors.append("DUPLICATE_ALIAS_COLUMN")
            else:
                canon_for_header[canon] = h
    for req in required:
        if req not in canon_for_header:
            errors.append("MISSING_REQUIRED_COLUMN")
    return canon_for_header, sorted(set(errors))


def _decode_log_text(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "utf-16-bom"
        except UnicodeDecodeError:
            return raw.decode("utf-16", errors="replace"), "utf-16-bom-replace"
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            return raw.decode("utf-8-sig", errors="replace"), "utf-8-sig-replace"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _split_rank_items(items_text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Return ([(raw_code, score, norm_code)], reasons)."""
    out: list[tuple[str, str, str]] = []
    reasons: list[str] = []
    items = items_text.split(", ")
    if not items or any(not it for it in items):
        return [], ["LOG_PARSE_UNKNOWN"]
    seen: set[str] = set()
    for it in items:
        m = _RANK_ITEM_RE.fullmatch(it)
        if not m:
            if "=" not in it:
                reasons.append("INVALID_CODE")
            else:
                code_part = it.split("=", 1)[0]
                if not re.fullmatch(r"\d{6}\.(?:SS|SZ|SH|BJ)", code_part):
                    reasons.append("INVALID_CODE")
                else:
                    reasons.append("SCORE_PRECISION_INVALID")
            continue
        raw_code = m.group("code")
        score = m.group("score")
        norm = ptrade_log_parse.norm_code(raw_code)
        if norm in seen:
            reasons.append("DUPLICATE_CODE")
            continue
        seen.add(norm)
        out.append((raw_code, score, norm))
    return out, sorted(set(reasons))


def extract_tech_etf_log(
    text: str,
    top_n: int = 3,
    dates: list[str] | None = None,
    expected_sid: str = TECH_ETF_SID,
    weight_decimals: int = 3,
    score_decimals: int = 3,
) -> dict[str, Any]:
    """Extract tech_etf ranking/weights from one end's log text (K-2).

    Same function used for local stderr and platform Log.txt. Fail-closed:
    malformed target lines, wrong sid, duplicate rank/weight lines, out-of-window
    dates, invalid codes, non-frozen decimals, incomplete weights, or order
    failures yield status UNKNOWN with explicit reasons.
    """
    reasons: list[str] = []
    if not _is_int(top_n) or top_n <= 0:
        reasons.append("TOP_N_INVALID")
    if weight_decimals != 3 or score_decimals != 3:
        reasons.append("DECISION_PRECISION_INVALID")
    by_date: dict[str, dict[str, Any]] = {}
    current_date: str | None = None
    line_records: list[dict[str, Any]] = []
    date_set = set(dates) if isinstance(dates, list) and all(_is_iso_date(d) for d in dates) else None
    lines = text.splitlines()
    for lineno, raw_line in enumerate(lines, start=1):
        line = raw_line.rstrip("\r\n")
        if not line:
            continue
        if not any(marker in line for marker in _TARGET_MARKERS):
            continue
        m_rank = _RANK_LINE_RE.match(line)
        if m_rank:
            sid = m_rank.group("sid")
            if sid != expected_sid:
                reasons.append("LOG_SID_MISMATCH")
                continue
            d = m_rank.group("date")
            if not _is_iso_date(d):
                reasons.append("LOG_PARSE_UNKNOWN")
                current_date = None
                continue
            if date_set is not None and d not in date_set:
                reasons.append("LOG_DATE_OUT_OF_WINDOW")
                current_date = None
                continue
            current_date = d
            if d in by_date:
                reasons.append("DUPLICATE_RANK_LINE")
                continue
            items, item_reasons = _split_rank_items(m_rank.group("items"))
            if item_reasons:
                reasons.extend(item_reasons)
            if len(items) < top_n:
                reasons.append("RANKING_INCOMPLETE")
            entry = by_date.setdefault(d, {"date": d, "markers": {}, "weights": {}, "weight_raw": {}, "weight_lines": []})
            entry["rank_line"] = lineno
            entry["ranking"] = [{"raw_code": rc, "code": nc, "score": sc} for rc, sc, nc in items]
            entry["selected"] = [nc for _, _, nc in items[:top_n]]
            entry["rank_parse_reasons"] = item_reasons
            line_records.append({"line": lineno, "kind": "rank", "date": d})
            continue
        m_weight = _WEIGHT_LINE_RE.match(line)
        if m_weight:
            sid = m_weight.group("sid")
            if sid != expected_sid:
                reasons.append("LOG_SID_MISMATCH")
                continue
            if current_date is None:
                reasons.append("LOG_PARSE_UNKNOWN")
                continue
            if current_date not in by_date:
                reasons.append("LOG_PARSE_UNKNOWN")
                continue
            raw_code = m_weight.group("code")
            norm = ptrade_log_parse.norm_code(raw_code)
            weight = m_weight.group("weight")
            entry = by_date[current_date]
            if norm in entry["weights"]:
                reasons.append("DUPLICATE_WEIGHT_LINE")
                reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
                entry["markers"]["weight_conflict"] = True
                continue
            entry["weights"][norm] = weight
            entry["weight_raw"][norm] = raw_code
            entry["weight_lines"].append(lineno)
            line_records.append({"line": lineno, "kind": "weight", "date": current_date, "code": norm})
            continue
        # marker/other target line not matching rank/weight structure
        m_any_sid = re.search(r"\[(?P<sid>[^\]]+)\]", line)
        if any(marker in line for marker in ("评分排名:", "调仓:")):
            if m_any_sid and m_any_sid.group("sid") != expected_sid:
                reasons.append("LOG_SID_MISMATCH")
            elif any(marker in line for marker in ("评分排名:",)) and "评分排名:" in line:
                # malformed ranking line / wrong score precision
                if re.search(r"\d{6}\.(?:SS|SZ|SH|BJ)=-?\d+\.\d{1,2}(?!\d)", line) or re.search(
                    r"\d{6}\.(?:SS|SZ|SH|BJ)=-?\d+\.\d{4,}", line
                ):
                    reasons.append("SCORE_PRECISION_INVALID")
                reasons.append("LOG_PARSE_UNKNOWN")
            elif "调仓:" in line:
                reasons.append("LOG_PARSE_UNKNOWN")
            else:
                reasons.append("LOG_PARSE_UNKNOWN")
            continue
        if m_any_sid and m_any_sid.group("sid") != expected_sid:
            reasons.append("LOG_SID_MISMATCH")
            continue
        if current_date is None or current_date not in by_date:
            reasons.append("LOG_PARSE_UNKNOWN")
            continue
        entry = by_date[current_date]
        if "委托失败:" in line:
            # includes 清仓委托失败: (conservative fail-closed, documented)
            entry["markers"]["order_failure"] = True
            reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
        if "MVO 回退等权:" in line:
            entry["markers"]["mvo_fallback"] = True
            entry["mvo_fallback_line"] = lineno
        if "MACD死叉，权重减半 ->" in line:
            entry["markers"]["macd_scale"] = True
        if "组合总仓位收紧至" in line:
            entry["markers"]["vol_tighten"] = True
        if "清仓:" in line and "清仓委托失败:" not in line:
            entry["markers"]["liquidate"] = True
        line_records.append({"line": lineno, "kind": "marker", "date": current_date})
    # completeness check per date
    for d, entry in by_date.items():
        selected = entry.get("selected", [])
        if not selected:
            continue
        if entry["markers"].get("weight_conflict"):
            reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
        missing_selected = [c for c in selected if c not in entry["weights"]]
        if missing_selected:
            reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
        if entry["markers"].get("order_failure"):
            reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
        if entry["markers"].get("mvo_fallback") and not entry["weights"]:
            reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
    reasons = _dedupe_list(reasons)
    return {
        "status": "OK" if not reasons else "UNKNOWN",
        "reasons": reasons,
        "top_n": top_n,
        "weight_decimals": weight_decimals,
        "score_decimals": score_decimals,
        "strategy_id": expected_sid,
        "rebalance_dates": sorted(by_date.keys()),
        "by_date": by_date,
        "line_records": line_records,
        "parse_failures": [r for r in reasons if r.startswith("LOG_")],
    }


def _dedupe_list(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def combine_tech_etf_extractions(
    local_ext: dict[str, Any],
    platform_ext: dict[str, Any],
    dates: list[str],
    trade_dates: set[str] | None = None,
    top_n: int = 3,
) -> dict[str, Any]:
    """Combine both ends' extracted evidence into aligned per-date decisions."""
    reasons: list[str] = []
    reasons.extend(local_ext.get("reasons", []))
    reasons.extend(platform_ext.get("reasons", []))
    l_by = local_ext.get("by_date", {})
    p_by = platform_ext.get("by_date", {})
    l_rebal = set(local_ext.get("rebalance_dates", []))
    p_rebal = set(platform_ext.get("rebalance_dates", []))
    rebal = sorted(l_rebal | p_rebal)
    date_set = set(dates)
    for d in rebal:
        if d not in date_set:
            reasons.append("LOG_DATE_OUT_OF_WINDOW")
        in_l = d in l_by
        in_p = d in p_by
        if not in_l or not in_p:
            reasons.append("REBALANCE_DAY_MISSING_ONE_SIDE")
        if d in l_by:
            for c in l_by[d].get("selected", []):
                if c not in l_by[d].get("weights", {}):
                    reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
        if d in p_by:
            for c in p_by[d].get("selected", []):
                if c not in p_by[d].get("weights", {}):
                    reasons.append("WEIGHT_EVIDENCE_INCOMPLETE")
    for d in sorted((trade_dates or set()) - set(rebal)):
        if d in date_set:
            reasons.append("TRADES_WITHOUT_SELECTION_LOG")
    reasons = _dedupe_list(reasons)
    ok = not reasons

    def _build(by: dict[str, Any]) -> list[list[list[str]]] | None:
        if not ok:
            return None
        out: list[list[list[str]]] = []
        for d in dates:
            if d not in by:
                out.append([])
                continue
            entry = by[d]
            selected = entry.get("selected", [])
            weights = entry.get("weights", {})
            day: list[list[str]] = []
            for code in selected:
                day.append([code, weights[code]])
            out.append(day)
        return out

    local_decisions = _build(l_by)
    platform_decisions = _build(p_by)
    return {
        "status": "OK" if ok else "UNKNOWN",
        "reasons": reasons,
        "rebalance_dates": rebal,
        "local_decisions": local_decisions,
        "platform_decisions": platform_decisions,
        "mvo_fallback_dates": sorted(
            set(
                d
                for d, e in list(l_by.items()) + list(p_by.items())
                if e.get("markers", {}).get("mvo_fallback")
            )
        ),
        "line_records": {
            "local": local_ext.get("line_records", []),
            "platform": platform_ext.get("line_records", []),
        },
    }


def extract_selection_evidence(
    strategy_id: str,
    local_log_text: str | None = None,
    platform_log_text: str | None = None,
    dates: list[str] | None = None,
    top_n: int = 0,
    trade_dates: set[str] | None = None,
) -> dict[str, Any]:
    """Selection evidence entry point for all three benchmark strategies."""
    if strategy_id in ("canslim", "weekly_smallcap"):
        return {
            "status": "UNKNOWN",
            "reason": "NO_SELECTION_EVIDENCE_STRUCTURAL",
            "reasons": ["NO_SELECTION_EVIDENCE_STRUCTURAL"],
            "evidence": "missing",
            "decisions": None,
        }
    if strategy_id != "tech_etf":
        return {
            "status": "UNKNOWN",
            "reason": "UNKNOWN_STRATEGY",
            "reasons": ["UNKNOWN_STRATEGY"],
            "evidence": "missing",
            "decisions": None,
        }
    reasons: list[str] = []
    if local_log_text is None:
        reasons.append("LOCAL_LOG_MISSING")
        local_ext = {"status": "UNKNOWN", "reasons": [], "by_date": {}, "rebalance_dates": [], "line_records": []}
    else:
        local_ext = extract_tech_etf_log(local_log_text, top_n=top_n, dates=dates)
    if platform_log_text is None:
        reasons.append("PLATFORM_LOG_MISSING")
        platform_ext = {"status": "UNKNOWN", "reasons": [], "by_date": {}, "rebalance_dates": [], "line_records": []}
    else:
        platform_ext = extract_tech_etf_log(platform_log_text, top_n=top_n, dates=dates)
    combined = combine_tech_etf_extractions(
        local_ext, platform_ext, dates or [], trade_dates=trade_dates, top_n=top_n
    )
    reasons.extend(combined["reasons"])
    reasons = _dedupe_list(reasons)
    status = "OK" if not reasons and combined["status"] == "OK" else "UNKNOWN"
    return {
        "status": status,
        "reason": reasons[0] if reasons else None,
        "reasons": reasons,
        "evidence": "explicit" if status == "OK" else "missing",
        "decisions": (
            {"local": combined["local_decisions"], "platform": combined["platform_decisions"]}
            if status == "OK"
            else None
        ),
        "detail": {
            "local_ext": local_ext,
            "platform_ext": platform_ext,
            "combined": combined,
        },
    }


def _compute_metrics_from_exports(
    daily_rows: list[dict[str, Any]] | None,
    trade_rows: list[dict[str, Any]] | None,
    initial: Fraction | None,
) -> tuple[dict[str, str], int | None, dict[str, Any]]:
    """Recompute all 8 formal metrics from daily_stats + trades using K-3 rules."""
    metrics: dict[str, str] = {}
    info: dict[str, Any] = {}
    closed_pairs: int | None = None
    if not daily_rows or initial is None or initial <= 0:
        info["reason"] = "DAILY_OR_INITIAL_MISSING"
        return metrics, closed_pairs, info
    rows = sorted(daily_rows, key=lambda r: r.get("date", ""))
    dates_ok = all(_is_iso_date(r.get("date")) for r in rows)
    if not dates_ok:
        info["reason"] = "DAILY_DATE_INVALID"
        return metrics, closed_pairs, info
    equities: list[Fraction] = []
    for r in rows:
        d = _parse_dec(r.get("equity"))
        if d is None:
            info["reason"] = "EQUITY_INVALID"
            return metrics, closed_pairs, info
        equities.append(Fraction(d))
    navs = [eq / initial for eq in equities]
    total_return = navs[-1] - 1
    metrics["total_return_pp"] = _fmt_fraction(total_return * 100)
    info["total_return_pp"] = metrics["total_return_pp"]

    bench_vals: list[Fraction] | None = []
    for r in rows:
        b = _parse_dec(r.get("benchmark")) if r.get("benchmark") is not None else None
        if b is None:
            bench_vals = None
            break
        bench_vals.append(Fraction(b))
    if bench_vals and len(bench_vals) == len(rows) and bench_vals[0] != 0:
        bench_rel = bench_vals[-1] / bench_vals[0] - 1
        metrics["excess_return_pp"] = _fmt_fraction((total_return - bench_rel) * 100)
    else:
        info["benchmark_missing"] = True

    cummax = navs[0]
    max_dd = Fraction(0)
    for nav in navs:
        if nav > cummax:
            cummax = nav
        if cummax > 0:
            dd = 1 - nav / cummax
            if dd > max_dd:
                max_dd = dd
    metrics["max_drawdown_pp"] = _fmt_fraction(max_dd * 100)

    returns: list[Fraction] = [navs[0] - 1]
    for i in range(1, len(navs)):
        prev = navs[i - 1]
        if prev == 0:
            info["reason"] = "ZERO_NAV_PREV"
            return metrics, closed_pairs, info
        returns.append(navs[i] / prev - 1)
    n = len(returns)
    mean = sum(returns, Fraction(0)) / Fraction(n)
    sum_sq = sum(((r - mean) ** 2 for r in returns), Fraction(0))
    d0 = date.fromisoformat(rows[0]["date"])
    d1 = date.fromisoformat(rows[-1]["date"])
    business_days = 0
    cur = d0
    while cur <= d1:
        if cur.weekday() < 5:
            business_days += 1
        cur = date.fromordinal(cur.toordinal() + 1)
    business_days = max(1, business_days)
    one_plus = 1 + total_return
    if one_plus > 0:
        with localcontext() as ctx:
            ctx.prec = 50
            base_dec = Decimal(one_plus.numerator) / Decimal(one_plus.denominator)
            exponent = Decimal(w5a.ANNUAL_TRADING_DAYS) / Decimal(n)
            annual = (base_dec.ln() * exponent).exp() - Decimal(1)
            var_dec = (Decimal(w5a.ANNUAL_TRADING_DAYS) / Decimal(business_days)) * (
                Decimal(sum_sq.numerator) / Decimal(sum_sq.denominator)
            )
            vol = var_dec.sqrt() if var_dec > 0 else Decimal(0)
            if vol > 0:
                sharpe = (annual - Decimal(w5a.RISK_FREE_RATE)) / vol
            else:
                sharpe = Decimal(0)
        metrics["annual_return_pp"] = _fmt_dec(annual * 100)
        metrics["annual_volatility_pp"] = _fmt_dec(vol * 100)
        metrics["sharpe"] = _fmt_dec(sharpe)
        info["annual_return_pp"] = metrics["annual_return_pp"]
        info["annual_volatility_pp"] = metrics["annual_volatility_pp"]
        info["sharpe"] = metrics["sharpe"]
    else:
        info["reason"] = "NON_POSITIVE_GROWTH"
    info["business_days"] = business_days
    info["trade_days"] = len(rows)

    if trade_rows is None:
        info["trades_missing"] = True
        return metrics, closed_pairs, info
    metrics["trades"] = str(len(trade_rows))
    sells = [r for r in trade_rows if r.get("side") == "sell"]
    closed_pairs = len(sells)
    if not sells:
        metrics["win_rate_pp"] = "0"
    else:
        pnl_present = all(_parse_dec(r.get("pnl")) is not None for r in sells)
        if pnl_present:
            wins = sum(1 for r in sells if _parse_dec(r.get("pnl")) > 0)
            metrics["win_rate_pp"] = _fmt_fraction(Fraction(wins, len(sells)) * 100)
        else:
            info["pnl_missing"] = True
    return metrics, closed_pairs, info


def _parse_local_config(headers: list[str], rows: list[list[str]], window: tuple[str | None, str | None]) -> tuple[dict[str, str], list[str]]:
    reasons: list[str] = []
    if len(set(headers)) != len(headers):
        return {}, ["LOCAL_CONFIG_SCHEMA_UNKNOWN"]
    if len(rows) != 1:
        return {}, ["LOCAL_CONFIG_SCHEMA_UNKNOWN"]
    record = dict(zip(headers, rows[0]))
    required_cols = (
        "start_time",
        "end_time",
        "init_capital",
        "commission_rate",
        "min_commission",
        "stamp_tax_rate",
        "transfer_fee_rate",
        "slippage_rate",
        "match_price_mode",
    )
    out: dict[str, str] = {}
    for col in required_cols:
        if col not in record:
            reasons.append(f"LOCAL_CONFIG_SCHEMA_UNKNOWN:{col}")
        else:
            out[col] = record[col].strip()
    if "top_n" in record:
        out["top_n"] = record["top_n"].strip()
    return out, _dedupe_list(reasons)


def _compare_local_config(
    cfg: dict[str, str],
    params: Mapping[str, Any],
    suite: Mapping[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if not cfg:
        return []
    win = suite.get("window") if _is_mapping(suite.get("window")) else {}
    name_map = {
        "start_time": win.get("start"),
        "end_time": win.get("end"),
    }
    for col, expected in name_map.items():
        val = cfg.get(col)
        if not isinstance(expected, str):
            continue
        if _date_prefix(val) != expected:
            reasons.append(f"LOCAL_CONFIG_MISMATCH:{col}")
    dec_checks = (
        ("init_capital", params.get("initial_capital")),
        ("commission_rate", (params.get("fees") or {}).get("commission_rate") if _is_mapping(params.get("fees")) else None),
        ("min_commission", (params.get("fees") or {}).get("min_commission") if _is_mapping(params.get("fees")) else None),
        ("stamp_tax_rate", (params.get("fees") or {}).get("stamp_tax_rate") if _is_mapping(params.get("fees")) else None),
        ("transfer_fee_rate", (params.get("fees") or {}).get("transfer_fee_rate") if _is_mapping(params.get("fees")) else None),
        ("slippage_rate", params.get("slippage")),
    )
    for col, expected in dec_checks:
        val = _parse_dec(cfg.get(col))
        exp = _parse_dec(expected)
        if val is None or exp is None or val != exp:
            reasons.append(f"LOCAL_CONFIG_MISMATCH:{col}")
    if cfg.get("match_price_mode") != params.get("match_mode"):
        reasons.append("LOCAL_CONFIG_MISMATCH:match_price_mode")
    return _dedupe_list(reasons)


def _parse_local_daily(raw: bytes, label: str) -> tuple[list[dict[str, Any]], list[str]]:
    headers, rows = _parse_csv(raw, label)
    aliases = {
        "date": ["date", "日期"],
        "total_asset": ["total_asset", "nav", "总资产", "组合净值"],
        "cash": ["cash", "现金"],
        "market_value": ["market_value", "持仓市值", "市值"],
        "benchmark": ["benchmark", "基准", "基准点位"],
    }
    colmap, errs = _resolve_columns(headers, aliases, ["date", "total_asset"], strict_unknown=False)
    reasons = ["LOCAL_DAILY_SCHEMA_UNKNOWN"] if errs else []
    if errs:
        return [], reasons
    out: list[dict[str, Any]] = []
    for vals in rows:
        rec = dict(zip(headers, vals))
        d = _date_prefix(rec.get(colmap["date"]))
        eq_raw = rec.get(colmap["total_asset"])
        eq = _parse_dec(eq_raw)
        if d is None or eq is None:
            reasons.append("LOCAL_DAILY_SCHEMA_UNKNOWN")
            return [], _dedupe_list(reasons)
        row: dict[str, Any] = {"date": d, "equity": eq_raw.strip()}
        if "benchmark" in colmap:
            b_raw = rec.get(colmap["benchmark"])
            if _parse_dec(b_raw) is None:
                reasons.append("LOCAL_DAILY_SCHEMA_UNKNOWN")
                return [], _dedupe_list(reasons)
            row["benchmark"] = b_raw.strip()
        out.append(row)
    return out, _dedupe_list(reasons)


def _parse_local_benchmark_file(raw: bytes, label: str) -> tuple[dict[str, str], list[str]]:
    headers, rows = _parse_csv(raw, label)
    colmap, errs = _resolve_columns(
        headers,
        {"date": ["date", "日期"], "close": ["close", "收盘", "收盘价", "benchmark"]},
        ["date", "close"],
        strict_unknown=False,
    )
    if errs:
        return {}, ["LOCAL_BENCHMARK_SCHEMA_UNKNOWN"]
    out: dict[str, str] = {}
    for vals in rows:
        rec = dict(zip(headers, vals))
        d = _date_prefix(rec.get(colmap["date"]))
        c = rec.get(colmap["close"])
        if d is None or _parse_dec(c) is None:
            return {}, ["LOCAL_BENCHMARK_SCHEMA_UNKNOWN"]
        out[d] = c.strip()
    return out, []


def _parse_local_trades(raw: bytes, label: str) -> tuple[list[dict[str, Any]], list[str]]:
    headers, rows = _parse_csv(raw, label)
    aliases = {
        "datetime": ["datetime", "date", "时间", "日期"],
        "code": ["code", "symbol", "证券代码", "股票代码"],
        "action": ["action", "side", "direction", "方向", "买卖方向"],
        "volume": ["volume", "qty", "数量", "成交数量"],
        "price": ["price", "成交价", "成交价格"],
        "commission": ["commission", "佣金", "手续费"],
        "tax": ["tax", "印花税"],
        "pnl": ["pnl", "盈亏"],
    }
    colmap, errs = _resolve_columns(
        headers, aliases, ["datetime", "code", "action", "volume", "price"], strict_unknown=False
    )
    if errs:
        return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
    out: list[dict[str, Any]] = []
    for vals in rows:
        rec = dict(zip(headers, vals))
        d = _date_prefix(rec.get(colmap["datetime"]))
        if d is None:
            return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
        code_raw = rec.get(colmap["code"])
        if not isinstance(code_raw, str) or not code_raw.strip():
            return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
        side = _norm_side(rec.get(colmap["action"]))
        if side is None:
            return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
        vol = _parse_dec(rec.get(colmap["volume"]))
        if vol is None or vol <= 0 or vol != vol.to_integral_value():
            return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
        price = _parse_dec(rec.get(colmap["price"]))
        if price is None or price <= 0:
            return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
        row: dict[str, Any] = {
            "date": d,
            "datetime": rec.get(colmap["datetime"]).strip(),
            "code": ptrade_log_parse.norm_code(code_raw.strip()),
            "raw_code": code_raw.strip(),
            "side": side,
            "qty": str(int(vol)),
            "price": rec.get(colmap["price"]).strip(),
        }
        for opt in ("commission", "tax", "pnl"):
            if opt in colmap:
                raw_val = rec.get(colmap[opt])
                if raw_val is None or _parse_dec(raw_val) is None:
                    return [], ["LOCAL_TRADES_SCHEMA_UNKNOWN"]
                row[opt] = raw_val.strip()
        out.append(row)
    return out, []


def _parse_platform_daily(raw: bytes, label: str, adapters: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    headers, rows = _parse_csv(raw, label)
    aliases = adapters.get("daily_columns") or DEFAULT_ADAPTERS["daily_columns"]
    required = adapters.get("daily_required") or DEFAULT_ADAPTERS["daily_required"]
    colmap, errs = _resolve_columns(headers, aliases, list(required), strict_unknown=True)
    if errs:
        return [], ["PLATFORM_SCHEMA_UNKNOWN"]
    out: list[dict[str, Any]] = []
    seen_dates: set[str] = set()
    prev_date = None
    for vals in rows:
        rec = dict(zip(headers, vals))
        d = _date_prefix(rec.get(colmap["date"]))
        if d is None or d in seen_dates:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        if prev_date is not None and d <= prev_date:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        seen_dates.add(d)
        prev_date = d
        eq_raw = rec.get(colmap["equity"])
        eq = _parse_dec(eq_raw)
        if eq is None or eq <= 0:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        row: dict[str, Any] = {"date": d, "equity": eq_raw.strip()}
        if "benchmark" in colmap:
            b_raw = rec.get(colmap["benchmark"])
            if _parse_dec(b_raw) is None:
                return [], ["PLATFORM_SCHEMA_UNKNOWN"]
            row["benchmark"] = b_raw.strip()
        out.append(row)
    return out, []


def _parse_platform_trades(raw: bytes, label: str, adapters: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    headers, rows = _parse_csv(raw, label)
    aliases = adapters.get("trades_columns") or DEFAULT_ADAPTERS["trades_columns"]
    required = adapters.get("trades_required") or DEFAULT_ADAPTERS["trades_required"]
    colmap, errs = _resolve_columns(headers, aliases, list(required), strict_unknown=True)
    if errs:
        return [], ["PLATFORM_SCHEMA_UNKNOWN"]
    out: list[dict[str, Any]] = []
    for vals in rows:
        rec = dict(zip(headers, vals))
        d = _date_prefix(rec.get(colmap["time"]))
        if d is None:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        code_raw = rec.get(colmap["code"])
        if not isinstance(code_raw, str) or not code_raw.strip():
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        side = _norm_side(rec.get(colmap["side"]))
        if side is None:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        price_raw = rec.get(colmap["price"])
        price = _parse_dec(price_raw)
        if price is None or price <= 0:
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        qty_raw = rec.get(colmap["qty"])
        qty = _parse_dec(qty_raw)
        if qty is None or qty <= 0 or qty != qty.to_integral_value():
            return [], ["PLATFORM_SCHEMA_UNKNOWN"]
        row: dict[str, Any] = {
            "date": d,
            "datetime": rec.get(colmap["time"]).strip(),
            "code": ptrade_log_parse.norm_code(code_raw.strip()),
            "raw_code": code_raw.strip(),
            "side": side,
            "qty": str(int(qty)),
            "price": price_raw.strip(),
        }
        for opt in ("amount", "fee", "pnl"):
            if opt in colmap:
                raw_val = rec.get(colmap[opt])
                if raw_val is not None and raw_val.strip() != "":
                    if _parse_dec(raw_val) is None:
                        return [], ["PLATFORM_SCHEMA_UNKNOWN"]
                    row[opt] = raw_val.strip()
        if "status" in colmap:
            st = rec.get(colmap["status"])
            if st is None or st.strip() == "":
                return [], ["PLATFORM_SCHEMA_UNKNOWN"]
            row["status"] = st.strip()
        out.append(row)
    return out, []


def _sanitize_self_reported(summary: Any, extra_keys: tuple[str, ...] = ()) -> dict[str, Any]:
    if not _is_mapping(summary):
        return {}
    out: dict[str, Any] = {}
    for key in LOCAL_SELF_REPORTED_KEYS + extra_keys:
        if key in summary:
            val = summary.get(key)
            if isinstance(val, bool) or val is None:
                continue
            if isinstance(val, (int, float)):
                out[key] = val
            elif isinstance(val, str) and len(val) <= 64:
                out[key] = val
    return out


class _ArgParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401
        raise InputError(f"argument error: {message}")

    def exit(self, status: int = 0, message: str | None = None) -> None:
        if status == 0:
            raise SystemExit(0)
        raise InputError("argument error")


def _build_parser() -> _ArgParser:
    p = _ArgParser(prog="w5_platform_reconcile.py", add_help=True)
    p.add_argument("--suite", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--local", required=True)
    p.add_argument("--platform", required=True)
    p.add_argument("--params", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--platform-kind", default="ptrade", choices=["ptrade", "qmt"])
    p.add_argument(
        "--generated-at",
        default=None,
        help=(
            "optional fixed audit timestamp YYYY-MM-DDTHH:MM:SSZ for deterministic "
            "reproduction/tests only; default: real UTC now"
        ),
    )
    return p


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    if data and not data.endswith(b"\n"):
        data += b"\n"
    path.write_bytes(data)


def _csv_text(header: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue()


def _validate_suite(suite: Any) -> list[str]:
    reasons: list[str] = []
    if not _is_mapping(suite):
        return ["SUITE_INVALID:root"]
    required = (
        "schema_version",
        "suite_id",
        "baseline_commit",
        "window",
        "capital",
        "benchmark",
        "adjustment",
        "match_price_mode",
        "costs",
        "metric_rules",
        "strategies",
        "tech_etf_log_extractor",
        "w5_thresholds",
        "qmt_environment",
        "decision_precision",
        "slippage",
        "currency",
    )
    for k in required:
        if k not in suite:
            reasons.append(f"SUITE_INVALID:{k}")
    mr = suite.get("metric_rules")
    if mr != w5a.METRIC_RULES:
        reasons.append("SUITE_METRIC_RULES_MISMATCH")
    thresholds = suite.get("w5_thresholds")
    if not _is_mapping(thresholds):
        reasons.append("SUITE_THRESHOLDS_MISMATCH:root")
    else:
        for k, v in EXPECTED_THRESHOLDS.items():
            if thresholds.get(k) != v:
                reasons.append(f"SUITE_THRESHOLDS_MISMATCH:{k}")
    if suite.get("qmt_numeric_tolerance") is not None:
        reasons.append("SUITE_QMT_TOLERANCE_NOT_NULL")
    if suite.get("exit_codes") != EXPECTED_EXIT_CODES:
        reasons.append("SUITE_EXIT_CODES_MISMATCH")
    qenv = suite.get("qmt_environment")
    if not _validate_qmt_env_for_suite(qenv):
        reasons.append("SUITE_QMT_ENVIRONMENT_INVALID")
    req_fields = suite.get("required_frozen_fields")
    needed = list(w5a.REQUIRED_FROZEN_FIELDS) + [
        "strategy_source_sha256",
        "converted_artifact_sha256",
        "artifact_sha256",
        "top_n",
    ]
    if not isinstance(req_fields, list) or any(x not in req_fields for x in needed):
        reasons.append("SUITE_REQUIRED_FROZEN_FIELDS_INCOMPLETE")
    strategies = suite.get("strategies")
    if not isinstance(strategies, list):
        reasons.append("SUITE_STRATEGIES_INVALID")
    else:
        ids = {s.get("id") for s in strategies if _is_mapping(s)}
        for sid in EXPECTED_STRATEGY_IDS:
            if sid not in ids:
                reasons.append(f"SUITE_STRATEGIES_INVALID:{sid}")
        for s in strategies:
            if not _is_mapping(s):
                reasons.append("SUITE_STRATEGIES_INVALID")
                continue
            src = s.get("source_path")
            sha = s.get("sha256")
            if not isinstance(src, str) or not _is_hex64(sha):
                reasons.append(f"SUITE_STRATEGY_META_INVALID:{s.get('id')}")
                continue
            src_path = REPO_ROOT / src
            try:
                raw = src_path.read_bytes()
            except OSError:
                reasons.append(f"STRATEGY_SOURCE_MISSING:{s.get('id')}")
                continue
            # Git worktree checkout may be CRLF due to core.autocrlf; the frozen
            # suite hash is over the normalized LF blob bytes (read-only check).
            norm = raw.replace(b"\r\n", b"\n")
            if _sha256(norm) != sha or s.get("bytes") != len(norm):
                reasons.append(f"STRATEGY_SOURCE_HASH_MISMATCH:{s.get('id')}")
    extra = suite.get("tech_etf_log_extractor")
    if not _is_mapping(extra) or not _is_int(extra.get("top_n")) or extra.get("top_n") <= 0:
        reasons.append("SUITE_TECH_ETF_EXTRACTOR_INVALID")
    return _dedupe_list(reasons)


def _validate_qmt_env_for_suite(env: Any) -> bool:
    if not _is_mapping(env):
        return False
    for k, v in w5a.QMT_EXPECTED_FIELDS.items():
        if env.get(k) != v:
            return False
    if not (env.get("pytz") == "UNAVAILABLE" or env.get("pytz_available") is False):
        return False
    unknowns = env.get("unknowns")
    if not isinstance(unknowns, list) or not unknowns or any(not isinstance(u, str) or not u.strip() for u in unknowns):
        return False
    joined = " | ".join(unknowns)
    for group in w5a.QMT_UNKNOWN_TOPIC_GROUPS:
        if not all(tok in joined for tok in group):
            return False
    return True


def _strategy_entry(suite: Mapping[str, Any], strategy_id: str) -> dict[str, Any] | None:
    strategies = suite.get("strategies")
    if not isinstance(strategies, list):
        return None
    for s in strategies:
        if _is_mapping(s) and s.get("id") == strategy_id:
            return dict(s)
    return None


def _check_params_against_suite(
    params: Mapping[str, Any],
    suite: Mapping[str, Any],
    strategy_id: str,
    local_cfg: Mapping[str, str],
) -> tuple[list[str], int | None]:
    reasons: list[str] = []
    # strategy id
    if "strategy_id" not in params or not isinstance(params.get("strategy_id"), str):
        reasons.append("FROZEN_PARAM_MISSING:strategy_id")
    elif params.get("strategy_id") != strategy_id:
        reasons.append("FROZEN_STRATEGY_ID_MISMATCH")

    # window / capital / benchmark / adjustment / match_mode / slippage / currency
    if _is_mapping(suite.get("window")):
        if params.get("window") != suite.get("window"):
            reasons.append("FROZEN_SUITE_MISMATCH:window")
    cap_params = _parse_dec(params.get("initial_capital"))
    cap_suite = _parse_dec(suite.get("capital"))
    if cap_params is None or cap_suite is None or cap_params != cap_suite:
        reasons.append("FROZEN_SUITE_MISMATCH:initial_capital")
    for pkey, skey in (
        ("benchmark", "benchmark"),
        ("adjustment", "adjustment"),
        ("match_mode", "match_price_mode"),
        ("currency", "currency"),
    ):
        if params.get(pkey) != suite.get(skey):
            reasons.append(f"FROZEN_SUITE_MISMATCH:{pkey}")
    slip_p = _parse_dec(params.get("slippage"))
    slip_s = _parse_dec(suite.get("slippage"))
    if slip_p is None or slip_s is None or slip_p != slip_s:
        reasons.append("FROZEN_SUITE_MISMATCH:slippage")
    pfees = params.get("fees")
    scosts = suite.get("costs")
    if not _is_mapping(pfees) or not _is_mapping(scosts):
        reasons.append("FROZEN_SUITE_MISMATCH:fees")
    else:
        for fk, sk in (
            ("commission_rate", "commission_rate"),
            ("min_commission", "min_commission"),
            ("transfer_fee_rate", "transfer_fee_rate"),
        ):
            a = _parse_dec(pfees.get(fk))
            b = _parse_dec(scosts.get(sk))
            if a is None or b is None or a != b:
                reasons.append(f"FROZEN_SUITE_MISMATCH:fees.{fk}")
        win_start = None
        if _is_mapping(suite.get("window")) and isinstance(suite["window"].get("start"), str):
            win_start = suite["window"].get("start")
        eff_stamp = (
            scosts.get("stamp_tax_rate_sell_after_20230828")
            if isinstance(win_start, str) and win_start >= "2023-08-28"
            else scosts.get("stamp_tax_rate_default")
        )
        a = _parse_dec(pfees.get("stamp_tax_rate"))
        b = _parse_dec(eff_stamp)
        if a is None or b is None or a != b:
            reasons.append("FROZEN_SUITE_MISMATCH:fees.stamp_tax_rate")

    if params.get("decision_precision") != suite.get("decision_precision"):
        reasons.append("FROZEN_SUITE_MISMATCH:decision_precision")
    if suite.get("decision_precision") != 3:
        reasons.append("SUITE_DECISION_PRECISION_MISMATCH")
    if params.get("metric_rules") != suite.get("metric_rules"):
        reasons.append("FROZEN_SUITE_MISMATCH:metric_rules")
    # qmt environment fixed fields consistency
    p_qenv = params.get("qmt_environment")
    s_qenv = suite.get("qmt_environment")
    if _is_mapping(p_qenv) and _is_mapping(s_qenv):
        for k in list(w5a.QMT_EXPECTED_FIELDS.keys()):
            if p_qenv.get(k) != s_qenv.get(k):
                reasons.append(f"FROZEN_SUITE_MISMATCH:qmt_environment.{k}")
        if _validate_qmt_env_for_suite(p_qenv) is False:
            reasons.append("FROZEN_QMT_ENVIRONMENT_INVALID")
    # artifact hashes (CLI required)
    entry = _strategy_entry(suite, strategy_id)
    suite_sha = entry.get("sha256") if entry else None
    for hk in ("strategy_source_sha256", "converted_artifact_sha256", "artifact_sha256"):
        if hk not in params:
            reasons.append(f"FROZEN_PARAM_MISSING:{hk}")
        elif not _is_hex64(params.get(hk)):
            reasons.append(f"FROZEN_PARAM_MISMATCH:{hk}")
    if isinstance(params.get("strategy_source_sha256"), str) and suite_sha:
        if params.get("strategy_source_sha256") != suite_sha:
            reasons.append("ARTIFACT_HASH_MISMATCH:strategy_source_sha256")
    ca = params.get("converted_artifact_sha256")
    art = params.get("artifact_sha256")
    if _is_hex64(ca) and _is_hex64(art) and ca != art:
        reasons.append("ARTIFACT_HASH_MISMATCH:artifact_sha256")
    # optional artifact paths: verify when declared
    for path_key, sha_key in (
        ("artifact_path", "artifact_sha256"),
        ("converted_artifact_path", "converted_artifact_sha256"),
    ):
        if path_key in params and isinstance(params.get(path_key), str):
            p = Path(params[path_key])
            if not p.is_absolute():
                p = REPO_ROOT / p
            try:
                raw = p.read_bytes()
            except OSError:
                reasons.append(f"ARTIFACT_FILE_MISSING:{path_key}")
                continue
            if _sha256(raw) != params.get(sha_key):
                reasons.append(f"ARTIFACT_HASH_MISMATCH:{path_key}")

    # top_n binding (K-2)
    top_n_reasons, top_n = _resolve_top_n(params, suite, local_cfg)
    reasons.extend(top_n_reasons)

    # local config checks
    reasons.extend(_compare_local_config(dict(local_cfg), params, suite))
    if "top_n" in local_cfg:
        if top_n is None or not _UINT_RE.fullmatch(local_cfg.get("top_n", "").strip()) or int(local_cfg["top_n"].strip()) != top_n:
            reasons.append("TOP_N_MISMATCH")
    return _dedupe_list(reasons), top_n


def _resolve_top_n(
    params: Mapping[str, Any], suite: Mapping[str, Any], local_cfg: Mapping[str, str]
) -> tuple[list[str], int | None]:
    reasons: list[str] = []
    top_sentinel = object()
    top_raw = params.get("top_n", top_sentinel)
    sp = params.get("strategy_params")
    nested_raw = sp.get("top_n", top_sentinel) if _is_mapping(sp) else top_sentinel
    if top_raw is top_sentinel and nested_raw is top_sentinel:
        reasons.append("TOP_N_MISSING")
        return reasons, None
    if top_raw is not top_sentinel and nested_raw is not top_sentinel and top_raw != nested_raw:
        reasons.append("TOP_N_INCONSISTENT")
        return reasons, None
    val = top_raw if top_raw is not top_sentinel else nested_raw
    if not _is_int(val) or val <= 0:
        reasons.append("TOP_N_INVALID")
        return reasons, None
    suite_top = None
    ext = suite.get("tech_etf_log_extractor")
    if _is_mapping(ext):
        suite_top = ext.get("top_n")
    if not _is_int(suite_top) or suite_top <= 0 or val != suite_top:
        reasons.append("TOP_N_MISMATCH")
    cfg_top_raw = local_cfg.get("top_n")
    if cfg_top_raw is not None:
        s = cfg_top_raw.strip()
        if not _UINT_RE.fullmatch(s) or int(s) != val:
            reasons.append("TOP_N_MISMATCH")
    return _dedupe_list(reasons), val


def _discover_platform_files(platform_dir: Path, adapters: Mapping[str, Any]) -> dict[str, list[Path]]:
    allowed = adapters.get("allowed_files") or DEFAULT_ADAPTERS["allowed_files"]
    names: dict[str, list[str]] = {}
    for category in ("log", "trades_csv", "daily_csv", "summary_json"):
        cand = allowed.get(category)
        names[category] = list(cand) if isinstance(cand, list) else list(DEFAULT_ADAPTERS["allowed_files"][category])
    found: dict[str, list[Path]] = {k: [] for k in names}
    try:
        entries = sorted(platform_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise InputError("platform directory unreadable") from exc
    for entry in entries:
        if not entry.is_file():
            continue
        for category, cand_names in names.items():
            if entry.name in cand_names:
                found[category].append(entry)
    return found


def _diagnostic_trades(
    local_trades: list[dict[str, Any]] | None,
    platform_trades: list[dict[str, Any]] | None,
    platform_fill_missing: bool,
) -> tuple[list[list[Any]], dict[str, Any]]:
    rows: list[list[Any]] = []
    lt = local_trades or []
    pt = platform_trades or []
    n = max(len(lt), len(pt))
    matched = 0
    compared = 0
    for i in range(n):
        l = lt[i] if i < len(lt) else None
        p = pt[i] if i < len(pt) else None
        if l is None or p is None:
            status = "UNKNOWN"
            reason = "TRADE_SIDE_MISSING" if (platform_fill_missing and p is not None) else "TRADE_COUNT_DIFF"
        elif platform_fill_missing and p.get("price") is None:
            status = "UNKNOWN"
            reason = "PLATFORM_FILL_PRICE_MISSING"
        else:
            compared += 1
            same = (
                l.get("date") == p.get("date")
                and l.get("code") == p.get("code")
                and l.get("side") == p.get("side")
                and l.get("qty") == p.get("qty")
                and _parse_dec(l.get("price")) == _parse_dec(p.get("price"))
            )
            if same:
                matched += 1
                status = "WITHIN"
                reason = ""
            else:
                status = "EXCEEDS"
                reason = "TRADE_FIELD_DIFF"
        rows.append(
            [
                i,
                l.get("datetime") if l else "",
                p.get("datetime") if p and p.get("datetime") is not None else "",
                l.get("code") if l else "",
                p.get("code") if p else "",
                l.get("side") if l else "",
                p.get("side") if p else "",
                l.get("price") if l else "",
                p.get("price") if p and p.get("price") is not None else ("" if p else ""),
                l.get("qty") if l else "",
                p.get("qty") if p else "",
                status,
                reason,
            ]
        )
    diag = {
        "local_trades": len(lt),
        "platform_trades": len(pt),
        "trades_compared": compared,
        "trades_matched": matched,
        "platform_fill_price": "UNKNOWN" if platform_fill_missing else "AVAILABLE",
        "platform_fill_time": "UNKNOWN" if platform_fill_missing else "AVAILABLE",
    }
    return rows, diag


def _compute_curve_rows(
    local_daily: list[dict[str, Any]] | None,
    platform_daily: list[dict[str, Any]] | None,
    dates: list[str],
    initial: Fraction | None,
) -> tuple[list[list[Any]], dict[str, Any]]:
    rows: list[list[Any]] = []
    if not dates or initial is None or initial <= 0:
        return rows, {"end_equity_diff_pp": None}
    lmap = {r["date"]: r for r in (local_daily or []) if isinstance(r, dict) and "date" in r}
    pmap = {r["date"]: r for r in (platform_daily or []) if isinstance(r, dict) and "date" in r}
    last_diff = None
    for d in dates:
        lr = lmap.get(d)
        pr = pmap.get(d)
        l_eq = _parse_dec(lr.get("equity")) if lr else None
        p_eq = _parse_dec(pr.get("equity")) if pr else None
        if l_eq is None or p_eq is None:
            rows.append([d, "", "", "", "UNKNOWN"])
            continue
        n_l = Fraction(l_eq) / initial
        n_p = Fraction(p_eq) / initial
        diff_pp = Fraction(100) * (n_p - n_l)
        exceeds = abs(diff_pp) > Fraction(1, 100)
        rows.append(
            [
                d,
                _fmt_fraction(n_p),
                _fmt_fraction(n_l),
                _fmt_fraction(diff_pp),
                "true" if exceeds else "false",
            ]
        )
        last_diff = {"date": d, "d_pp": _fmt_fraction(diff_pp)}
    return rows, {"end_equity_diff_pp": last_diff}


def _render_report(
    *,
    args: argparse.Namespace,
    suite: Mapping[str, Any],
    params: Mapping[str, Any],
    verdict_data: Mapping[str, Any],
    diagnostic: Mapping[str, Any],
    inputs: list[dict[str, Any]],
    command: list[str],
    structural_missing: bool,
    qmt_mode: bool,
    sel_detail: Mapping[str, Any] | None,
    local_cfg_status: list[str],
) -> str:
    v = verdict_data["verdict"]
    lines: list[str] = []
    lines.append("# Item 172 W5 双端对账质量判定单")
    lines.append("")
    if structural_missing:
        lines.append("> 逻辑维度结构性缺证，正式判定 UNKNOWN；诊断单仅供定位")
        lines.append("")
    if qmt_mode:
        lines.append("> QMT 仅诊断：formal_numeric_acceptance=false，不设数值容差，不输出 QMT 数值通过判定")
        lines.append("")
    lines.append("## ① 判定横幅")
    lines.append("")
    reason = (verdict_data.get("blocking_reasons") or ["三维全部在限且无缺证"])[0]
    lines.append(f"- 标杆：`{args.strategy}`；平台：`{args.platform_kind}`")
    lines.append(f"- 正式判定：`{v}`；退出码：`{verdict_data.get('exit_code')}`；formal_w5：`{verdict_data.get('formal_w5')}`")
    lines.append(f"- 原因：`{reason}`")
    lines.append(f"- 窗口：`{(suite.get('window') or {}).get('start')}~{(suite.get('window') or {}).get('end')}`")
    lines.append(f"- 产物 SHA（frozen_params.artifact_sha256）：`{params.get('artifact_sha256')}`")
    lines.append(f"- 本地版本/平台版本/库：`{params.get('local_version')}` / `{params.get('platform_version')}` / `{params.get('library')}`")
    lines.append("")
    lines.append("## ② 冻结口径核对表")
    lines.append("")
    lines.append("| 项 | 值/状态 |")
    lines.append("|---|---|")
    lines.append(f"| 窗口 | `{params.get('window')}` |")
    lines.append(f"| 基准 | `{params.get('benchmark')}` |")
    lines.append(f"| 初资 | `{params.get('initial_capital')}` |")
    lines.append(f"| 复权/锚 | `{params.get('adjustment')}` / `{params.get('adjustment_anchor')}` |")
    lines.append(f"| 时区/日历/映射哈希 | `{params.get('timezone')}` / `{params.get('calendar_sha256')}` / `{params.get('code_mapping_sha256')}` |")
    lines.append(f"| 数据快照 | `{params.get('data_snapshot')}` |")
    lines.append(f"| QMT 环境 | `{params.get('qmt_environment')}` |")
    lines.append(f"| 决策精度 | `{params.get('decision_precision')}` |")
    lines.append(f"| 本地 config 核对问题 | `{local_cfg_status or []}` |")
    lines.append("")
    lines.append("## ③ 三维正式结果")
    lines.append("")
    dims = verdict_data.get("dimensions", {})
    logic = dims.get("logic", {})
    curve = dims.get("curve", {})
    metrics = dims.get("metrics", {})
    lines.append("| 维度 | 状态 | 实测摘要 | 阈值 | 缺证/超限项 |")
    lines.append("|---|---|---|---|---|")
    lines.append(
        f"| 逻辑与每日选股 | `{logic.get('status')}` | max_symmetric_difference={logic.get('max_symmetric_difference')}；order_error_dates={logic.get('order_error_dates')}；weight_diff_dates={logic.get('weight_diff_dates')} | 集合差 0/次序 0/权重冻结精度逐位一致 | {logic.get('reasons')} |"
    )
    lines.append(
        f"| 曲线 | `{curve.get('status')}` | max_abs_pp={curve.get('max_abs_pp')}；rms_pp={curve.get('rms_pp')}；last_pp={curve.get('last_pp')} | max<=0.01pp 且 RMS<=0.005pp | {curve.get('reasons')} |"
    )
    lines.append(
        f"| 指标 | `{metrics.get('status')}` | 8 指标逐项见 diffs/metric_diff.csv | 百分比/Sharpe<=0.01，笔数差 0 | {metrics.get('reasons')} |"
    )
    lines.append("")
    lines.append("指标逐项：")
    lines.append("")
    lines.append("| 指标 | 本地(重算) | 平台(重算) | delta | 限值 | 状态 | 原因 |")
    lines.append("|---|---|---|---|---|---|---|")
    per_key = metrics.get("per_key", {})
    for k in w5a.METRIC_KEYS:
        it = per_key.get(k, {})
        lines.append(
            f"| {k} | {it.get('local')} | {it.get('platform')} | {it.get('delta')} | {it.get('limit')} | {it.get('status')} | {it.get('reason')} |"
        )
    lines.append("")
    lines.append("## ④ 逐笔成交/信号对账摘要")
    lines.append("")
    lines.append(f"- 本地成交笔数：`{diagnostic.get('local_trades')}`；平台成交笔数：`{diagnostic.get('platform_trades')}`；可比：`{diagnostic.get('trades_compared')}`；一致：`{diagnostic.get('trades_matched')}`")
    lines.append(f"- 平台逐笔成交价/成交时间：`{diagnostic.get('platform_fill_price')}` / `{diagnostic.get('platform_fill_time')}`")
    sel_status = "UNKNOWN" if structural_missing else "EXPLICIT"
    lines.append(f"- 选股证据（逻辑维度）：`{sel_status}`；原因：`{(diagnostic.get('selection_reasons') or [])}`")
    lines.append(f"- 自报值仅展示、不参与判定：本地 `{diagnostic.get('self_reported_local')}`；平台 `{diagnostic.get('self_reported_platform')}`")
    lines.append("")
    lines.append("## ⑤ 持仓与收益误差")
    lines.append("")
    lines.append(f"- 期末权益差（platform-local）：`{diagnostic.get('curve_end_diff')}`")
    lines.append(f"- 超限日期：`{curve.get('excess_dates')}`；首超限日：`{curve.get('first_excess_date')}`；缺日：`{curve.get('missing_dates')}`")
    lines.append(f"- 持仓明细：`{diagnostic.get('positions_note')}`")
    lines.append("")
    lines.append("## ⑥ 首处分叉与归因建议")
    lines.append("")
    lines.append(f"- 首处分叉：`{verdict_data.get('first_divergence')}`")
    lines.append(f"- 归因类别：`{diagnostic.get('attribution')}`；未知上游：`{diagnostic.get('unknown_upstream')}`")
    lines.append(f"- 日志行号/记录：`{diagnostic.get('log_line_records')}`")
    lines.append(f"- 输入哈希：`{diagnostic.get('input_hashes_brief')}`")
    lines.append("")
    lines.append("## ⑦ 证据索引")
    lines.append("")
    lines.append(f"- 输入目录：local=`{args.local}`；platform=`{args.platform}`")
    for item in inputs:
        lines.append(f"- 输入 `{item.get('role')}` `{item.get('path')}` bytes={item.get('bytes')} sha256=`{item.get('sha256')}` enc=`{item.get('encoding')}`")
    lines.append(f"- 命令：`{' '.join(command)}`")
    lines.append(f"- 退出码：`{verdict_data.get('exit_code')}`；工具版本：`{TOOL_VERSION}`")
    lines.append(
        "- `generated_at` 为审计出处时间戳（仅记录、不参与判定）；确定性测试可用 "
        "`--generated-at YYYY-MM-DDTHH:MM:SSZ` 注入固定值，或在比对 `verdict.json` 时排除该字段。"
    )
    lines.append("- 复现方式：以相同输入在另一新 `--out` 目录重跑 `scripts/w5_platform_reconcile.py`；任一非 0 保留原证据不得重跑刷绿。")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 3
    except InputError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 3
    try:
        return _run(args, argv if argv is not None else sys.argv[1:])
    except InputError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 3
    except Exception as exc:  # noqa: BLE001 - fail-closed input error, no sensitive trace
        sys.stderr.write(f"ERROR: unexpected input/environment failure ({type(exc).__name__})\n")
        return 3


_GENERATED_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _parse_generated_at(value: str) -> str:
    """Validate optional --generated-at (strict UTC second precision)."""
    if not isinstance(value, str) or not _GENERATED_AT_RE.fullmatch(value):
        raise InputError("invalid --generated-at (expected YYYY-MM-DDTHH:MM:SSZ)")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise InputError(
            "invalid --generated-at (expected YYYY-MM-DDTHH:MM:SSZ)"
        ) from exc
    return value


def _run(args: argparse.Namespace, argv: list[str]) -> int:
    suite_path = Path(args.suite)
    params_path = Path(args.params)
    local_dir = Path(args.local)
    platform_dir = Path(args.platform)
    out_dir = Path(args.out)
    generated_at_raw = getattr(args, "generated_at", None)
    if generated_at_raw is not None:
        generated_at = _parse_generated_at(generated_at_raw)
    else:
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if not local_dir.exists() or not local_dir.is_dir():
        raise InputError("local directory missing or not a directory")
    if not platform_dir.exists() or not platform_dir.is_dir():
        raise InputError("platform directory missing or not a directory")
    local_resolved = local_dir.resolve()
    platform_resolved = platform_dir.resolve()
    out_resolved = out_dir.resolve()
    if out_resolved == local_resolved or local_resolved in out_resolved.parents:
        raise InputError("out directory must not be inside local input directory")
    if out_resolved == platform_resolved or platform_resolved in out_resolved.parents:
        raise InputError("out directory must not be inside platform input directory")
    if out_dir.exists():
        if not out_dir.is_dir():
            raise InputError("out path exists and is not a directory")
        try:
            if any(out_dir.iterdir()):
                raise InputError("out directory already exists and is not empty")
        except OSError as exc:
            raise InputError("out directory unreadable") from exc

    suite_raw = _read_bytes(suite_path, "suite")
    params_raw = _read_bytes(params_path, "params")
    suite_obj = _load_json(suite_raw, "suite")
    params_obj = _load_json(params_raw, "params")
    if not _is_mapping(suite_obj):
        raise InputError("suite JSON root must be an object")
    if not _is_mapping(params_obj):
        raise InputError("params JSON root must be an object")

    # Read local inputs (all bytes before creating out).
    local_required = {
        "local_config": local_dir / "config.csv",
        "local_daily": local_dir / "daily_stats.csv",
        "local_trades": local_dir / "trades.csv",
        "local_metrics": local_dir / "ptrade_metrics.json",
    }
    local_raw: dict[str, bytes] = {}
    for role, path in local_required.items():
        local_raw[role] = _read_bytes(path, role)
    local_optional_paths = {
        "local_benchmark": local_dir / "benchmark.csv",
    }
    for role, path in local_optional_paths.items():
        if path.exists():
            local_raw[role] = _read_bytes(path, role)

    # Parse suite/params JSON syntax already validated; pre-parse CSV syntax to exit 3 before out.
    _parse_csv(local_raw["local_config"], "local_config")
    _parse_csv(local_raw["local_daily"], "local_daily")
    _parse_csv(local_raw["local_trades"], "local_trades")
    if "local_benchmark" in local_raw:
        _parse_csv(local_raw["local_benchmark"], "local_benchmark")
    local_metrics_obj = _load_json(local_raw["local_metrics"], "local_metrics")
    if not _is_mapping(local_metrics_obj):
        raise InputError("local ptrade_metrics.json root must be an object")

    adapters = suite_obj.get("platform_adapters")
    if not _is_mapping(adapters):
        adapters = DEFAULT_ADAPTERS
    found = _discover_platform_files(platform_dir, adapters)
    platform_raw: dict[str, bytes] = {}
    platform_roles: dict[str, Path] = {}
    for category in ("log", "trades_csv", "daily_csv", "summary_json"):
        paths = found.get(category, [])
        if len(paths) > 1:
            # ambiguous recognized files -> parse later as schema/evidence issue, record all
            pass
        for idx, path in enumerate(paths):
            role = category if idx == 0 else f"{category}_{idx}"
            platform_raw[role] = _read_bytes(path, role)
            platform_roles[role] = path
    if not platform_raw:
        raise InputError("platform directory contains no recognized export files")
    for role, raw in platform_raw.items():
        if role.startswith("trades_csv") or role.startswith("daily_csv"):
            _parse_csv(raw, role)
    # Only first recognized file per category is consumed; extras are evidence ambiguity.
    platform_precheck: list[str] = []
    for category in ("log", "trades_csv", "daily_csv", "summary_json"):
        if len(found.get(category, [])) > 1:
            platform_precheck.append(f"PLATFORM_AMBIGUOUS_FILES:{category}")

    platform_summary_obj: dict[str, Any] = {}
    if "summary_json" in platform_raw:
        loaded = _load_json(platform_raw["summary_json"], "summary_json")
        if not _is_mapping(loaded):
            raise InputError("platform summary.json root must be an object")
        platform_summary_obj = dict(loaded)

    # Optional local stderr log (tech_etf). Declared file name or discovered names.
    local_log_text: str | None = None
    local_log_role: str | None = None
    local_log_raw: bytes | None = None
    local_log_enc = ""
    log_candidates: list[str] = []
    if isinstance(params_obj.get("local_log_file"), str):
        log_candidates.append(params_obj["local_log_file"])
    log_candidates.extend(["stderr.txt", "stderr.log", "local_stderr.txt", "stdout.txt", "Log.txt"])
    for cand in log_candidates:
        cand_path = local_dir / cand
        if cand_path.exists() and cand_path.is_file():
            local_log_raw = _read_bytes(cand_path, "local_log")
            local_log_role = cand
            break
    if local_log_raw is not None:
        local_log_text, local_log_enc = _decode_log_text(local_log_raw)

    # Platform log text/parse.
    platform_log_text: str | None = None
    platform_log_enc = ""
    platform_log_parse_result: dict[str, Any] | None = None
    if "log" in platform_raw:
        platform_log_text, platform_log_enc = _decode_log_text(platform_raw["log"])
        try:
            platform_log_parse_result = ptrade_log_parse.parse(platform_roles["log"])
        except Exception as exc:  # noqa: BLE001
            raise InputError(f"platform Log.txt parse failure ({type(exc).__name__})") from exc

    # All inputs readable and syntax-valid: now create output directory.
    try:
        if out_dir.exists():
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            out_dir.mkdir(parents=True, exist_ok=False)
        (out_dir / "diffs").mkdir(exist_ok=True)
    except OSError as exc:
        raise InputError("failed to create out directory") from exc

    # Input inventory (read-only before/after check).
    inputs: list[dict[str, Any]] = []
    def _add_input(role: str, path: Path, raw: bytes, encoding: str) -> None:
        inputs.append(
            {
                "role": role,
                "path": str(path),
                "bytes": len(raw),
                "sha256": _sha256(raw),
                "encoding": encoding,
            }
        )

    _add_input("suite", suite_path, suite_raw, "utf-8")
    _add_input("params", params_path, params_raw, "utf-8")
    for role, raw in sorted(local_raw.items()):
        path = local_required.get(role) or local_optional_paths.get(role)
        _add_input(role, path, raw, "utf-8-sig")
    if local_log_raw is not None and local_log_role is not None:
        _add_input("local_log", local_dir / local_log_role, local_log_raw, local_log_enc)
    for role, raw in sorted(platform_raw.items()):
        enc = platform_log_enc if role == "log" else "utf-8-sig"
        _add_input(role, platform_roles[role], raw, enc)

    suite = dict(suite_obj)
    params = dict(params_obj)
    cli_reasons: list[str] = []
    cli_reasons.extend(_validate_suite(suite))
    cli_reasons.extend(platform_precheck)

    # Strategy suite match.
    strategy_id = args.strategy
    entry = _strategy_entry(suite, strategy_id)
    if entry is None:
        cli_reasons.append("STRATEGY_NOT_IN_SUITE")
    if "strategy_id" not in params:
        cli_reasons.append("FROZEN_PARAM_MISSING:strategy_id")
    elif params.get("strategy_id") != strategy_id:
        cli_reasons.append("FROZEN_STRATEGY_ID_MISMATCH")

    # Local config parse & compare.
    local_cfg, cfg_parse_reasons = _parse_local_config(
        *_parse_csv(local_raw["local_config"], "local_config"),
        window=(
            (suite.get("window") or {}).get("start") if _is_mapping(suite.get("window")) else None,
            (suite.get("window") or {}).get("end") if _is_mapping(suite.get("window")) else None,
        ),
    )
    cli_reasons.extend(cfg_parse_reasons)

    params_check_reasons, top_n = _check_params_against_suite(params, suite, strategy_id, local_cfg)
    cli_reasons.extend(params_check_reasons)

    # Parse local tables.
    local_daily, daily_reasons = _parse_local_daily(local_raw["local_daily"], "local_daily")
    cli_reasons.extend(daily_reasons)
    local_trades, trades_reasons = _parse_local_trades(local_raw["local_trades"], "local_trades")
    cli_reasons.extend(trades_reasons)
    local_bench_by_date: dict[str, str] = {}
    if "local_benchmark" in local_raw:
        local_bench_by_date, bench_reasons = _parse_local_benchmark_file(
            local_raw["local_benchmark"], "local_benchmark"
        )
        cli_reasons.extend(bench_reasons)
    if local_daily:
        for r in local_daily:
            if "benchmark" not in r and r["date"] in local_bench_by_date:
                r["benchmark"] = local_bench_by_date[r["date"]]
    dates = [r["date"] for r in local_daily]
    # local daily calendar validation
    win = params.get("window") if _is_mapping(params.get("window")) else suite.get("window")
    win_start = win.get("start") if _is_mapping(win) else None
    win_end = win.get("end") if _is_mapping(win) else None
    if local_daily:
        if len(set(dates)) != len(dates) or dates != sorted(dates):
            cli_reasons.append("LOCAL_DAILY_CALENDAR_INVALID")
        if isinstance(win_start, str) and isinstance(win_end, str):
            if any(not (win_start <= d <= win_end) for d in dates):
                cli_reasons.append("LOCAL_DAILY_CALENDAR_INVALID")
    # local trade date sanity
    trade_dates: set[str] = set()
    if local_trades:
        if isinstance(win_start, str) and isinstance(win_end, str):
            if any(not (win_start <= t["date"] <= win_end) for t in local_trades):
                cli_reasons.append("LOCAL_TRADES_DATE_OUT_OF_WINDOW")
        trade_dates.update(t["date"] for t in local_trades)

    # Platform parse: Log.txt parse results.
    platform_log_orders: list[dict[str, Any]] = []
    platform_log_eod: list[dict[str, Any]] = []
    if platform_log_parse_result is not None:
        platform_log_orders = platform_log_parse_result.get("orders", [])
        platform_log_eod = platform_log_parse_result.get("eod", [])

    platform_daily: list[dict[str, Any]] | None = None
    platform_trades: list[dict[str, Any]] | None = None
    platform_fill_missing = False
    platform_daily_source = "none"
    platform_trades_source = "none"

    if "daily_csv" in platform_raw:
        platform_daily, p_daily_reasons = _parse_platform_daily(
            platform_raw["daily_csv"], "platform_daily_csv", adapters
        )
        if p_daily_reasons:
            cli_reasons.extend(p_daily_reasons)
            platform_daily = None
        else:
            platform_daily_source = "daily_csv"
    elif platform_log_eod:
        sem = params.get("platform_eod_nav_semantics")
        if sem == "total_equity":
            platform_daily = []
            for e in platform_log_eod:
                d = e.get("date")
                nav = e.get("nav")
                if not _is_iso_date(d) or not isinstance(nav, (int, float)) or isinstance(nav, bool):
                    cli_reasons.append("PLATFORM_SCHEMA_UNKNOWN")
                    platform_daily = None
                    break
                platform_daily.append({"date": d, "equity": repr(float(nav))})
            if platform_daily is not None:
                if len(set(r["date"] for r in platform_daily)) != len(platform_daily):
                    cli_reasons.append("PLATFORM_SCHEMA_UNKNOWN")
                platform_daily.sort(key=lambda r: r["date"])
                platform_daily_source = "log_eod_total_equity"
        else:
            cli_reasons.append("PLATFORM_EOD_NAV_SEMANTICS_UNKNOWN")
    if platform_daily is None and not any(
        r in cli_reasons for r in ("PLATFORM_EOD_NAV_SEMANTICS_UNKNOWN", "PLATFORM_SCHEMA_UNKNOWN")
    ):
        cli_reasons.append("PLATFORM_DAILY_MISSING")

    if "trades_csv" in platform_raw:
        platform_trades, p_tr_reasons = _parse_platform_trades(
            platform_raw["trades_csv"], "platform_trades_csv", adapters
        )
        if p_tr_reasons:
            cli_reasons.extend(p_tr_reasons)
            platform_trades = None
        else:
            platform_trades_source = "trades_csv"
            if isinstance(win_start, str) and isinstance(win_end, str):
                if any(not (win_start <= t["date"] <= win_end) for t in platform_trades):
                    cli_reasons.append("PLATFORM_SCHEMA_UNKNOWN")
    elif platform_log_orders:
        platform_fill_missing = True
        platform_trades_source = "log_orders_no_fill"
        platform_trades = []
        for o in platform_log_orders:
            platform_trades.append(
                {
                    "date": o.get("date"),
                    "datetime": None,
                    "code": o.get("code"),
                    "raw_code": o.get("code"),
                    "side": o.get("side"),
                    "qty": str(o.get("qty")),
                    "price": None,
                    "pnl": None,
                }
            )
        cli_reasons.append("PLATFORM_FILL_PRICE_MISSING")
    else:
        if "trades_csv" not in platform_raw:
            # platform may have Log.txt with zero orders; still no per-trade fill
            if "log" in platform_raw:
                platform_fill_missing = True
                platform_trades_source = "log_orders_empty"
                platform_trades = []
                cli_reasons.append("PLATFORM_FILL_PRICE_MISSING")
            else:
                cli_reasons.append("PLATFORM_TRADES_MISSING")
    if platform_trades:
        trade_dates.update(t["date"] for t in platform_trades if _is_iso_date(t.get("date")))
    if platform_log_orders:
        trade_dates.update(o["date"] for o in platform_log_orders if _is_iso_date(o.get("date")))

    # Frozen params -> evaluator frozen subset.
    eval_frozen = {k: params.get(k) for k in w5a.REQUIRED_FROZEN_FIELDS if k in params}
    # K-1 also requires evaluator-side optional hashes when present validated there; subset is fine.
    initial_dec = _parse_dec(params.get("initial_capital"))
    initial_frac = Fraction(initial_dec) if initial_dec is not None and initial_dec > 0 else None

    # Selection evidence (tech_etf logs vs structural strategies).
    sel = extract_selection_evidence(
        strategy_id,
        local_log_text=local_log_text,
        platform_log_text=platform_log_text,
        dates=dates,
        top_n=top_n if top_n is not None else -1,
        trade_dates=trade_dates,
    )
    structural_missing = False
    sel_reasons: list[str] = []
    if strategy_id in ("canslim", "weekly_smallcap"):
        structural_missing = True
        sel_reasons.append("NO_SELECTION_EVIDENCE_STRUCTURAL")
        cli_reasons.extend(sel_reasons)
    elif strategy_id == "tech_etf":
        if sel["status"] != "OK":
            sel_reasons.extend(sel.get("reasons", []))
            cli_reasons.extend(sel_reasons)
            if any("LOG" in r or "RANK" in r or "WEIGHT" in r or "TRADE" in r or "SID" in r for r in sel_reasons):
                pass
    else:
        sel_reasons.append("UNKNOWN_STRATEGY")

    # Recompute formal metrics locally and for platform from exports.
    local_metrics, local_pairs, local_minfo = _compute_metrics_from_exports(
        local_daily, local_trades, initial_frac
    )
    platform_metrics, platform_pairs, platform_minfo = _compute_metrics_from_exports(
        platform_daily, platform_trades, initial_frac
    )
    base_rules = suite.get("metric_rules") if _is_mapping(suite.get("metric_rules")) else dict(w5a.METRIC_RULES)
    local_rules = dict(base_rules)
    platform_rules = dict(base_rules)
    if local_pairs is not None:
        local_rules["closed_pairs"] = local_pairs
    if platform_pairs is not None:
        platform_rules["closed_pairs"] = platform_pairs

    local_side: dict[str, Any] = {
        "daily": [{"date": r["date"], "equity": r["equity"]} for r in local_daily],
        "metrics": local_metrics,
        "metric_rules": local_rules,
        "benchmark": params.get("benchmark"),
        "input_binding_verified": True,
        "evidence": "missing",
    }
    platform_side: dict[str, Any] = {
        "daily": [{"date": r["date"], "equity": r["equity"]} for r in (platform_daily or [])],
        "metrics": platform_metrics,
        "metric_rules": platform_rules,
        "benchmark": (
            platform_summary_obj.get("benchmark")
            if isinstance(platform_summary_obj.get("benchmark"), str)
            else params.get("benchmark")
        ),
        "input_binding_verified": True,
        "evidence": "missing",
    }
    if strategy_id == "tech_etf" and sel["status"] == "OK" and sel.get("decisions"):
        local_side["decisions"] = sel["decisions"]["local"]
        local_side["evidence"] = "explicit"
        platform_side["decisions"] = sel["decisions"]["platform"]
        platform_side["evidence"] = "explicit"

    formal = args.platform_kind == "ptrade"
    case = {
        "schema_version": CASE_SCHEMA_VERSION,
        "strategy_id": strategy_id,
        "formal": formal,
        "frozen": eval_frozen,
        "dates": dates,
        "local": local_side,
        "platform": platform_side,
    }
    eval_result = w5a.evaluate_w5(case)

    # CLI-level precheck reasons (all blocking UNKNOWN).
    cli_reasons = _dedupe_list(cli_reasons)
    if args.platform_kind == "qmt":
        cli_reasons.append("QMT_DIAGNOSTIC_ONLY")
        cli_reasons = _dedupe_list(cli_reasons)
    blocking = _dedupe_list(cli_reasons + list(eval_result.get("blocking_reasons", [])))
    if args.platform_kind == "qmt":
        verdict = "UNKNOWN"
        exit_code = 2
        formal_w5 = False
    elif cli_reasons:
        verdict = "UNKNOWN"
        exit_code = 2
        formal_w5 = False
    else:
        verdict = eval_result["verdict"]
        exit_code = int(eval_result["exit_code"])
        formal_w5 = verdict == "PASS"
    if verdict == "PASS":
        blocking = []
    first_divergence = eval_result.get("first_divergence")
    if cli_reasons and first_divergence is None:
        first_divergence = {
            "dimension": "validity",
            "date": None,
            "local": None,
            "platform": None,
            "reason": cli_reasons[0],
        }
    if cli_reasons and (first_divergence is None or first_divergence.get("dimension") == "validity"):
        if first_divergence is None:
            first_divergence = {
                "dimension": "validity",
                "date": None,
                "local": None,
                "platform": None,
                "reason": cli_reasons[0],
            }

    self_local = _sanitize_self_reported(local_metrics_obj.get("summary"))
    self_platform = _sanitize_self_reported(platform_summary_obj)

    trade_rows, trade_diag = _diagnostic_trades(local_trades, platform_trades, platform_fill_missing)
    curve_rows, curve_diag = _compute_curve_rows(local_daily, platform_daily, dates, initial_frac)

    # Selection diff CSV.
    sel_rows: list[list[Any]] = []
    logic_dim = eval_result["dimensions"]["logic"]
    per_day = logic_dim.get("per_day") or []
    logic_reasons = logic_dim.get("reasons") or []
    if per_day:
        for pd in per_day:
            day_status = pd.get("status")
            day_reason = ""
            if day_status == "UNKNOWN":
                day_reason = logic_reasons[0] if logic_reasons else "SELECTION_EVIDENCE_MISSING"
            elif day_status == "EXCEEDS":
                day_reason = "SELECTION_ORDER_ERROR" if pd.get("order_error") else (
                    "SELECTION_SYMMETRIC_DIFF" if pd.get("symmetric_difference") else "WEIGHT_MISMATCH"
                )
            sel_rows.append(
                [
                    pd.get("date"),
                    "|".join(pd.get("local_codes", [])),
                    "|".join(pd.get("platform_codes", [])),
                    pd.get("symmetric_difference"),
                    "true" if pd.get("order_error") else "false",
                    "true" if pd.get("weight_diff") else "false",
                    day_status,
                    day_reason,
                ]
            )
    elif dates:
        reason = sel_reasons[0] if sel_reasons else "SELECTION_EVIDENCE_MISSING"
        for d in dates:
            sel_rows.append([d, "", "", "", "false", "false", "UNKNOWN", reason])

    # Metric diff CSV.
    metric_rows: list[list[Any]] = []
    mper = eval_result["dimensions"]["metrics"].get("per_key", {})
    for k in w5a.METRIC_KEYS:
        it = mper.get(k, {})
        metric_rows.append(
            [
                k,
                it.get("local"),
                it.get("platform"),
                it.get("delta"),
                it.get("limit"),
                it.get("status"),
                it.get("reason") or "",
            ]
        )

    sel_detail = sel.get("detail") if isinstance(sel.get("detail"), Mapping) else None
    log_line_records = {
        "local": (sel_detail or {}).get("local_ext", {}).get("line_records", []) if sel_detail else [],
        "platform": (sel_detail or {}).get("platform_ext", {}).get("line_records", []) if sel_detail else [],
    }
    input_hashes_brief = {item["role"]: item["sha256"] for item in inputs}
    attribution = (
        "STRUCTURAL_SELECTION_EVIDENCE_MISSING"
        if structural_missing
        else "PRECHECK_OR_PARAMETER"
        if cli_reasons
        else "DIMENSION_DEFINITE_VIOLATION"
        if verdict == "FAIL"
        else "NONE"
        if verdict == "PASS"
        else "EVIDENCE_INSUFFICIENT"
    )
    diagnostic = {
        "local_trades": trade_diag["local_trades"],
        "platform_trades": trade_diag["platform_trades"],
        "trades_compared": trade_diag["trades_compared"],
        "trades_matched": trade_diag["trades_matched"],
        "platform_fill_price": trade_diag["platform_fill_price"],
        "platform_fill_time": trade_diag["platform_fill_time"],
        "selection_reasons": sel_reasons,
        "self_reported_local": self_local,
        "self_reported_platform": self_platform,
        "recomputed_local": local_metrics,
        "recomputed_platform": platform_metrics,
        "recomputed_meta_local": local_minfo,
        "recomputed_meta_platform": platform_minfo,
        "curve_end_diff": curve_diag.get("end_equity_diff_pp"),
        "positions_note": "逐日持仓快照未在标准导出中提供，不反推；仅使用 daily_stats/trades。",
        "attribution": attribution,
        "unknown_upstream": "UNKNOWN_UPSTREAM" if verdict == "UNKNOWN" else None,
        "log_line_records": log_line_records,
        "input_hashes_brief": input_hashes_brief,
        "platform_daily_source": platform_daily_source,
        "platform_trades_source": platform_trades_source,
        "formal_numeric_acceptance": False if args.platform_kind == "qmt" else (verdict == "PASS"),
        "qmt_numeric_tolerance": None,
        "extraction_mvo_fallback_dates": (
            (sel_detail or {}).get("combined", {}).get("mvo_fallback_dates", []) if sel_detail else []
        ),
    }

    command = ["python", "scripts/w5_platform_reconcile.py"] + list(argv)
    verdict_data = {
        "schema_version": "item172_w5_verdict_v1",
        "strategy_id": strategy_id,
        "platform_kind": args.platform_kind,
        "baseline_commit": suite.get("baseline_commit"),
        "verdict": verdict,
        "exit_code": exit_code,
        "formal_w5": formal_w5,
        "directions": "platform-local",
        "thresholds_version": w5a.THRESHOLDS_VERSION,
        "evaluator_version": w5a.EVALUATOR_VERSION,
        "tool_version": TOOL_VERSION,
        "dimensions": eval_result["dimensions"],
        "validity": eval_result["validity"],
        "metrics": {
            "per_key": mper,
            "recomputed_local": local_metrics,
            "recomputed_platform": platform_metrics,
            "self_reported_local": self_local,
            "self_reported_platform": self_platform,
        },
        "first_divergence": first_divergence,
        "blocking_reasons": blocking,
        "diagnostic": diagnostic,
        "inputs": inputs,
        "command": command,
        "generated_at": generated_at,
    }
    if args.platform_kind == "qmt":
        verdict_data["formal_numeric_acceptance"] = False
        verdict_data["sub_verdict"] = "DIAGNOSTIC_ONLY"

    report = _render_report(
        args=args,
        suite=suite,
        params=params,
        verdict_data=verdict_data,
        diagnostic=diagnostic,
        inputs=inputs,
        command=command,
        structural_missing=structural_missing,
        qmt_mode=args.platform_kind == "qmt",
        sel_detail=sel_detail,
        local_cfg_status=cfg_parse_reasons,
    )

    _write_text(out_dir / "verdict.json", json.dumps(verdict_data, ensure_ascii=False, indent=2, sort_keys=False))
    _write_text(out_dir / "quality_report.md", report)
    _write_text(
        out_dir / "diffs" / "selection_diff.csv",
        _csv_text(
            ["date", "local_codes", "platform_codes", "symmetric_difference", "order_error", "weight_diff", "status", "reason"],
            sel_rows,
        ),
    )
    _write_text(
        out_dir / "diffs" / "curve_diff.csv",
        _csv_text(["date", "N_platform", "N_local", "d_pp", "exceeds"], curve_rows),
    )
    _write_text(
        out_dir / "diffs" / "metric_diff.csv",
        _csv_text(["metric", "local", "platform", "delta", "limit", "status", "reason"], metric_rows),
    )
    _write_text(
        out_dir / "diffs" / "trades_match.csv",
        _csv_text(
            [
                "index",
                "local_time",
                "platform_time",
                "local_code",
                "platform_code",
                "local_side",
                "platform_side",
                "local_price",
                "platform_price",
                "local_qty",
                "platform_qty",
                "match_status",
                "reason",
            ],
            trade_rows,
        ),
    )

    # MANIFEST over everything except itself.
    manifest_lines: list[str] = []
    for path in sorted(out_dir.rglob("*"), key=lambda p: p.relative_to(out_dir).as_posix()):
        if not path.is_file():
            continue
        rel = path.relative_to(out_dir).as_posix()
        if rel == "MANIFEST-SHA256.txt":
            continue
        manifest_lines.append(f"{_sha256(path.read_bytes())}  {rel}")
    _write_text(out_dir / "MANIFEST-SHA256.txt", "\n".join(manifest_lines) + "\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
