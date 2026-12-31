# -*- coding: utf-8 -*-
"""Item 172 C4b · T1 offline three-benchmark acceptance orchestrator (3 x 2 cells).

T1 is an OFFLINE end-to-end acceptance runner: real source conversion + PTrade
static/dual-track/lookahead/encoding checks + QMT static checks (Py3.6/GBK/
D-30/no-file-IO/API whitelist/8 WARN/T+1 disclosure) + optional PTrade shadow
zero-tolerance comparison against a frozen offline slice. It never connects to
a platform/client/network/production database and never writes inside the repo.

T1-A / T1-B boundary (C4):
    T1-A = zero-history-db run: 6-cell real conversion + static/dual-track/
           lookahead/QMT static checks. When the PTrade shadow slice is not
           provided, PTrade cells are UNKNOWN / SHADOW_SLICE_NOT_PROVIDED.
    T1-B = consumes a ``frozen_slice_v1`` frozen offline slice. That contract
           must be aligned by the coordinator and the waterline role before a
           real T1-B run; until aligned only T1-A may run.

C4a errata #3 reference: the frozen metric-rules identity is grounded in
``quantstudio/strategy_compiler/validators/w5_acceptance.py:294-295``.
QMT validator path: ``quantstudio/strategy_compiler/portability_rules.py``.

Exit codes (T1): 0 = 6/6 PASS; 1 = any BLOCK/FAIL; 2 = UNKNOWN only;
3 = input/environment error (priority 3 > 1 > 2 > 0).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping

_SCRIPT_PATH = Path(__file__).resolve()
_REPO_ROOT = _SCRIPT_PATH.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import quantstudio.strategy_compiler.portability_rules as portability_rules  # noqa: E402
from quantstudio.strategy_compiler.portability_rules import validate_qmt_portability  # noqa: E402
from quantstudio.strategy_compiler.validators import w5_acceptance as w5a  # noqa: E402
from quantstudio.strategy_compiler.validators.scan_lookahead import scan_lookahead  # noqa: E402
from quantstudio.strategy_compiler.validators.validate_local_strategy import (  # noqa: E402
    validate_local_strategy,
)
from quantstudio.strategy_compiler.validators.validate_ptrade_portability import (  # noqa: E402
    validate_ptrade_portability,
)

SCHEMA_VERSION = "item172_t1_acceptance_v1"
TOOL_VERSION = "item172-c4b-t1-v1"
SLICE_SCHEMA_VERSION = "item172_frozen_slice_v1"
REPORT_SCHEMA_VERSION = "item172_t1_report_v1"
DISALLOWED_FORMAL_CLAIMS = ("正式 W5 通过", "阶段 1A 收敛")
ERRATA3_BASIS = "w5_acceptance.py:294-295"

# W-04 suite parameter hard contract (T1-B hardening; fail-closed).
EXPECTED_SUITE_COSTS = {
    "commission_rate": "0.00035", "min_commission": "5.0", "stamp_tax_rate_default": "0.001",
    "stamp_tax_rate_sell_after_20230828": "0.0005", "transfer_fee_rate": "0.00001",
    "slippage_rate": "0.0",
}
EXPECTED_SUITE_SLIPPAGE = "0.0"
EXPECTED_SUITE_BENCHMARK = "000300.SS"
EXPECTED_SUITE_CURRENCY = "CNY"
EXPECTED_SUITE_DECISION_PRECISION = 3

# W-02 core frozen-slice data precheck (13 tables incl. W-08 dividends).
CORE_SLICE_TABLES = ("stock_daily", "etf_daily", "index_daily", "stock_basic", "etf_basic",
                     "stock_daily_valuation", "stock_float_share", "fin_indicator", "stock_namechange",
                     "stock_delist", "stock_dividend", "etf_dividend", "trade_calendar")
SLICE_REQUIRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "stock_daily": "code time open high low close preClose suspendFlag volume amount pctChg close_front open_front high_front low_front".split(),
    "etf_daily": "code time open high low close preClose volume amount pctChg close_front open_front high_front low_front".split(),
    "index_daily": "code time open high low close".split(),
    "stock_basic": "code name list_date delist_date list_status exchange".split(),
    "etf_basic": "code name list_date delist_date exchange status".split(),
    "stock_daily_valuation": "code time circ_mv total_mv pe_ttm pb free_share turnover_rate".split(),
    "stock_float_share": "code end_date ann_date free_share total_share circ_mv total_mv".split(),
    "fin_indicator": "code ann_date end_date eps bps roe".split(),
    "stock_namechange": "code change_date name_before name_after status_after".split(),
    "stock_delist": "code list_date delist_date market".split(),
    "stock_dividend": "code ex_date cash_div_before_tax cash_div_after_tax cash_div stk_div".split(),
    "etf_dividend": "code ex_date div_cash div_proc".split(),
    "trade_calendar": "cal_date is_open exchange".split(),
}
SLICE_DUPLICATE_KEY_SPECS = (
    ("stock_daily", ("code", "time")), ("etf_daily", ("code", "time")),
    ("index_daily", ("code", "time")), ("stock_daily_valuation", ("code", "time")),
    ("trade_calendar", ("cal_date", "exchange")), ("stock_dividend", ("code", "ex_date")),
    ("etf_dividend", ("code", "ex_date")),
)
SLICE_WARMUP_DAYS_REQUIRED = 260
SLICE_ETF_WARMUP_DAYS_REQUIRED = 253
_REPARSE_POINT_ATTR = 0x400

STRATEGY_ORDER = ("canslim", "weekly_smallcap", "tech_etf")
TARGET_ORDER = ("ptrade", "qmt")
EXPECTED_CELL_PAIRS = tuple(
    (sid, target) for sid in STRATEGY_ORDER for target in TARGET_ORDER
)
QMT_WARN_RULE_IDS = ("QMT-POS-FIELD-UNIMPL", "QMT-FEE-COMMISSION-TRI", "QMT-FEE-STAMP-BUY",
                     "QMT-FEE-TRANSFER-ALIAS", "QMT-DAT-NULL-TRIPLE", "QMT-CODE-FORM-MASK",
                     "QMT-FEE-STAMP-PERIOD", "QMT-LIMIT-BOARD-FIDELITY")

T1_A_SCOPE = (
    "T1-A（零历史库立跑）：6 格真实转换 + 静态/双轨/前视/QMT 静检；"
    "PTrade 影子未提供时记 UNKNOWN/SHADOW_SLICE_NOT_PROVIDED"
)
T1_B_SCOPE = (
    "T1-B（消费 frozen_slice_v1 冻结离线切片）：该契约须在实跑 T1-B 前由总控"
    "与水位线岗确认对齐；未对齐前仅跑 T1-A"
)
NOT_FORMAL_W5 = "T1 离线验收不构成正式 W5 结论；正式 W5 结论须待 T2 真平台对账"

TABLE_HEADERS: dict[str, list[str]] = {
    "cells": [
        "strategy_id", "strategy_name", "target", "cell_status",
        "conversion_status", "shadow_status", "qmt_real_status",
        "blocking_count", "warning_count", "artifact_rel_path",
        "artifact_sha256", "attribution_primary", "next_action",
    ],
    "checks": [
        "strategy_id", "target", "check_id", "label_zh", "status", "blocking",
        "rule_ids", "locations", "messages", "attribution_primary",
    ],
    "artifacts": [
        "strategy_id", "target", "role", "rel_path", "bytes", "sha256",
        "encoding", "bom", "line_endings", "note",
    ],
    "blockers": [
        "strategy_id", "target", "code", "severity", "phase", "rule_id",
        "location", "message", "attribution_primary", "attribution_secondary",
        "c3_followup_candidate", "next_action",
    ],
    "trades_compare": [
        "strategy_id", "row_index", "datetime", "code", "action", "volume",
        "price", "commission", "tax", "pnl", "amount", "fields_diff",
        "match_status", "reason",
    ],
    "nav_diff": [
        "strategy_id", "date", "orig_total_asset", "conv_total_asset", "diff",
        "diff_pp", "cash_diff", "market_value_diff", "positions_diff", "status",
    ],
    "position_diff": [
        "strategy_id", "date", "orig_cash", "conv_cash", "cash_diff",
        "orig_market_value", "conv_market_value", "mv_diff",
        "positions_summary_match", "status",
    ],
    "signals_compare": [
        "strategy_id", "date", "signal_type", "orig_value", "conv_value",
        "match_status", "reason",
    ],
}


class InputError(Exception):
    """Input/environment error -> CLI exit 3 (no half-written --out)."""


class ShadowSafetyError(Exception):
    """Hard safety assertion failure for the PTrade shadow adapter."""


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _normalize_lf(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _is_mapping(v: Any) -> bool:
    return isinstance(v, Mapping)


def _is_hex64(v: Any) -> bool:
    return isinstance(v, str) and bool(re.fullmatch(r"[0-9a-f]{64}", v))


def _is_hex_commit(v: Any) -> bool:
    return isinstance(v, str) and bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", v))


def _is_iso_date(v: Any) -> bool:
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _valid_generated_at(v: Any) -> bool:
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _write_text_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    path.write_bytes(data)


def _write_json_lf(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    import io

    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue().encode("utf-8"))


_ABS_TOKEN_RE = re.compile(r"(?i)(?:[A-Z]:[\\/]|/Users/|/home/)[^\s\"'<>|,;)]+")
_CRED_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|token|secret|password|passwd|pwd)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"(?i)\b(?:sk|pk)[-_][A-Za-z0-9_-]{16,}\b"),
)


def _sanitize_text(
    value: Any,
    *,
    out_dir: Path | None = None,
    repo_root: Path | None = None,
    slice_dir: Path | None = None,
    worktrees: list[Path] | None = None,
) -> str:
    text = "" if value is None else str(value)
    roots: list[tuple[Path | None, str]] = [
        (out_dir, "<T1>"),
        (repo_root, "<REPO>"),
        (slice_dir, "<SLICE>"),
    ]
    for wt in worktrees or []:
        roots.append((wt, "<WORKTREE>"))
    for root, token in roots:
        if root is None:
            continue
        for variant in {str(root), str(root).replace("\\", "/"), str(root).replace("/", "\\")}:
            if variant:
                text = re.sub(re.escape(variant), token, text, flags=re.IGNORECASE)
    text = _ABS_TOKEN_RE.sub(lambda m: Path(m.group(0)).name or "<path>", text)
    for rx in _CRED_PATTERNS:
        text = rx.sub("[REDACTED]", text)
    return text


def _sanitize_obj(
    obj: Any,
    *,
    out_dir: Path | None = None,
    repo_root: Path | None = None,
    slice_dir: Path | None = None,
    worktrees: list[Path] | None = None,
) -> Any:
    if isinstance(obj, str):
        return _sanitize_text(
            obj, out_dir=out_dir, repo_root=repo_root, slice_dir=slice_dir, worktrees=worktrees
        )
    if isinstance(obj, list):
        return [
            _sanitize_obj(x, out_dir=out_dir, repo_root=repo_root, slice_dir=slice_dir, worktrees=worktrees)
            for x in obj
        ]
    if isinstance(obj, dict):
        return {
            str(k): _sanitize_obj(v, out_dir=out_dir, repo_root=repo_root, slice_dir=slice_dir, worktrees=worktrees)
            for k, v in obj.items()
        }
    return obj


def _rel_posix(path: Path, root: Path) -> str | None:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def _base_child_env(repo_root: Path, data_root: Path) -> dict[str, str]:
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(repo_root) + (os.pathsep + existing if existing else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONIOENCODING"] = "utf-8"
    env["QUANTSTUDIO_DATA_ROOT"] = str(data_root)
    return env


def _git_worktree_roots(repo_root: Path) -> list[Path]:
    """Resolve repo root + all linked worktrees; fail-closed on any git failure."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except Exception as exc:  # noqa: BLE001 (TimeoutExpired/OSError included)
        raise InputError("GIT_WORKTREE_LIST_FAILED:" + type(exc).__name__) from exc
    if proc.returncode != 0:
        raise InputError(f"GIT_WORKTREE_LIST_FAILED:rc={proc.returncode}")
    roots = [Path(repo_root).resolve()]
    parsed = 0
    for line in proc.stdout.splitlines():
        if line.startswith("worktree "):
            raw = line[len("worktree "):].strip()
            if raw:
                parsed += 1
                p = Path(raw).resolve()
                if p not in roots:
                    roots.append(p)
    if parsed == 0:
        raise InputError("GIT_WORKTREE_LIST_FAILED:no_worktree_lines")
    return roots


def _git_head_commit(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        if proc.returncode == 0:
            value = proc.stdout.strip()
            if _is_hex_commit(value):
                return value
    except Exception:  # noqa: BLE001
        pass
    return "UNKNOWN"


# ---------------------------------------------------------------------------
# C4a interface loading (read-only reuse; never evaluate_w5 / main)
# ---------------------------------------------------------------------------


def _require_reconcile_interface(mod: Any) -> None:
    for name in ("_validate_suite", "_strategy_entry", "extract_tech_etf_log"):
        if not hasattr(mod, name) or not callable(getattr(mod, name)):
            raise InputError("C4A_INTERFACE_MISSING")


def _load_reconcile_module(repo_root: Path) -> Any:
    path = Path(repo_root) / "scripts" / "w5_platform_reconcile.py"
    if not path.is_file():
        raise InputError("C4A_INTERFACE_MISSING")
    try:
        spec = importlib.util.spec_from_file_location(
            "item172_w5_platform_reconcile_t1_readonly", str(path)
        )
        if spec is None or spec.loader is None:
            raise InputError("C4A_INTERFACE_MISSING")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    except InputError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise InputError("C4A_INTERFACE_MISSING") from exc
    _require_reconcile_interface(mod)
    return mod


def _load_report_module(repo_root: Path) -> Any:
    path = Path(repo_root) / "scripts" / "item172_acceptance_report.py"
    if not path.is_file():
        raise InputError("REPORT_RENDERER_MISSING")
    try:
        spec = importlib.util.spec_from_file_location(
            "item172_acceptance_report_t1_readonly", str(path)
        )
        if spec is None or spec.loader is None:
            raise InputError("REPORT_RENDERER_MISSING")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except InputError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise InputError("REPORT_RENDERER_MISSING") from exc


# ---------------------------------------------------------------------------
# Preflight: suite, sources, output path, generated_at, frozen slice
# ---------------------------------------------------------------------------


def _expected_w5_thresholds() -> dict[str, Any]:
    def _frac_str(frac: Any) -> str:
        from decimal import localcontext

        with localcontext() as ctx:
            ctx.prec = 50
            val = Decimal(frac.numerator) / Decimal(frac.denominator)
            text = format(val, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    return {
        "selection_symmetric_diff": 0,
        "selection_order_errors": 0,
        "weight_exact_at_decision_precision": True,
        "curve_max_abs_pp": _frac_str(w5a.CURVE_MAX_ABS_PP),
        "curve_rms_pp": _frac_str(w5a.CURVE_RMS_PP),
        "metric_pct_abs_pp": _frac_str(w5a.METRIC_PCT_ABS_PP),
        "sharpe_abs": _frac_str(w5a.SHARPE_ABS),
        "trades_diff": w5a.TRADES_DIFF,
    }


def _suite_param_contract_error(costs: Any, slippage: Any, benchmark: Any, currency: Any,
                                decision_precision: Any, metric_rules: Any = "__UNCHECKED__") -> str | None:
    """W-04 hard parameter contract; returns error code suffix or None."""
    ok_costs = (_is_mapping(costs) and set(costs.keys()) == set(EXPECTED_SUITE_COSTS)
                and all(isinstance(costs.get(k), str) and costs.get(k) == v for k, v in EXPECTED_SUITE_COSTS.items()))
    if not ok_costs: return "costs"
    if not isinstance(slippage, str) or slippage != EXPECTED_SUITE_SLIPPAGE: return "slippage"
    try:
        if Decimal(slippage) != Decimal(str(costs["slippage_rate"])): return "slippage"
    except (InvalidOperation, ValueError):
        return "slippage"
    if benchmark != EXPECTED_SUITE_BENCHMARK: return "benchmark"
    if currency != EXPECTED_SUITE_CURRENCY: return "currency"
    if (isinstance(decision_precision, bool) or not isinstance(decision_precision, int)
            or decision_precision != EXPECTED_SUITE_DECISION_PRECISION):
        return "decision_precision"
    if metric_rules != "__UNCHECKED__" and metric_rules != w5a.METRIC_RULES:
        return "metric_rules"
    return None


def _load_suite(suite_path: Path, reconcile_mod: Any) -> dict[str, Any]:
    try:
        if not suite_path.is_file():
            raise InputError("SUITE_INVALID:missing")
        raw = suite_path.read_bytes()
    except InputError:
        raise
    except OSError as exc:
        raise InputError("SUITE_INVALID:unreadable") from exc
    try:
        suite = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError("SUITE_INVALID:json") from exc
    if not _is_mapping(suite):
        raise InputError("SUITE_INVALID:root")
    param_err = _suite_param_contract_error(
        suite.get("costs"),
        suite.get("slippage"),
        suite.get("benchmark"),
        suite.get("currency"),
        suite.get("decision_precision"),
        suite.get("metric_rules"),
    )
    if param_err is not None:
        raise InputError(f"SUITE_PARAM_CONTRACT_MISMATCH:{param_err}")
    try:
        reasons = reconcile_mod._validate_suite(suite)
    except Exception as exc:  # noqa: BLE001
        raise InputError("C4A_INTERFACE_MISSING") from exc
    if not isinstance(reasons, list):
        raise InputError("C4A_INTERFACE_MISSING")
    if reasons:
        raise InputError("SUITE_CONTRACT_MISMATCH:" + ",".join(str(r) for r in reasons))
    contract = suite.get("report_contract")
    if not _is_mapping(contract):
        raise InputError("SUITE_REPORT_CONTRACT_MISMATCH")
    if (
        contract.get("t1_html_sections") != 7
        or contract.get("encoding") != "utf-8"
        or contract.get("line_endings") != "lf"
        or contract.get("bom") is not False
    ):
        raise InputError("SUITE_REPORT_CONTRACT_MISMATCH")
    if suite.get("metric_rules") != w5a.METRIC_RULES:
        raise InputError("SUITE_PARAM_CONTRACT_MISMATCH:metric_rules")
    if suite.get("w5_thresholds") != _expected_w5_thresholds():
        raise InputError("SUITE_THRESHOLDS_MISMATCH")
    if suite.get("qmt_numeric_tolerance") is not None:
        raise InputError("SUITE_QMT_TOLERANCE_NOT_NULL")
    window = suite.get("window")
    if (
        not _is_mapping(window)
        or not _is_iso_date(window.get("start"))
        or not _is_iso_date(window.get("end"))
        or str(window.get("start")) > str(window.get("end"))
    ):
        raise InputError("SUITE_WINDOW_INVALID")
    try:
        cap = Decimal(str(suite.get("capital")))
    except (InvalidOperation, ValueError) as exc:
        raise InputError("SUITE_CAPITAL_INVALID") from exc
    if not cap.is_finite() or cap <= 0:
        raise InputError("SUITE_CAPITAL_INVALID")
    for key in ("benchmark", "adjustment", "engine_profile", "match_price_mode"):
        if not isinstance(suite.get(key), str) or not suite.get(key).strip():
            raise InputError(f"SUITE_FIELD_INVALID:{key}")
    strategies = suite.get("strategies")
    if not isinstance(strategies, list) or [s.get("id") if _is_mapping(s) else None for s in strategies] != list(STRATEGY_ORDER):
        raise InputError("SUITE_STRATEGIES_INVALID")
    return {
        "suite": suite,
        "raw": raw,
        "sha256": _sha256_bytes(raw),
        "bytes": len(raw),
    }


def _strategy_sources(
    suite: Mapping[str, Any], repo_root: Path
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    metas: list[dict[str, Any]] = []
    texts: dict[str, str] = {}
    for entry in suite.get("strategies") or []:
        if not _is_mapping(entry):
            raise InputError("SUITE_STRATEGIES_INVALID")
        sid = str(entry.get("id"))
        rel = entry.get("source_path")
        if not isinstance(rel, str) or not rel:
            raise InputError(f"STRATEGY_SOURCE_DRIFT:{sid}")
        path = Path(repo_root) / rel
        if not path.is_file():
            raise InputError(f"STRATEGY_SOURCE_DRIFT:{sid}")
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise InputError(f"STRATEGY_SOURCE_DRIFT:{sid}") from exc
        norm = _normalize_lf(raw)
        lf_sha = _sha256_bytes(norm)
        if lf_sha != entry.get("sha256") or len(norm) != entry.get("bytes"):
            raise InputError(f"STRATEGY_SOURCE_DRIFT:{sid}")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = raw.decode("gbk")
            except UnicodeDecodeError as exc:
                raise InputError(f"STRATEGY_SOURCE_DRIFT:{sid}") from exc
        texts[sid] = text
        metas.append(
            {
                "id": sid,
                "path": rel,
                "raw_bytes": len(raw),
                "raw_sha256": _sha256_bytes(raw),
                "lf_bytes": len(norm),
                "lf_sha256": lf_sha,
                "suite_sha256": entry.get("sha256"),
                "match": True,
            }
        )
    return metas, texts


def _validate_out_dir(
    out_dir: Path,
    repo_root: Path,
    worktrees: list[Path],
    suite_path: Path,
    slice_dir: Path | None,
) -> Path:
    out_res = Path(out_dir).resolve()
    for wt in worktrees:
        wt_res = Path(wt).resolve()
        if out_res == wt_res or wt_res in out_res.parents:
            raise InputError("OUT_DIR_IN_WORKTREE")
    if slice_dir is not None:
        slice_res = Path(slice_dir).resolve()
        if out_res == slice_res or slice_res in out_res.parents:
            raise InputError("OUT_DIR_IN_SLICE")
    if out_res == suite_path.resolve() or out_res == suite_path.resolve().parent:
        raise InputError("OUT_DIR_EQUALS_INPUT")
    if Path(out_dir).exists():
        if not Path(out_dir).is_dir():
            raise InputError("OUT_DIR_NOT_DIRECTORY")
        try:
            if any(Path(out_dir).iterdir()):
                raise InputError("OUT_DIR_NOT_EMPTY")
        except OSError as exc:
            raise InputError("OUT_DIR_UNREADABLE") from exc
    return out_res


def _production_data_paths(worktrees: list[Path], env: Mapping[str, str]) -> list[str]:
    paths: list[str] = []
    for wt in worktrees:
        wt_res = Path(wt).resolve()
        paths.append(str((wt_res / "data").resolve()))
        paths.append(str((wt_res / "data" / "quantstudio.db").resolve()))
    env_raw = env.get("QUANTSTUDIO_DATA_ROOT")
    if isinstance(env_raw, str) and env_raw.strip():
        try:
            paths.append(str(Path(env_raw).resolve()))
        except OSError:
            pass
        paths.append(env_raw)
    return paths


def _is_symlink_or_reparse(path: Path) -> bool:
    """True if path itself is a symlink or Windows reparse point (junction)."""
    try:
        if Path(path).is_symlink():
            return True
        st = os.lstat(os.fspath(path))
    except OSError:
        return False
    return bool((getattr(st, "st_file_attributes", 0) or 0) & _REPARSE_POINT_ATTR)


def _path_has_symlink_or_reparse(path: Any) -> bool:
    p = Path(os.path.abspath(os.fspath(path)))
    return any(_is_symlink_or_reparse(node) for node in [p, *p.parents])


def _has_git_ancestor(path: Any) -> bool:
    p = Path(os.path.abspath(os.fspath(path)))
    return any(os.path.lexists(os.fspath(node / ".git")) for node in [p, *p.parents])


def _assert_shadow_slice_safety(
    slice_arg: Any,
    repo_root: Path,
    worktrees: list[Path],
    env: Mapping[str, str],
) -> Path:
    raw_arg = os.fspath(slice_arg)
    raw_abs = Path(os.path.abspath(raw_arg))
    slice_res = Path(slice_arg).resolve()
    for wt in worktrees:
        wt_res = Path(wt).resolve()
        if slice_res == wt_res or wt_res in slice_res.parents:
            raise InputError("SHADOW_SLICE_IN_WORKTREE")
    env_raw = env.get("QUANTSTUDIO_DATA_ROOT")
    if isinstance(env_raw, str) and env_raw.strip():
        env_path = Path(env_raw)
        try:
            env_res = env_path.resolve()
        except OSError:
            env_res = env_path
        if slice_res == env_res or env_res in slice_res.parents:
            raise InputError("SHADOW_SLICE_IN_DATA_ROOT")
        if str(raw_arg) == env_raw:
            raise InputError("SHADOW_SLICE_EQUALS_DATA_ROOT")
    prod = {(Path(wt).resolve() / "data").resolve() for wt in worktrees}
    prod |= {(Path(wt).resolve() / "data" / "quantstudio.db").resolve() for wt in worktrees}
    for p in prod:
        if slice_res == p or p in slice_res.parents:
            raise InputError("SHADOW_SLICE_IN_WORKTREE")
    # W-06: reject symlink / reparse points in any path component (incl. self).
    if _path_has_symlink_or_reparse(raw_abs):
        raise InputError("SHADOW_SLICE_SYMLINK_OR_REPARSE")
    # W-06: reject any slice nested inside (or equal to) a git repository tree.
    if _has_git_ancestor(raw_abs):
        raise InputError("SHADOW_SLICE_IN_GIT_TREE")
    return slice_res


def _snapshot_dir_files(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    if not root.is_dir():
        return snap
    for p in sorted(root.rglob("*")):
        if p.is_file():
            try:
                snap[p.relative_to(root).as_posix()] = _sha256_file(p)
            except OSError:
                snap[p.relative_to(root).as_posix()] = "UNREADABLE"
    return snap


def _epoch_ms_beijing(date_str: str) -> int:
    dt = datetime.strptime(str(date_str), "%Y-%m-%d").replace(tzinfo=timezone(timedelta(hours=8)))
    return int(dt.timestamp()) * 1000


def _validate_shadow_slice_data(db_res: Path, suite: Mapping[str, Any]) -> dict[str, Any]:
    """W-02 hard precheck: 13 core tables, key columns, keys, coverage, warmup, benchmark."""
    reasons: list[str] = []
    summary: dict[str, Any] = {"tables": 0, "window_open_days": 0, "warmup_open_days": 0,
                               "benchmark_days": 0, "duplicates": 0, "missing_tables": []}
    try:
        import duckdb
        con = duckdb.connect(str(db_res), read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise InputError("SHADOW_SLICE_INVALID:SLICE_DB_UNAVAILABLE:" + type(exc).__name__) from exc
    try:
        w = suite.get("window") or {}
        ws, we = _epoch_ms_beijing(str(w.get("start"))), _epoch_ms_beijing(str(w.get("end")))
        existing = {str(r[0]) for r in con.execute("SHOW TABLES").fetchall()}
        cols: dict[str, set[str]] = {}
        for t in CORE_SLICE_TABLES:
            if t not in existing:
                reasons.append(f"SLICE_TABLE_MISSING:{t}"); summary["missing_tables"].append(t); continue
            cols[t] = {str(r[0]) for r in con.execute(f'DESCRIBE "{t}"').fetchall()}
            reasons.extend(f"SLICE_COLUMN_MISSING:{t}:{c}" for c in SLICE_REQUIRED_COLUMNS[t] if c not in cols[t])
        summary["tables"] = len(CORE_SLICE_TABLES) - len(summary["missing_tables"])
        for t, keys in SLICE_DUPLICATE_KEY_SPECS:
            if t in existing and all(k in cols.get(t, set()) for k in keys):
                expr = ", ".join(f'"{k}"' for k in keys)
                n = int(con.execute(f'SELECT COUNT(*) FROM (SELECT {expr} FROM "{t}" GROUP BY {expr} HAVING COUNT(*)>1)').fetchone()[0])
                if n:
                    reasons.append(f"SLICE_DUPLICATE_KEY:{t}"); summary["duplicates"] += n
        window: list[int] = []; warmup: list[int] = []
        if "trade_calendar" in existing and {"cal_date", "is_open", "exchange"} <= cols.get("trade_calendar", set()):
            window = sorted({int(r[0]) for r in con.execute("SELECT cal_date FROM trade_calendar WHERE exchange='SSE' AND is_open AND cal_date BETWEEN ? AND ?", [ws, we]).fetchall() if r[0] is not None})
            warmup = sorted({int(r[0]) for r in con.execute("SELECT cal_date FROM trade_calendar WHERE exchange='SSE' AND is_open AND cal_date < ? ORDER BY cal_date DESC LIMIT ?", [ws, SLICE_WARMUP_DAYS_REQUIRED]).fetchall() if r[0] is not None})
        if not window: reasons.append("SLICE_WINDOW_COVERAGE_MISSING:trade_calendar:0")
        if len(warmup) < SLICE_WARMUP_DAYS_REQUIRED: reasons.append("SLICE_CALENDAR_WARMUP_INSUFFICIENT")
        summary["window_open_days"], summary["warmup_open_days"] = len(window), len(warmup)
        wset, wmset = set(window), set(warmup)

        def days(t: str, cond: str, params: list[Any]) -> set[int]:
            if t not in existing or "time" not in cols.get(t, set()):
                return set()
            return {int(r[0]) for r in con.execute(f'SELECT DISTINCT time FROM "{t}" WHERE {cond}', params).fetchall() if r[0] is not None}

        for t, ds in (("stock_daily", days("stock_daily", "time BETWEEN ? AND ?", [ws, we])),
                      ("stock_daily_valuation", days("stock_daily_valuation", "time BETWEEN ? AND ?", [ws, we])),
                      ("etf_daily", days("etf_daily", "time BETWEEN ? AND ?", [ws, we]))):
            if wset and wset - ds:
                reasons.append(f"SLICE_WINDOW_COVERAGE_MISSING:{t}:{len(wset - ds)}")
        if wmset:
            miss_w = len(wmset - days("stock_daily", "time < ?", [ws]))
            if miss_w: reasons.append(f"SLICE_WARMUP_INSUFFICIENT:stock_daily:{miss_w}")
        if "etf_daily" in existing and {"code", "time"} <= cols.get("etf_daily", set()):
            for (code,) in con.execute("SELECT DISTINCT code FROM etf_daily").fetchall():
                cnt = int(con.execute("SELECT COUNT(DISTINCT time) FROM etf_daily WHERE code = ? AND time < ?", [code, ws]).fetchone()[0])
                if cnt < SLICE_ETF_WARMUP_DAYS_REQUIRED:
                    reasons.append(f"SLICE_WARMUP_INSUFFICIENT:etf_daily:{code}:{cnt}")
        bdays: set[int] = set()
        if "index_daily" in existing and {"code", "time"} <= cols.get("index_daily", set()):
            bdays = {int(r[0]) for r in con.execute("SELECT DISTINCT time FROM index_daily WHERE code IN ('000300','000300.SH','000300.SS') AND time <= ?", [we]).fetchall() if r[0] is not None}
        summary["benchmark_days"] = len(bdays)
        required = wset | wmset
        if required and required - bdays:
            reasons.append(f"SLICE_BENCHMARK_COVERAGE_MISSING:000300:{len(required - bdays)}")
    except Exception as exc:  # noqa: BLE001
        reasons.append("SLICE_DATA_QUERY_FAILED:" + type(exc).__name__)
    finally:
        try: con.close()
        except Exception: pass  # noqa: BLE001
    if reasons: raise InputError("SHADOW_SLICE_INVALID:" + ",".join(dict.fromkeys(reasons)))
    return summary


def validate_shadow_slice(
    slice_arg: Any,
    suite: Mapping[str, Any],
    repo_root: Path,
    worktrees: list[Path],
    env: Mapping[str, str],
) -> dict[str, Any]:
    slice_res = _assert_shadow_slice_safety(slice_arg, repo_root, worktrees, env)
    reasons: list[str] = []
    warnings: list[str] = []
    if not slice_res.is_dir():
        raise InputError("SHADOW_SLICE_INVALID:SLICE_DIR_MISSING")
    manifest_path = slice_res / "frozen_slice.json"
    if _is_symlink_or_reparse(manifest_path):
        raise InputError("SHADOW_SLICE_INVALID:SLICE_MANIFEST_SYMLINK_OR_REPARSE")
    if not manifest_path.is_file():
        raise InputError("SHADOW_SLICE_INVALID:SLICE_MANIFEST_MISSING")
    try:
        manifest_raw = manifest_path.read_bytes()
        manifest = json.loads(manifest_raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError("SHADOW_SLICE_INVALID:SLICE_MANIFEST_INVALID_JSON") from exc
    if not _is_mapping(manifest):
        raise InputError("SHADOW_SLICE_INVALID:SLICE_MANIFEST_INVALID_JSON")
    if manifest.get("schema_version") != SLICE_SCHEMA_VERSION:
        reasons.append("SLICE_SCHEMA_MISMATCH")
    if not isinstance(manifest.get("backup_id"), str) or not manifest.get("backup_id").strip():
        reasons.append("SLICE_BACKUP_ID_MISSING")
    if manifest.get("wal_closed") is not True:
        reasons.append("SLICE_WAL_NOT_CLOSED")
    if "captured_at" in manifest and not _valid_generated_at(manifest.get("captured_at")):
        reasons.append("SLICE_CAPTURED_AT_INVALID")
    db_file = manifest.get("db_file")
    db_res: Path | None = None
    if not isinstance(db_file, str) or not db_file.strip():
        reasons.append("SLICE_DB_FILE_INVALID")
    else:
        candidate = Path(db_file)
        if candidate.is_absolute() or ".." in candidate.parts:
            reasons.append("SLICE_DB_FILE_ESCAPE")
        else:
            raw_db_path = slice_res / candidate
            if _path_has_symlink_or_reparse(raw_db_path):
                reasons.append("SLICE_DB_SYMLINK_OR_REPARSE")
                db_res = None
            else:
                db_res = raw_db_path.resolve()
                if db_res != slice_res and slice_res not in db_res.parents:
                    reasons.append("SLICE_DB_FILE_ESCAPE")
                elif not db_res.is_file():
                    reasons.append("SLICE_DB_MISSING")
    db_sha = manifest.get("db_sha256")
    db_bytes = manifest.get("db_bytes")
    if not _is_hex64(db_sha):
        reasons.append("SLICE_DB_SHA_INVALID")
    if not isinstance(db_bytes, int) or isinstance(db_bytes, bool) or db_bytes < 0:
        reasons.append("SLICE_DB_BYTES_INVALID")
    if db_res is not None and db_res.is_file() and not reasons:
        try:
            raw_db = db_res.read_bytes()
        except OSError:
            reasons.append("SLICE_DB_UNREADABLE")
        else:
            if len(raw_db) != db_bytes:
                reasons.append("SLICE_DB_BYTES_MISMATCH")
            if _sha256_bytes(raw_db) != db_sha:
                reasons.append("SLICE_DB_SHA_MISMATCH")
    if manifest.get("window") != suite.get("window"):
        reasons.append("SLICE_WINDOW_MISMATCH")
    if manifest.get("adjustment") != suite.get("adjustment"):
        reasons.append("SLICE_ADJUSTMENT_MISMATCH")
    if "calendar_sha256" in manifest and not _is_hex64(manifest.get("calendar_sha256")):
        reasons.append("SLICE_CALENDAR_SHA_INVALID")
    elif "calendar_sha256" not in manifest:
        reasons.append("SLICE_CALENDAR_SHA_MISSING")
    per_table = manifest.get("per_table_sha256")
    if (
        not _is_mapping(per_table)
        or not per_table
        or any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip() for k, v in per_table.items())
    ):
        reasons.append("SLICE_PER_TABLE_INVALID")
    anchor = manifest.get("adjustment_anchor")
    required_anchor = suite.get("adjustment_anchor_required_fields") or [
        "mode", "anchor_date", "factor_snapshot_sha256", "per_code_anchor_verified"
    ]
    if not _is_mapping(anchor):
        reasons.append("SLICE_ANCHOR_INVALID")
    else:
        for field in required_anchor:
            if field not in anchor:
                reasons.append(f"SLICE_ANCHOR_MISSING:{field}")
        if "mode" in anchor and (not isinstance(anchor.get("mode"), str) or not anchor.get("mode").strip()):
            reasons.append("SLICE_ANCHOR_INVALID:mode")
        if "anchor_date" in anchor and not _is_iso_date(anchor.get("anchor_date")):
            reasons.append("SLICE_ANCHOR_INVALID:anchor_date")
        if "factor_snapshot_sha256" in anchor and not _is_hex64(anchor.get("factor_snapshot_sha256")):
            reasons.append("SLICE_ANCHOR_INVALID:factor_snapshot_sha256")
        if "per_code_anchor_verified" in anchor:
            if not isinstance(anchor.get("per_code_anchor_verified"), bool):
                reasons.append("SLICE_ANCHOR_INVALID:per_code_anchor_verified")
            elif anchor.get("per_code_anchor_verified") is False:
                warnings.append("SLICE_ANCHOR_NOT_VERIFIED_T1_ENGINEERING_ONLY")
    if reasons:
        raise InputError("SHADOW_SLICE_INVALID:" + ",".join(reasons))
    # C2 defense in depth: resolved db path must never hit production data dirs.
    assert db_res is not None
    prod_paths = _production_data_paths(worktrees, env)
    for prod in prod_paths:
        if db_res == Path(prod) or (Path(prod).is_dir() and Path(prod) in db_res.parents):
            raise InputError("SHADOW_SLICE_DB_PRODUCTION_PATH")
    data_validation = _validate_shadow_slice_data(db_res, suite)
    return {
        "provided": True,
        "slice_dir": slice_res,
        "manifest": manifest,
        "manifest_sha256": _sha256_bytes(manifest_raw),
        "backup_id": manifest.get("backup_id"),
        "wal_closed": True,
        "db_path": db_res,
        "db_rel": db_res.relative_to(slice_res).as_posix(),
        "db_sha256": db_sha,
        "db_bytes": db_bytes,
        "window_match": True,
        "warnings": warnings,
        "per_code_anchor_verified": anchor.get("per_code_anchor_verified"),
        "files_snapshot": _snapshot_dir_files(slice_res),
        "data_validation": data_validation,
    }


# ---------------------------------------------------------------------------
# QMT pure static checks (T1 adds what validate_qmt_portability does not cover)
# ---------------------------------------------------------------------------


def _mk_check(
    check_id: str,
    label_zh: str,
    status: str,
    *,
    blocking: bool = True,
    rule_ids: list[str] | None = None,
    locations: list[str] | None = None,
    messages: list[str] | None = None,
    warnings: list[str] | None = None,
    summary: str = "",
) -> dict[str, Any]:
    rule_ids = list(rule_ids or [])
    first_attr = ""
    if rule_ids:
        first_attr = _attribute_rule(rule_ids[0], locations[0] if locations else "", messages[0] if messages else "")["primary"]
    return {
        "check_id": check_id,
        "label_zh": label_zh,
        "status": status,
        "blocking": bool(blocking),
        "rule_ids": rule_ids,
        "locations": list(locations or []),
        "messages": list(messages or []),
        "warnings": list(warnings or []),
        "summary": summary or (messages[0] if messages else ""),
        "attribution_primary": first_attr,
    }


def check_qmt_gbk_bytes(raw: bytes) -> dict[str, Any]:
    rule_ids: list[str] = []
    messages: list[str] = []
    locations: list[str] = []
    if raw.startswith(b"\xef\xbb\xbf"):
        rule_ids.append("QMT-GBK-BOM")
        messages.append("QMT 产物不得带 UTF-8 BOM")
        locations.append("byte 0")
    if b"\r" in raw:
        rule_ids.append("QMT-GBK-CRLF")
        messages.append("QMT 产物必须为纯 LF 行尾，检测到 CR")
        locations.append("line endings")
    try:
        text = raw.decode("gbk")
    except UnicodeDecodeError as exc:
        rule_ids.append("GBK_WRITE_BLOCK")
        messages.append(f"QMT 产物 GBK 严格解码失败: {exc}")
        locations.append(f"byte {getattr(exc, 'start', 0)}")
        return {
            "status": "BLOCK", "rule_ids": rule_ids, "locations": locations,
            "messages": messages, "warnings": [], "text": "", "summary": "GBK 解码失败",
        }
    try:
        if text.encode("gbk") != raw:
            rule_ids.append("GBK_WRITE_BLOCK")
            messages.append("GBK 往返编码与原始字节不一致")
    except UnicodeEncodeError as exc:
        rule_ids.append("GBK_WRITE_BLOCK")
        messages.append(f"GBK 回编码失败: {exc}")
    first_line = text.split("\n", 1)[0]
    if not re.match(r"^[ \t\f]*#.*?coding[:=][ \t]*gbk\b", first_line, re.IGNORECASE):
        rule_ids.append("QMT-GBK-HEADER")
        messages.append("首行必须声明 #coding:gbk（PEP 263）")
        locations.append("line 1")
    status = "BLOCK" if rule_ids else "PASS"
    return {
        "status": status, "rule_ids": rule_ids, "locations": locations,
        "messages": messages, "warnings": [], "text": text,
        "summary": f"bytes={len(raw)} sha256={_sha256_bytes(raw)} first_line={first_line[:80]}",
    }


def check_qmt_py36(text: str) -> dict[str, Any]:
    rule_ids: list[str] = []
    messages: list[str] = []
    locations: list[str] = []
    try:
        tree = __import__("ast").parse(text, feature_version=(3, 6))
    except SyntaxError as exc:
        rule_ids.append("QMT-PY36-SYNTAX")
        line = getattr(exc, "lineno", None) or 0
        col = getattr(exc, "offset", None) or 0
        locations.append(f"line {line}, col {col}")
        messages.append(f"Python 3.6 语法检查失败: {exc.msg if hasattr(exc, 'msg') else exc}")
        return {
            "status": "BLOCK", "rule_ids": rule_ids, "locations": locations,
            "messages": messages, "warnings": [], "summary": "Py3.6 SyntaxError",
        }
    import ast as _ast

    post36 = tuple(
        getattr(_ast, name) for name in ("NamedExpr", "Match", "TryStar", "TypeAlias")
        if hasattr(_ast, name)
    )
    for node in _ast.walk(tree):
        if post36 and isinstance(node, post36):
            rule_ids.append("QMT-PY36-SYNTAX")
            locations.append(f"line {getattr(node, 'lineno', 0)}, col {getattr(node, 'col_offset', 0)}")
            messages.append(f"Python 3.6 之后语法节点: {type(node).__name__}")
        if isinstance(node, _ast.arguments) and getattr(node, "posonlyargs", []):
            rule_ids.append("QMT-PY36-SYNTAX")
            locations.append("signature")
            messages.append("Python 3.8+ 位置限定参数语法")
    status = "BLOCK" if rule_ids else "PASS"
    return {
        "status": status, "rule_ids": list(dict.fromkeys(rule_ids)),
        "locations": locations, "messages": messages, "warnings": [],
        "summary": "Python 3.6 语法通过" if status == "PASS" else "Python 3.6 语法阻断",
    }


def check_qmt_d30_noio(text: str) -> dict[str, Any]:
    import ast as _ast

    rule_ids: list[str] = []
    messages: list[str] = []
    locations: list[str] = []
    try:
        tree = _ast.parse(text)
    except SyntaxError as exc:
        return {
            "status": "BLOCK", "rule_ids": ["QMT-D30-PARSE"],
            "locations": [f"line {getattr(exc, 'lineno', 0)}"],
            "messages": [f"无法解析 D-30/无文件 IO 检查: {exc}"],
            "warnings": [], "summary": "AST 解析失败",
        }
    file_methods = {
        "read_text", "write_text", "read_bytes", "write_bytes", "open",
    }
    pandas_io = {
        "read_csv", "to_csv", "read_parquet", "to_parquet", "read_pickle",
        "to_pickle", "read_json", "to_json", "read_excel", "to_excel",
    }

    def _add(rule_id: str, node: Any, msg: str) -> None:
        rule_ids.append(rule_id)
        locations.append(f"line {getattr(node, 'lineno', 0)}, col {getattr(node, 'col_offset', 0)}")
        messages.append(msg)

    for node in _ast.walk(tree):
        if isinstance(node, _ast.Import):
            for alias in node.names:
                if alias.name == "os" or alias.name.startswith("os."):
                    _add("QMT-FILE-IO-OS-IMPORT", node, f"禁止导入 os: {alias.name}")
        elif isinstance(node, _ast.ImportFrom) and node.module and (
            node.module == "os" or node.module.startswith("os.")
        ):
            _add("QMT-FILE-IO-OS-IMPORT", node, f"禁止 from os 导入: {node.module}")
        elif (
            isinstance(node, _ast.Attribute)
            and isinstance(node.value, _ast.Name)
            and node.value.id == "os"
        ):
            _add("QMT-FILE-IO-OS-CALL", node, f"禁止使用 os.{node.attr}")
        elif isinstance(node, _ast.Call):
            func = node.func
            if isinstance(func, _ast.Name) and func.id == "open":
                if node.args and isinstance(node.args[0], _ast.Name) and node.args[0].id == "_QS_QMT_INSTR_SNAP_PATH":
                    _add("QMT-FILE-IO-SNAP-OPEN", node, "禁止 open(_QS_QMT_INSTR_SNAP_PATH ...)")
                _add("QMT-FILE-IO-OPEN", node, "禁止调用 open()")
            elif isinstance(func, _ast.Attribute):
                if func.attr in file_methods:
                    _add("QMT-FILE-IO-PATHLIB", node, f"禁止文件读写方法 .{func.attr}()")
                elif func.attr in pandas_io:
                    _add("QMT-FILE-IO-PANDAS", node, f"禁止 pandas 文件 IO 方法 .{func.attr}()")
        elif isinstance(node, _ast.Assign):
            for target in node.targets:
                if isinstance(target, _ast.Name) and target.id == "_QS_QMT_INSTR_SNAP_PATH":
                    val = node.value
                    if not (
                        isinstance(val, _ast.Constant)
                        and isinstance(val.value, str)
                        and val.value == ""
                    ):
                        _add("QMT-D30-PATH", node, "_QS_QMT_INSTR_SNAP_PATH 必须为空串")
                elif isinstance(target, _ast.Name) and target.id == "_QS_QMT_INSTR_SNAP_PAYLOAD":
                    if not (isinstance(node.value, _ast.Constant) and node.value.value is None):
                        _add("QMT-D30-PAYLOAD", node, "_QS_QMT_INSTR_SNAP_PAYLOAD 默认必须为 None")
        elif isinstance(node, _ast.Constant) and isinstance(node.value, str):
            s = node.value
            if re.search(r"(?i)(?:^|[^A-Za-z])[A-Za-z]:[\\/]", s) or "/Users/" in s or "/home/" in s:
                _add("QMT-D30-ABSOLUTE-PATH", node, "禁止绝对盘符/家目录路径字符串")
            if "miniQMT策略实盘" in s:
                _add("QMT-D30-PROD-PATH", node, "禁止出现生产目录路径字样")
    if "open(_QS_QMT_INSTR_SNAP_PATH" in text and "QMT-FILE-IO-SNAP-OPEN" not in rule_ids:
        rule_ids.append("QMT-FILE-IO-SNAP-OPEN")
        messages.append("禁止 open(_QS_QMT_INSTR_SNAP_PATH ...)")
    rule_ids = list(dict.fromkeys(rule_ids))
    status = "BLOCK" if rule_ids else "PASS"
    return {
        "status": status, "rule_ids": rule_ids, "locations": locations,
        "messages": messages, "warnings": [],
        "summary": "D-30/无外部文件 IO 通过" if status == "PASS" else "D-30/无外部文件 IO 阻断",
    }


def check_qmt_api(text: str) -> dict[str, Any]:
    try:
        ok, violations, warnings = validate_qmt_portability(text)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "BLOCK", "rule_ids": ["QMT-API-VALIDATOR-ERROR"],
            "locations": ["validator"], "messages": [f"QMT 校验器异常: {type(exc).__name__}"],
            "warnings": [], "summary": "QMT API 校验器异常",
        }
    rule_ids = [str(getattr(v, "rule_id", "QMT-API-UNKNOWN")) for v in violations]
    locations = [str(getattr(v, "location", "")) for v in violations]
    messages = [str(getattr(v, "message", "")) for v in violations]
    status = "BLOCK" if (not ok or any(getattr(v, "severity", "") == "BLOCK" for v in violations)) else "PASS"
    return {
        "status": status, "rule_ids": list(dict.fromkeys(rule_ids)),
        "locations": locations, "messages": messages,
        "warnings": [str(w) for w in warnings],
        "summary": "QMT API 白名单/生命周期通过" if status == "PASS" else "QMT API 白名单/生命周期阻断",
    }


def check_qmt_warn_t1(source_text: str, window: Mapping[str, Any]) -> dict[str, Any]:
    rules = getattr(portability_rules, "BEHAVIOR_WARN_RULES", [])
    try:
        from quantstudio.strategy_compiler import source_import_qmt as siq
        decls = getattr(siq, "QMT_BEHAVIOR_DIFF_DECLS", ())
    except Exception:  # noqa: BLE001
        decls = ()
    rule_ids = [str(r[0]) for r in rules if isinstance(r, (list, tuple)) and r]
    decl_ids = [str(d[0]) for d in decls if isinstance(d, (list, tuple)) and d]
    if len(rule_ids) != 8 or len(decl_ids) != 8 or set(rule_ids) != set(decl_ids) or set(rule_ids) != set(QMT_WARN_RULE_IDS):
        return _mk_check(
            "T1-QMT-WARN-T1", "八 WARN + T+1 披露", "UNKNOWN", blocking=False,
            rule_ids=["QMT_WARN_CONFIG_INCOMPLETE"],
            messages=["portability_rules.BEHAVIOR_WARN_RULES 或 QMT_BEHAVIOR_DIFF_DECLS 声明不足 8 条/不一致"],
            summary="QMT WARN 声明配置异常（不阻断但记 UNKNOWN）",
        )
    hits: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        import ast as _ast
        tree = _ast.parse(source_text)
        hits = list(portability_rules.scan_behavior_warns(
            tree, source_text, backtest_range=(window.get("start"), window.get("end"))
        ))
    except SyntaxError as exc:
        warnings.append(f"源策略 AST 解析失败，行为差异 WARN 仅静态参照: {exc}")
    hit_desc = [f"{h.get('rule_id')}@line {h.get('line')}" for h in hits if isinstance(h, Mapping)]
    messages = [
        "T1-QMT-WARN-T1: 八 WARN 命中=" + (", ".join(hit_desc) if hit_desc else "0"),
        "T+1 标记: STATIC_REFERENCE_ONLY（引用历史定谳与 C2-P0 行为矩阵，不宣称真机复测）",
    ]
    locations = [f"line {h.get('line')}" for h in hits if isinstance(h, Mapping)]
    status = "WARN" if hits else "INFO"
    check = _mk_check(
        "T1-QMT-WARN-T1", "八 WARN + T+1 披露", status, blocking=False,
        rule_ids=[str(h.get("rule_id")) for h in hits if isinstance(h, Mapping)],
        locations=locations, messages=messages, warnings=warnings,
        summary="QMT 八 WARN 与 T+1 披露（静态参照）",
    )
    check["hits"] = hits
    check["declared_rules"] = rule_ids
    return check


# ---------------------------------------------------------------------------
# Attribution & rule entries
# ---------------------------------------------------------------------------

_ATTRIBUTION_ZH = {
    "CONVERSION_FRAMEWORK": "转换框架",
    "PLATFORM_CAPABILITY": "平台能力",
    "DATA_CALIBRATION": "数据口径",
    "STRATEGY_SOURCE": "策略本身",
    "ENVIRONMENT": "环境/运行宿主",
    "UNKNOWN_UPSTREAM": "未知上游",
}


def _attribute_rule(rule_id: str, location: str = "", message: str = "") -> dict[str, Any]:
    rid = str(rule_id or "")
    secondary: list[str] = []
    c3 = False
    if rid == "PORTABILITY-SYNTAX":
        primary = "CONVERSION_FRAMEWORK"
        secondary = ["STRATEGY_SOURCE"]
        c3 = True
        rationale = "源策略/产物语法触发双轨门（含 f-string 透传）；按 U-CONV-25 走 C3-FOLLOWUP 另案"
    elif rid.startswith("PORTABILITY-"):
        primary = "CONVERSION_FRAMEWORK"
        if rid in ("PORTABILITY-LOCAL-EXTENSION-BAN", "PORTABILITY-LOCAL-API", "PORTABILITY-FILE-DB-ACCESS"):
            secondary = ["STRATEGY_SOURCE"]
        rationale = "PTrade 便携性/静态规则命中（转换框架层门禁）"
    elif rid.startswith("DATALOAD-TIMING"):
        primary = "CONVERSION_FRAMEWORK"
        rationale = "前视/时序门禁规则命中（转换器/门禁链）"
    elif rid in QMT_WARN_RULE_IDS or rid.startswith("QMT-POS-"):
        primary = "PLATFORM_CAPABILITY"
        rationale = "QMT 行为差异 WARN（披露项，不阻断）"
    elif (
        rid.startswith("QMT-GBK") or rid == "GBK_WRITE_BLOCK"
        or rid.startswith("QMT-SYNTAX") or rid.startswith("QMT-LIFECYCLE")
        or rid.startswith("QMT-DENY") or rid.startswith("QMT-API")
        or rid.startswith("QMT-CONTEXT") or rid.startswith("QMT-PY36")
        or rid.startswith("QMT-D30") or rid.startswith("QMT-FILE-IO")
    ):
        primary = "CONVERSION_FRAMEWORK"
        if rid in ("QMT-DENY-API", "QMT-API-WHITELIST", "QMT-CONTEXT-METHOD"):
            secondary = ["STRATEGY_SOURCE"]
        rationale = "QMT 产物由转换器生成，生成不合约束即框架缺陷"
    elif (
        rid.startswith("SLICE_") or rid.startswith("SHADOW_")
        or rid.startswith("DATA_") or rid == "TABLE_CONSISTENCY_ERROR"
        or rid in ("SHADOW_SLICE_NOT_PROVIDED", "SHADOW_ENGINE_ERROR", "TABLE_CONSISTENCY_ERROR")
    ):
        primary = "DATA_CALIBRATION"
        rationale = "冻结切片缺失/不匹配或影子引擎数据口径问题"
    elif rid.startswith("ENV") or rid == "T1-ENV" or "CAPABILITY" in rid:
        primary = "ENVIRONMENT"
        rationale = "宿主环境/子进程/能力探针异常"
    elif rid.startswith("CONV") or rid.startswith("RUN_CARD_"):
        primary = "CONVERSION_FRAMEWORK"
        rationale = "转换门禁/run_card 校验阻断"
    else:
        primary = "UNKNOWN_UPSTREAM"
        rationale = "无法归因时显式标未知，不硬猜"
    return {"primary": primary, "secondary": secondary, "rationale": rationale}


def _make_rule(
    phase: str,
    rule_id: str,
    severity: str,
    message: str,
    location: str = "",
) -> dict[str, Any]:
    attr = _attribute_rule(rule_id, location, message)
    c3 = bool(rule_id == "PORTABILITY-SYNTAX")
    return {
        "code": rule_id,
        "severity": severity,
        "phase": phase,
        "rule_id": rule_id,
        "location": location or "",
        "message": message or "",
        "attribution": attr,
        "c3_followup_candidate": c3,
        "next_action": (
            "另案 C3-FOLLOWUP 修复后复跑 T1" if c3
            else (
                "按归因处理后以新 --out 目录复跑 T1；不得调阈值刷绿"
                if severity in ("BLOCK", "FAIL")
                else "补齐冻结切片/证据后以新 --out 目录复跑 T1"
            )
        ),
    }


def _violations_to_rules(phase: str, violations: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for v in violations:
        rule_id = str(getattr(v, "rule_id", "UNKNOWN"))
        severity = str(getattr(v, "severity", "BLOCK"))
        message = str(getattr(v, "message", ""))
        location = str(getattr(v, "location", ""))
        if location == "host/capability" or "capability probe failed" in message:
            rule_id = "ENV_CAPABILITY_PROBE_FAILED"
        out.append(_make_rule(phase, rule_id, severity if severity in ("BLOCK", "WARN") else "BLOCK", message, location))
    return out


# ---------------------------------------------------------------------------
# Cell context and evaluation
# ---------------------------------------------------------------------------


def cells_definition(suite: Mapping[str, Any]) -> list[dict[str, str]]:
    entries = {str(s.get("id")): s for s in suite.get("strategies", []) if _is_mapping(s)}
    out: list[dict[str, str]] = []
    for sid, target in EXPECTED_CELL_PAIRS:
        entry = entries[sid]
        out.append(
            {
                "strategy_id": sid,
                "strategy_name": str(entry.get("name")),
                "target": target,
                "source_path": str(entry.get("source_path")),
                "source_sha256": str(entry.get("sha256")),
            }
        )
    return out


def _tool_strategy_id(source_path: Any) -> str:
    return Path(str(source_path)).stem.replace("_quantstudio", "")


def build_cell_ctx(
    suite: Mapping[str, Any],
    entry: Mapping[str, Any],
    target: str,
    out_root: Path,
    repo_root: Path,
    slice_meta: Mapping[str, Any],
    *,
    cell_timeout_seconds: int = 300,
    shadow_timeout_seconds: int = 1800,
    worktrees: list[Path] | None = None,
    env: Mapping[str, str] | None = None,
    python_executable: str | None = None,
    shadow_runner: Callable[..., dict[str, Any]] | None = None,
    cell_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    sid = str(entry.get("id"))
    source_rel = str(entry.get("source_path"))
    source_path = Path(source_rel)
    if not source_path.is_absolute():
        source_path = Path(repo_root) / source_rel
    return {
        "suite": suite,
        "strategy": dict(entry),
        "strategy_id": sid,
        "strategy_name": str(entry.get("name")),
        "target": target,
        "source_path": source_path,
        "source_display": source_rel,
        "source_sha256": str(entry.get("sha256")),
        "tool_strategy_id": _tool_strategy_id(source_path),
        "out_root": Path(out_root).resolve(),
        "repo_root": Path(repo_root).resolve(),
        "slice_meta": dict(slice_meta or {"provided": False}),
        "worktrees": [Path(w).resolve() for w in (worktrees or [])],
        "env": dict(env or os.environ),
        "python_executable": python_executable or sys.executable,
        "cell_timeout_seconds": int(cell_timeout_seconds),
        "shadow_timeout_seconds": int(shadow_timeout_seconds),
        "shadow_runner": shadow_runner,
        "cell_runner": cell_runner,
    }


def _env_error_cell(ctx: Mapping[str, Any], code: str, message: str) -> dict[str, Any]:
    sid = ctx["strategy_id"]
    target = ctx["target"]
    sanitized = _sanitize_text(
        message, out_dir=ctx.get("out_root"), repo_root=ctx.get("repo_root"),
        slice_dir=(ctx.get("slice_meta") or {}).get("slice_dir"),
        worktrees=ctx.get("worktrees"),
    )
    rule = _make_rule("T1-ENV", code, "BLOCK", sanitized, "worker")
    check = _mk_check(
        "T1-ENV", "环境/子进程", "ENV_ERROR", blocking=True,
        rule_ids=[code], locations=["worker"], messages=[sanitized],
        summary=f"单格子进程解释器/OS 级失败（{code}），不影响其余 5 格",
    )
    shadow = {
        "status": "UNKNOWN", "reason": "ENV_ERROR", "compare": None,
        "max_abs_pp": None, "rms_pp": None, "trades_diffs": None, "nav_diffs": None,
        "warnings": [], "manual_review_required": False,
    }
    return {
        "strategy_id": sid,
        "strategy_name": ctx.get("strategy_name", sid),
        "source_path": ctx.get("source_display", ""),
        "source_sha256": ctx.get("source_sha256"),
        "target": target,
        "tool_strategy_id": ctx.get("tool_strategy_id"),
        "stage": "ENV_ERROR",
        "status": "ENV_ERROR",
        "conversion_status": "UNKNOWN",
        "checks": [check],
        "blocking_rules": [rule],
        "warnings": [],
        "artifact_path": None,
        "artifact_sha256": None,
        "artifact_bytes": 0,
        "artifact_encoding": None,
        "run_card_path": None,
        "source_import_report_path": None,
        "stdout_path": f"{sid}/{target}/stdout.txt",
        "stderr_path": f"{sid}/{target}/stderr.txt",
        "shadow": shadow,
        "qmt_real_status": "NOT_RUN_PENDING_T2",
        "qmt_numeric_shadow": "NOT_APPLICABLE",
        "attribution": {
            "primary": "ENVIRONMENT",
            "secondary": [],
            "rationale": "宿主环境/子进程解释器级异常",
        },
        "next_action": "检查宿主 Python/子进程环境后以新 --out 目录重跑；其余格结果照常保留",
    }


def _read_worker_result(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _copy_tree_files(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    for p in sorted(src.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(p.read_bytes())


def _file_info_rel(out_root: Path, rel_path: str | None) -> dict[str, Any]:
    if not rel_path:
        return {"exists": False, "bytes": 0, "sha256": None, "bom": None, "line_endings": None}
    path = Path(out_root) / rel_path
    if not path.is_file():
        return {"exists": False, "bytes": 0, "sha256": None, "bom": None, "line_endings": None}
    raw = path.read_bytes()
    if b"\r\n" in raw:
        endings = "crlf"
    elif b"\r" in raw:
        endings = "cr"
    else:
        endings = "lf"
    return {
        "exists": True, "bytes": len(raw), "sha256": _sha256_bytes(raw),
        "bom": raw.startswith(b"\xef\xbb\xbf"), "line_endings": endings,
    }


def _evaluate_qmt_checks(
    source_text: str,
    raw_artifact: bytes | None,
    window: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    warnings: list[str] = []
    if raw_artifact is None:
        skipped = _mk_check(
            "T1-QMT-GBK", "GBK 编码/首行", "SKIPPED", blocking=False,
            messages=["产物缺失（由 T1-CONV 记录阻断）"], summary="产物缺失，QMT 静态检查跳过",
        )
        checks.append(skipped)
        checks.append(_mk_check("T1-QMT-PY36", "Python 3.6 语法", "SKIPPED", blocking=False, messages=["产物缺失"]))
        checks.append(_mk_check("T1-QMT-D30-NOIO", "D-30/无外部文件 IO", "SKIPPED", blocking=False, messages=["产物缺失"]))
        checks.append(_mk_check("T1-QMT-API", "QMT API 白名单/生命周期", "SKIPPED", blocking=False, messages=["产物缺失"]))
    else:
        gbk = check_qmt_gbk_bytes(raw_artifact)
        checks.append(_mk_check(
            "T1-QMT-GBK", "GBK 编码/首行", gbk["status"],
            rule_ids=gbk["rule_ids"], locations=gbk["locations"], messages=gbk["messages"],
            summary=gbk["summary"],
        ))
        for rid, loc, msg in zip(
            gbk["rule_ids"],
            gbk["locations"] + [""] * len(gbk["rule_ids"]),
            gbk["messages"] + [""] * len(gbk["rule_ids"]),
        ):
            rules.append(_make_rule("T1-QMT-GBK", rid, "BLOCK", msg, loc))
        text = gbk.get("text") or raw_artifact.decode("gbk", errors="replace")
        py36 = check_qmt_py36(text)
        checks.append(_mk_check(
            "T1-QMT-PY36", "Python 3.6 语法", py36["status"],
            rule_ids=py36["rule_ids"], locations=py36["locations"],
            messages=py36["messages"], summary=py36["summary"],
        ))
        for rid, loc, msg in zip(
            py36["rule_ids"], py36["locations"] + [""] * len(py36["rule_ids"]),
            py36["messages"] + [""] * len(py36["rule_ids"]),
        ):
            rules.append(_make_rule("T1-QMT-PY36", rid, "BLOCK", msg, loc))
        d30 = check_qmt_d30_noio(text)
        checks.append(_mk_check(
            "T1-QMT-D30-NOIO", "D-30/无外部文件 IO", d30["status"],
            rule_ids=d30["rule_ids"], locations=d30["locations"],
            messages=d30["messages"], summary=d30["summary"],
        ))
        for rid, loc, msg in zip(
            d30["rule_ids"], d30["locations"] + [""] * len(d30["rule_ids"]),
            d30["messages"] + [""] * len(d30["rule_ids"]),
        ):
            rules.append(_make_rule("T1-QMT-D30-NOIO", rid, "BLOCK", msg, loc))
        api = check_qmt_api(text)
        checks.append(_mk_check(
            "T1-QMT-API", "QMT API 白名单/生命周期", api["status"],
            rule_ids=api["rule_ids"], locations=api["locations"],
            messages=api["messages"], warnings=api["warnings"], summary=api["summary"],
        ))
        for rid, loc, msg in zip(
            api["rule_ids"], api["locations"] + [""] * len(api["rule_ids"]),
            api["messages"] + [""] * len(api["rule_ids"]),
        ):
            rules.append(_make_rule("T1-QMT-API", rid, "BLOCK", msg, loc))
        warnings.extend(api.get("warnings", []))
    warn_t1 = check_qmt_warn_t1(source_text, window)
    checks.append(warn_t1)
    real = _mk_check(
        "T1-QMT-REAL", "QMT 真平台状态", "NOT_RUN_PENDING_T2", blocking=False,
        messages=["QMT 真平台未运行（待 T2 真平台对账）；qmt_numeric_shadow=NOT_APPLICABLE；"
                  "qmt_numeric_tolerance=None；不设 QMT 数值门槛，不参与退出码"],
        summary="QMT 真平台状态：NOT_RUN_PENDING_T2",
    )
    checks.append(real)
    return checks, rules, warnings


def _evaluate_ptrade_checks(
    source_text: str,
    raw_artifact: bytes | None,
    run_card: Mapping[str, Any] | None,
    window: Mapping[str, Any],
    suite: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], str | None]:
    checks: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    warnings: list[str] = []
    artifact_text: str | None = None
    if raw_artifact is not None:
        try:
            artifact_text = raw_artifact.decode("utf-8")
        except UnicodeDecodeError:
            artifact_text = None
    engine_profile = str(suite.get("engine_profile") or "daily-bar-v1")
    source_ctx = {
        "origin": "source_import",
        "profile": engine_profile,
        "lifecycle": "handle_data+close_run_daily",
    }
    # T1-PT-LOOKAHEAD
    look_viols: list[Any] = []
    look_warn: list[str] = []
    try:
        ok_s, v_s, w_s = scan_lookahead(None, source_text, source_context=source_ctx)
        look_viols.extend(v_s)
        look_warn.extend(w_s)
        if artifact_text is not None:
            ok_a, v_a, w_a = scan_lookahead(None, artifact_text, source_context=source_ctx)
            look_viols.extend(v_a)
            look_warn.extend(w_a)
    except Exception as exc:  # noqa: BLE001
        rules.append(_make_rule("T1-PT-LOOKAHEAD", "ENV_LOOKAHEAD_SCAN_ERROR", "BLOCK", f"前视扫描异常: {type(exc).__name__}", ""))
    look_block = [v for v in look_viols if str(getattr(v, "severity", "")) == "BLOCK"]
    look_rules = _violations_to_rules("T1-PT-LOOKAHEAD", look_block)
    rules.extend(look_rules)
    warnings.extend(look_warn)
    checks.append(_mk_check(
        "T1-PT-LOOKAHEAD", "source+产物前视", "BLOCK" if look_block else "PASS",
        blocking=bool(look_block),
        rule_ids=[r["rule_id"] for r in look_rules],
        locations=[str(getattr(v, "location", "")) for v in look_block],
        messages=[str(getattr(v, "message", "")) for v in look_block],
        warnings=look_warn,
        summary="前视扫描通过" if not look_block else f"前视阻断 {len(look_block)} 项",
    ))
    if artifact_text is not None:
        try:
            ok_port, viols_port, warns_port = validate_ptrade_portability(artifact_text)
        except Exception as exc:  # noqa: BLE001
            ok_port, viols_port, warns_port = False, [], [f"validate_ptrade_portability 异常: {type(exc).__name__}"]
            rules.append(_make_rule("T1-PT-SYNTAX-DUAL", "ENV_SYNTAX_VALIDATOR_ERROR", "BLOCK", warns_port[0], "validator"))
        syntax_viols = [v for v in viols_port if str(getattr(v, "rule_id", "")) == "PORTABILITY-SYNTAX"]
        syntax_rules = _violations_to_rules("T1-PT-SYNTAX-DUAL", syntax_viols)
        rules.extend(syntax_rules)
        checks.append(_mk_check(
            "T1-PT-SYNTAX-DUAL", "3.5/3.11 双轨语法", "BLOCK" if syntax_viols else "PASS",
            blocking=bool(syntax_viols),
            rule_ids=[r["rule_id"] for r in syntax_rules],
            locations=[str(getattr(v, "location", "")) for v in syntax_viols],
            messages=[str(getattr(v, "message", "")) for v in syntax_viols],
            warnings=[str(w) for w in warns_port if "f-string" in str(w) or "3.5" in str(w)],
            summary=(
                f"双轨语法阻断 {len(syntax_viols)} 项（含 f-string 位置）" if syntax_viols
                else "3.5/3.11 双轨语法通过"
            ),
        ))
        try:
            ok_local, viols_local, warns_local = validate_local_strategy(None, None, artifact_text, "ptrade-default")
        except Exception as exc:  # noqa: BLE001
            ok_local, viols_local, warns_local = False, [], [f"validate_local_strategy 异常: {type(exc).__name__}"]
            rules.append(_make_rule("T1-PT-STATIC", "ENV_STATIC_VALIDATOR_ERROR", "BLOCK", warns_local[0], "validator"))
        non_syntax_viols = [v for v in [*viols_local, *viols_port] if str(getattr(v, "rule_id", "")) != "PORTABILITY-SYNTAX"]
        static_block_viols = [v for v in non_syntax_viols if str(getattr(v, "severity", "BLOCK")) == "BLOCK"]
        static_warn_viols = [v for v in non_syntax_viols if str(getattr(v, "severity", "BLOCK")) != "BLOCK"]
        static_rules = _violations_to_rules("T1-PT-STATIC", static_block_viols)
        run_port = None
        if isinstance(run_card, Mapping) and isinstance(run_card.get("validation"), Mapping):
            run_port = run_card["validation"].get("api_portability")
        if run_port == "BLOCKED":
            static_rules.append(_make_rule(
                "T1-PT-STATIC", "RUN_CARD_API_PORTABILITY_BLOCKED", "BLOCK",
                "run_card.validation.api_portability=BLOCKED（与同格便携性校验结果交叉核对）", "run_card",
            ))
        rules.extend(static_rules)
        static_messages = [str(getattr(v, "message", "")) for v in static_block_viols]
        if run_port == "BLOCKED":
            static_messages.append("run_card.validation.api_portability=BLOCKED")
        if not static_messages and not ok_local:
            static_messages.append("validate_local_strategy 返回 BLOCK")
        checks.append(_mk_check(
            "T1-PT-STATIC", "静态 API/便携性", "BLOCK" if static_rules else ("PASS" if ok_local else "BLOCK"),
            blocking=bool(static_rules) or (not ok_local),
            rule_ids=[r["rule_id"] for r in static_rules],
            locations=[str(getattr(v, "location", "")) for v in static_block_viols],
            messages=static_messages,
            warnings=[str(w) for w in warns_local] + [str(w) for w in warns_port if "f-string" not in str(w)]
            + [f"{getattr(v, 'rule_id', '')}@{getattr(v, 'location', '')}: {getattr(v, 'message', '')}" for v in static_warn_viols],
            summary="静态 API/便携性通过" if not static_rules and ok_local else "静态 API/便携性阻断",
        ))
    else:
        checks.append(_mk_check(
            "T1-PT-SYNTAX-DUAL", "3.5/3.11 双轨语法", "SKIPPED", blocking=False,
            messages=["产物缺失（由 T1-CONV 记录阻断）"], summary="产物缺失，双轨语法跳过",
        ))
        checks.append(_mk_check(
            "T1-PT-STATIC", "静态 API/便携性", "SKIPPED", blocking=False,
            messages=["产物缺失（由 T1-CONV 记录阻断）"], summary="产物缺失，静态检查跳过",
        ))
    # T1-PT-ENCODING
    if raw_artifact is None:
        checks.append(_mk_check(
            "T1-PT-ENCODING", "PTrade 产物编码", "SKIPPED", blocking=False,
            messages=["产物缺失（由 T1-CONV 记录阻断）"], summary="产物缺失",
        ))
    else:
        enc_rules: list[dict[str, Any]] = []
        enc_warnings: list[str] = []
        try:
            text_enc = raw_artifact.decode("utf-8")
            first_line = text_enc.split("\n", 1)[0]
            if raw_artifact.startswith(b"\xef\xbb\xbf"):
                enc_warnings.append("检测到 UTF-8 BOM（仅记录，不阻断内容中文）")
            bad_ctrl = [b for b in raw_artifact if b < 32 and b not in (9, 10, 13)]
            if bad_ctrl:
                enc_warnings.append(f"检测到异常控制字节 {len(bad_ctrl)} 个（仅记录）")
            checks.append(_mk_check(
                "T1-PT-ENCODING", "PTrade 产物编码", "PASS", blocking=False,
                warnings=enc_warnings,
                summary=f"utf-8 strict ok; bytes={len(raw_artifact)} sha256={_sha256_bytes(raw_artifact)} first_line={first_line[:80]}",
            ))
        except UnicodeDecodeError as exc:
            enc_rules.append(_make_rule(
                "T1-PT-ENCODING", "PTRADE_ENCODING_INVALID", "BLOCK",
                f"PTrade 产物严格 UTF-8 解码失败: {exc}", f"byte {exc.start}",
            ))
            rules.extend(enc_rules)
            checks.append(_mk_check(
                "T1-PT-ENCODING", "PTrade 产物编码", "BLOCK", blocking=True,
                rule_ids=[r["rule_id"] for r in enc_rules],
                locations=[r["location"] for r in enc_rules],
                messages=[r["message"] for r in enc_rules],
                summary="PTrade 产物编码阻断",
            ))
    return checks, rules, warnings, artifact_text


def _evaluate_common_and_artifact(
    ctx: Mapping[str, Any], cell_dir: Path, worker_result: dict[str, Any] | None
) -> dict[str, Any]:
    sid = ctx["strategy_id"]
    target = ctx["target"]
    suite = ctx["suite"]
    out_root = Path(ctx["out_root"])
    source_path = Path(ctx["source_path"])
    try:
        source_text = source_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        source_text = source_path.read_text(encoding="gbk")
    except OSError:
        source_text = ""
    checks: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    warnings: list[str] = []
    run_card: dict[str, Any] | None = None
    run_card_path_obj = cell_dir / "run_card.json"
    if run_card_path_obj.is_file():
        try:
            loaded = json.loads(run_card_path_obj.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                run_card = loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            run_card = None
    source_report_path_obj = cell_dir / "source_import_report.json"
    exception_type = None
    exception_message = ""
    if isinstance(worker_result, Mapping):
        exception_type = worker_result.get("exception_type")
        exception_message = str(worker_result.get("message") or "")
    conv_rules: list[dict[str, Any]] = []
    conv_messages: list[str] = []
    if exception_type:
        rid = "GBK_WRITE_BLOCK" if (exception_type == "StrategyPipelineError" and target == "qmt") else "CONV_EXCEPTION"
        msg = f"{exception_type}: {exception_message}"
        conv_rules.append(_make_rule("T1-CONV", rid, "BLOCK", msg, "conversion"))
        conv_messages.append(msg)
    if run_card is None and not exception_type:
        conv_rules.append(_make_rule("T1-CONV", "CONV_RUN_CARD_MISSING", "BLOCK", "run_card.json 缺失", "run_card"))
        conv_messages.append("run_card.json 缺失")
    if run_card is not None:
        validation = run_card.get("validation") if isinstance(run_card.get("validation"), Mapping) else {}
        for key, val in validation.items():
            if val in ("BLOCKED", "FAILED"):
                rid = f"CONV_{str(key).upper()}_BLOCKED"
                msg = f"run_card.validation.{key}={val}"
                conv_rules.append(_make_rule("T1-CONV", rid, "BLOCK", msg, f"run_card.validation.{key}"))
                conv_messages.append(msg)
        status = run_card.get("status")
        if status in ("BLOCKED", "FAILED") and not conv_rules:
            limitations = run_card.get("known_limitations") or []
            msg = "run_card.status=" + str(status)
            if limitations:
                msg += "；" + "；".join(str(x) for x in limitations[:5])
            conv_rules.append(_make_rule("T1-CONV", "CONV_BLOCKED", "BLOCK", msg, "run_card"))
            conv_messages.append(msg)
        warnings.extend(str(w) for w in (run_card.get("warnings") or []))
        for lim in run_card.get("known_limitations") or []:
            warnings.append(str(lim))
    artifact_file: Path | None = None
    if target == "ptrade":
        candidate = cell_dir / f"{ctx['tool_strategy_id']}_ptrade.py"
    else:
        candidate = cell_dir / "qmt" / f"{ctx['tool_strategy_id']}_qmt.py"
    if candidate.is_file():
        artifact_file = candidate
    if artifact_file is None and not conv_rules:
        conv_rules.append(_make_rule("T1-CONV", "CONV_ARTIFACT_MISSING", "BLOCK", "转换产物缺失", "artifact"))
        conv_messages.append("转换产物缺失")
    checks.append(_mk_check(
        "T1-CONV", "转换执行与产物", "BLOCK" if conv_rules else "PASS",
        blocking=bool(conv_rules),
        rule_ids=[r["rule_id"] for r in conv_rules],
        locations=[r["location"] for r in conv_rules],
        messages=conv_messages,
        summary=(
            f"run_card stage={run_card.get('stage') if run_card else None} "
            f"status={run_card.get('status') if run_card else None}"
        ),
    ))
    rules.extend(conv_rules)
    raw_artifact = artifact_file.read_bytes() if artifact_file is not None else None
    if target == "ptrade":
        pt_checks, pt_rules, pt_warnings, _ = _evaluate_ptrade_checks(
            source_text, raw_artifact, run_card, suite.get("window") or {}, suite
        )
        checks.extend(pt_checks)
        rules.extend(pt_rules)
        warnings.extend(pt_warnings)
    else:
        qmt_checks, qmt_rules, qmt_warnings = _evaluate_qmt_checks(
            source_text, raw_artifact, suite.get("window") or {}
        )
        checks.extend(qmt_checks)
        rules.extend(qmt_rules)
        warnings.extend(qmt_warnings)
    # sanitize all strings in checks/rules/warnings
    sanitize_kwargs = dict(
        out_dir=out_root, repo_root=ctx.get("repo_root"),
        slice_dir=(ctx.get("slice_meta") or {}).get("slice_dir"),
        worktrees=ctx.get("worktrees"),
    )
    checks = _sanitize_obj(checks, **sanitize_kwargs)
    rules = _sanitize_obj(rules, **sanitize_kwargs)
    warnings = _sanitize_obj(warnings, **sanitize_kwargs)
    artifact_rel = _rel_posix(artifact_file, out_root) if artifact_file is not None else None
    run_card_rel = _rel_posix(run_card_path_obj, out_root) if run_card_path_obj.is_file() else None
    report_rel = _rel_posix(source_report_path_obj, out_root) if source_report_path_obj.is_file() else None
    artifact_sha = _sha256_bytes(raw_artifact) if raw_artifact is not None else None
    artifact_encoding = ("utf-8" if target == "ptrade" else "gbk") if raw_artifact is not None else None
    conversion_status = "PASS" if next(
        (c for c in checks if c.get("check_id") == "T1-CONV"), {}
    ).get("status") == "PASS" else "BLOCK"
    return {
        "strategy_id": sid,
        "strategy_name": ctx.get("strategy_name", sid),
        "source_path": ctx.get("source_display", ""),
        "source_sha256": ctx.get("source_sha256"),
        "target": target,
        "tool_strategy_id": ctx.get("tool_strategy_id"),
        "stage": (run_card or {}).get("stage") if isinstance(run_card, Mapping) else "NOT_RUN",
        "conversion_status": conversion_status,
        "checks": checks,
        "blocking_rules": rules,
        "warnings": warnings,
        "artifact_path": artifact_rel,
        "artifact_sha256": artifact_sha,
        "artifact_bytes": len(raw_artifact) if raw_artifact is not None else 0,
        "artifact_encoding": artifact_encoding,
        "run_card_path": run_card_rel,
        "source_import_report_path": report_rel,
        "stdout_path": f"{sid}/{target}/stdout.txt",
        "stderr_path": f"{sid}/{target}/stderr.txt",
        "qmt_real_status": "NOT_RUN_PENDING_T2",
        "qmt_numeric_shadow": "NOT_APPLICABLE",
    }


def resolve_cell_status(
    cell: dict[str, Any],
    target: str,
    *,
    slice_provided: bool,
    shadow_result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve final cell status/shadow/attribution from non-shadow checks + shadow result."""
    cell = dict(cell)
    checks = list(cell.get("checks") or [])
    rules = list(cell.get("blocking_rules") or [])
    warnings = list(cell.get("warnings") or [])
    blocking_checks = [c for c in checks if c.get("blocking") and c.get("status") == "BLOCK"]
    fail_checks = [c for c in checks if c.get("blocking") and c.get("status") == "FAIL"]
    if target == "ptrade":
        if blocking_checks:
            cell["shadow"] = {
                "status": "SKIPPED_CONVERSION_BLOCK",
                "reason": "转换或静态已 BLOCK，影子未运行",
                "compare": None, "max_abs_pp": None, "rms_pp": None,
                "trades_diffs": None, "nav_diffs": None,
                "warnings": [], "manual_review_required": False,
            }
            checks.append(_mk_check(
                "T1-PT-SHADOW", "离线影子零容差", "SKIPPED", blocking=False,
                rule_ids=[], messages=["转换或静态已 BLOCK，影子未运行（SKIPPED_CONVERSION_BLOCK）"],
                summary="SKIPPED_CONVERSION_BLOCK",
            ))
            status = "BLOCK"
        elif not slice_provided:
            cell["shadow"] = {
                "status": "NOT_PROVIDED",
                "reason": "SHADOW_SLICE_NOT_PROVIDED",
                "compare": None, "max_abs_pp": None, "rms_pp": None,
                "trades_diffs": None, "nav_diffs": None,
                "warnings": [], "manual_review_required": False,
            }
            checks.append(_mk_check(
                "T1-PT-SHADOW", "离线影子零容差", "UNKNOWN", blocking=False,
                rule_ids=["SHADOW_SLICE_NOT_PROVIDED"],
                messages=["冻结离线切片未提供；PTrade 影子未运行（T1-A）"],
                summary="SHADOW_SLICE_NOT_PROVIDED",
            ))
            rules.append(_make_rule(
                "T1-PT-SHADOW", "SHADOW_SLICE_NOT_PROVIDED", "UNKNOWN",
                "冻结离线切片未提供；PTrade 影子未运行（不掩盖、不刷绿）", "",
            ))
            status = "UNKNOWN"
        else:
            sr = dict(shadow_result or {})
            sstatus = str(sr.get("status") or "UNKNOWN")
            sw = [str(w) for w in (sr.get("warnings") or [])]
            manual = bool(sr.get("manual_review_required")) or bool(sw)
            for w in sw:
                if w not in warnings: warnings.append(w)
            cw = sw + (["MANUAL_REVIEW_REQUIRED"] if manual else [])
            mmsg = ("MANUAL_REVIEW_REQUIRED: " + (", ".join(sw) or "manual review")) if manual else ""
            tail = " MANUAL_REVIEW_REQUIRED" if manual else ""
            ms = {"compare": sr.get("compare"), "max_abs_pp": sr.get("max_abs_pp"), "rms_pp": sr.get("rms_pp"),
                  "trades_diffs": sr.get("trades_diffs"), "nav_diffs": sr.get("nav_diffs"),
                  "warnings": sw, "manual_review_required": manual}
            if sstatus == "PASS":
                cell["shadow"] = {"status": "PASS", "reason": sr.get("reason", "逐位相等（容差 0）"), **ms}
                checks.append(_mk_check("T1-PT-SHADOW", "离线影子零容差", "PASS", blocking=False, rule_ids=[],
                    messages=["影子零容差逐位比较通过"] + ([mmsg] if manual else []), warnings=cw,
                    summary="PASS (tolerance 0)" + tail))
                status = "PASS"
            elif sstatus == "FAIL":
                reason = str(sr.get("reason") or "影子零容差比较不一致")
                cell["shadow"] = {"status": "FAIL", "reason": sr.get("reason", "影子零容差比较不一致"), **ms}
                rules.append(_make_rule("T1-PT-SHADOW", "SHADOW_MISMATCH", "FAIL", reason, ""))
                checks.append(_mk_check("T1-PT-SHADOW", "离线影子零容差", "FAIL", blocking=True,
                    rule_ids=["SHADOW_MISMATCH"], messages=[reason] + ([mmsg] if manual else []),
                    warnings=cw, summary="FAIL (tolerance 0)" + tail))
                status = "FAIL"
            else:
                reason = str(sr.get("reason") or "SHADOW_ENGINE_ERROR")
                msg = str(sr.get("message") or "影子引擎未跑通/无法比较；不缩窗、不补数、不伪造")
                cell["shadow"] = {"status": "UNKNOWN", "reason": reason, **ms,
                    "max_abs_pp": None, "rms_pp": None, "trades_diffs": None, "nav_diffs": None}
                checks.append(_mk_check("T1-PT-SHADOW", "离线影子零容差", "UNKNOWN", blocking=False,
                    rule_ids=[reason], messages=[msg] + ([mmsg] if manual else []), warnings=cw, summary=reason + tail))
                rules.append(_make_rule("T1-PT-SHADOW", reason if reason.startswith(("SHADOW_", "TABLE_")) else "SHADOW_ENGINE_ERROR",
                    "UNKNOWN", msg, ""))
                status = "UNKNOWN"
    else:
        non_pass = [
            c for c in checks
            if c.get("status") in ("BLOCK", "FAIL", "UNKNOWN")
            and c.get("check_id") not in ("T1-QMT-WARN-T1", "T1-QMT-REAL")
        ]
        if any(c.get("status") == "BLOCK" for c in non_pass):
            status = "BLOCK"
        elif any(c.get("status") == "FAIL" for c in non_pass):
            status = "FAIL"
        elif non_pass:
            status = "UNKNOWN"
        else:
            status = "PASS"
        cell["shadow"] = {
            "status": "NOT_APPLICABLE",
            "reason": "QMT 仅静态检查，无本地影子对账",
            "compare": None, "max_abs_pp": None, "rms_pp": None,
            "trades_diffs": None, "nav_diffs": None,
            "warnings": [], "manual_review_required": False,
        }
    # remove duplicate shadow checks if re-resolving
    seen_shadow = False
    cleaned_checks: list[dict[str, Any]] = []
    for c in checks:
        if c.get("check_id") == "T1-PT-SHADOW":
            if seen_shadow:
                continue
            seen_shadow = True
        cleaned_checks.append(c)
    checks = cleaned_checks
    cell["checks"] = checks
    cell["blocking_rules"] = rules
    cell["warnings"] = warnings
    cell["status"] = status
    # attribution merge from rules (prefer first rule primary)
    if rules:
        first_attr = rules[0].get("attribution", {})
        primary = first_attr.get("primary") or "UNKNOWN_UPSTREAM"
        secondary: list[str] = []
        for r in rules:
            for s in (r.get("attribution", {}) or {}).get("secondary", []) or []:
                if s not in secondary:
                    secondary.append(s)
        rationale = "；".join(
            str((r.get("attribution", {}) or {}).get("rationale", "")) for r in rules[:3] if r.get("attribution")
        )
        cell["attribution"] = {"primary": primary, "secondary": secondary, "rationale": rationale}
    else:
        cell["attribution"] = {
            "primary": None, "secondary": [],
            "rationale": "T1 离线检查通过；正式 W5 结论须待 T2 真平台对账",
        }
    if status == "PASS":
        cell["next_action"] = "无（T1 离线检查通过；正式 W5 结论须待 T2 真平台对账）"
    elif status == "FAIL":
        cell["next_action"] = "保留导出与差异表，定位首处分叉后另案处理；不得调阈值刷绿"
    elif status == "BLOCK":
        c3 = any(r.get("c3_followup_candidate") for r in rules)
        cell["next_action"] = (
            "另案 C3-FOLLOWUP 修复后以新 --out 目录复跑 T1" if c3
            else "按归因修复后以新 --out 目录复跑 T1；不得调阈值刷绿"
        )
    elif status == "ENV_ERROR":
        cell["next_action"] = "检查宿主 Python/子进程环境后以新 --out 目录重跑"
    else:
        cell["next_action"] = "补齐冻结切片/证据后以新 --out 目录复跑 T1"
    return cell


# ---------------------------------------------------------------------------
# Shadow slice extraction + safe shadow worker (T1-B)
# ---------------------------------------------------------------------------


def _coerce_capital(value: Any) -> int | float:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InputError("SHADOW_CAPITAL_INVALID") from exc
    if not dec.is_finite() or dec <= 0:
        raise InputError("SHADOW_CAPITAL_INVALID")
    if dec == dec.to_integral_value():
        return int(dec)
    return float(dec)


def _shadow_safety_check(
    slice_meta: Mapping[str, Any],
    db_path: Any,
    out_root: Any,
    t1_root: Any,
    repo_root: Path,
    worktrees: list[Path],
    env: Mapping[str, str],
) -> None:
    if not isinstance(slice_meta, Mapping) or slice_meta.get("provided") is not True:
        raise ShadowSafetyError("SHADOW_SLICE_NOT_PROVIDED")
    if slice_meta.get("wal_closed") is not True:
        raise ShadowSafetyError("SHADOW_SLICE_WAL_NOT_CLOSED")
    slice_dir = Path(slice_meta.get("slice_dir", "")).resolve()
    db_res = Path(db_path).resolve()
    if not (db_res == slice_dir or slice_dir in db_res.parents):
        raise ShadowSafetyError("SHADOW_DB_OUTSIDE_SLICE")
    prod_paths = _production_data_paths(worktrees, env)
    for prod in prod_paths:
        try:
            prod_path = Path(prod).resolve()
        except OSError:
            continue
        if db_res == prod_path or (prod_path.is_dir() and prod_path in db_res.parents):
            raise ShadowSafetyError("SHADOW_DB_PRODUCTION_PATH")
    t1_res = Path(t1_root).resolve()
    out_res = Path(out_root).resolve()
    if not (out_res == t1_res or t1_res in out_res.parents):
        raise ShadowSafetyError("SHADOW_OUT_ROOT_OUTSIDE_T1")
    # re-enforce C2 slice dir safety
    try:
        _assert_shadow_slice_safety(slice_dir, repo_root, worktrees, env)
    except InputError as exc:
        raise ShadowSafetyError(str(exc)) from exc


def _suite_params_summary(suite: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("costs", "metric_rules"):
        val = suite.get(key)
        out[key] = dict(val) if _is_mapping(val) else val
    for key in ("slippage", "benchmark", "currency", "decision_precision"):
        out[key] = suite.get(key)
    return out


def _build_shadow_engine_input(
    ctx: Mapping[str, Any],
    strategy_path: Path,
    out_root: Path,
    slice_meta: Mapping[str, Any],
) -> dict[str, Any]:
    suite = ctx["suite"]
    repo_root = Path(ctx["repo_root"])
    worktrees = list(ctx.get("worktrees") or [repo_root])
    window = suite.get("window") or {}
    forbidden = _production_data_paths(worktrees, ctx.get("env") or os.environ)
    return {
        "strategy_path": str(strategy_path),
        "start": window.get("start"),
        "end": window.get("end"),
        "profile": suite.get("engine_profile"),
        "db_path": str(slice_meta.get("db_path")),
        "slice_dir": str(slice_meta.get("slice_dir")),
        "out_root": str(out_root),
        "t1_root": str(ctx["out_root"]),
        "capital": _coerce_capital(suite.get("capital")),
        "match_price_mode": suite.get("match_price_mode"),
        "engine_profile": suite.get("engine_profile"),
        "forbidden_data_paths": forbidden,
        **_suite_params_summary(suite),
    }


def _shadow_env(repo_root: Path, slice_dir: Path) -> dict[str, str]:
    return _base_child_env(repo_root, slice_dir)


def _execute_shadow_worker(
    input_doc: dict[str, Any],
    env: dict[str, str],
    cwd: Path,
    input_file: Path,
    timeout: int,
) -> dict[str, Any]:
    _write_json_lf(input_file, input_doc)
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(_SCRIPT_PATH), "_shadow-engine", "--input", str(input_file)],
            capture_output=True, env=env, cwd=str(cwd), timeout=timeout,
        )
        return {"returncode": int(proc.returncode), "stdout": proc.stdout or b"", "stderr": proc.stderr or b""}
    except subprocess.TimeoutExpired as exc:
        return {
            "returncode": 124,
            "stdout": exc.stdout or b"",
            "stderr": (exc.stderr or b"") + b"\nshadow engine timeout",
        }
    except OSError as exc:
        return {
            "returncode": 127,
            "stdout": b"",
            "stderr": f"shadow engine spawn failed: {type(exc).__name__}".encode("utf-8"),
        }


def _read_csv_rows(path: Path) -> tuple[list[str] | None, list[dict[str, str]] | None]:
    if not path.is_file():
        return None, None
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None, None
    import io

    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        rows = [
            {str(k): ("" if v is None else str(v)) for k, v in row.items() if k is not None}
            for row in reader
        ]
        header = list(reader.fieldnames or [])
        return header, rows
    except csv.Error:
        return None, None


def derive_shadow_tables(
    strategy_id: str, orig_dir: Path, conv_dir: Path
) -> dict[str, list[dict[str, str]]]:
    """Derive display/audit tables from exported CSVs (never overrides compare)."""
    out: dict[str, list[dict[str, str]]] = {
        "trades_compare": [],
        "nav_diff": [],
        "position_diff": [],
        "signals_compare": [],
    }
    orig_dir = Path(orig_dir)
    conv_dir = Path(conv_dir)
    expected_trade_cols = [
        "datetime", "code", "action", "volume", "price", "commission", "tax", "pnl", "amount"
    ]
    o_head, o_rows = _read_csv_rows(orig_dir / "trades.csv")
    c_head, c_rows = _read_csv_rows(conv_dir / "trades.csv")
    if o_rows is None or c_rows is None:
        out["trades_compare"].append({
            "strategy_id": strategy_id, "row_index": "", "datetime": "", "code": "",
            "action": "", "volume": "", "price": "", "commission": "", "tax": "",
            "pnl": "", "amount": "", "fields_diff": "", "match_status": "UNKNOWN",
            "reason": "缺少 trades.csv（不猜列、不补零）",
        })
    else:
        missing_cols = [
            col for col in expected_trade_cols
            if col not in (o_head or []) or col not in (c_head or [])
        ]
        if missing_cols:
            out["trades_compare"].append({
                "strategy_id": strategy_id, "row_index": "", "datetime": "", "code": "",
                "action": "", "volume": "", "price": "", "commission": "", "tax": "",
                "pnl": "", "amount": "", "fields_diff": ";".join(missing_cols),
                "match_status": "UNKNOWN", "reason": "缺少列（不猜列）",
            })
        else:
            max_len = max(len(o_rows), len(c_rows))
            for idx in range(max_len):
                if idx >= len(o_rows) or idx >= len(c_rows):
                    src = o_rows[idx] if idx < len(o_rows) else c_rows[idx]
                    out["trades_compare"].append({
                        "strategy_id": strategy_id, "row_index": str(idx),
                        "datetime": src.get("datetime", ""), "code": src.get("code", ""),
                        "action": src.get("action", ""), "volume": src.get("volume", ""),
                        "price": src.get("price", ""), "commission": src.get("commission", ""),
                        "tax": src.get("tax", ""), "pnl": src.get("pnl", ""),
                        "amount": src.get("amount", ""), "fields_diff": "ROW_MISSING",
                        "match_status": "MISMATCH", "reason": "一侧行缺失",
                    })
                    continue
                a, b = o_rows[idx], c_rows[idx]
                diffs = [col for col in expected_trade_cols if str(a.get(col, "")) != str(b.get(col, ""))]
                out["trades_compare"].append({
                    "strategy_id": strategy_id, "row_index": str(idx),
                    "datetime": a.get("datetime", ""), "code": a.get("code", ""),
                    "action": a.get("action", ""), "volume": a.get("volume", ""),
                    "price": a.get("price", ""), "commission": a.get("commission", ""),
                    "tax": a.get("tax", ""), "pnl": a.get("pnl", ""),
                    "amount": a.get("amount", ""), "fields_diff": ";".join(diffs),
                    "match_status": "MATCH" if not diffs else "MISMATCH",
                    "reason": "" if not diffs else ("差异字段: " + ", ".join(diffs)),
                })

    o_head_d, o_daily = _read_csv_rows(orig_dir / "daily_stats.csv")
    c_head_d, c_daily = _read_csv_rows(conv_dir / "daily_stats.csv")
    req_daily = ["date", "total_asset", "cash", "market_value"]
    if o_daily is None or c_daily is None or any(
        col not in (o_head_d or []) or col not in (c_head_d or []) for col in req_daily
    ):
        missing = [
            col for col in req_daily
            if col not in (o_head_d or []) or col not in (c_head_d or [])
        ] if o_daily is not None and c_daily is not None else ["daily_stats.csv"]
        out["nav_diff"].append({
            "strategy_id": strategy_id, "date": "", "orig_total_asset": "",
            "conv_total_asset": "", "diff": "", "diff_pp": "", "cash_diff": "",
            "market_value_diff": "", "positions_diff": "UNKNOWN", "status": "UNKNOWN",
        })
        out["position_diff"].append({
            "strategy_id": strategy_id, "date": "", "orig_cash": "", "conv_cash": "",
            "cash_diff": "", "orig_market_value": "", "conv_market_value": "",
            "mv_diff": "", "positions_summary_match": "UNKNOWN", "status": "UNKNOWN",
        })
    else:
        c_by_date = {str(r.get("date", "")): r for r in c_daily}
        has_positions = "positions" in (o_head_d or []) and "positions" in (c_head_d or [])
        for a in o_daily:
            d = str(a.get("date", ""))
            b = c_by_date.get(d)
            if b is None:
                out["nav_diff"].append({
                    "strategy_id": strategy_id, "date": d,
                    "orig_total_asset": a.get("total_asset", ""), "conv_total_asset": "",
                    "diff": "", "diff_pp": "", "cash_diff": "", "market_value_diff": "",
                    "positions_diff": "UNKNOWN", "status": "MISMATCH",
                })
                out["position_diff"].append({
                    "strategy_id": strategy_id, "date": d,
                    "orig_cash": a.get("cash", ""), "conv_cash": "", "cash_diff": "",
                    "orig_market_value": a.get("market_value", ""),
                    "conv_market_value": "", "mv_diff": "",
                    "positions_summary_match": "UNKNOWN", "status": "MISMATCH",
                })
                continue
            try:
                o_ta = Decimal(str(a.get("total_asset", "")))
                c_ta = Decimal(str(b.get("total_asset", "")))
                o_cash = Decimal(str(a.get("cash", "")))
                c_cash = Decimal(str(b.get("cash", "")))
                o_mv = Decimal(str(a.get("market_value", "")))
                c_mv = Decimal(str(b.get("market_value", "")))
            except (InvalidOperation, ValueError):
                out["nav_diff"].append({
                    "strategy_id": strategy_id, "date": d,
                    "orig_total_asset": a.get("total_asset", ""),
                    "conv_total_asset": b.get("total_asset", ""),
                    "diff": "", "diff_pp": "", "cash_diff": "",
                    "market_value_diff": "", "positions_diff": "UNKNOWN",
                    "status": "UNKNOWN",
                })
                out["position_diff"].append({
                    "strategy_id": strategy_id, "date": d,
                    "orig_cash": a.get("cash", ""), "conv_cash": b.get("cash", ""),
                    "cash_diff": "", "orig_market_value": a.get("market_value", ""),
                    "conv_market_value": b.get("market_value", ""), "mv_diff": "",
                    "positions_summary_match": "UNKNOWN", "status": "UNKNOWN",
                })
                continue
            diff = c_ta - o_ta
            diff_pp = (diff / o_ta * Decimal(100)) if o_ta != 0 else None
            cash_diff = c_cash - o_cash
            mv_diff = c_mv - o_mv
            pos_match = "UNKNOWN"
            if has_positions:
                pos_match = "MATCH" if str(a.get("positions", "")) == str(b.get("positions", "")) else "MISMATCH"
            nav_status = "UNKNOWN" if not has_positions else (
                "MATCH" if diff == 0 and cash_diff == 0 and mv_diff == 0 and pos_match == "MATCH" else "MISMATCH"
            )
            out["nav_diff"].append({
                "strategy_id": strategy_id, "date": d,
                "orig_total_asset": str(a.get("total_asset", "")),
                "conv_total_asset": str(b.get("total_asset", "")),
                "diff": format(diff, "f"),
                "diff_pp": format(diff_pp, "f") if diff_pp is not None else "",
                "cash_diff": format(cash_diff, "f"),
                "market_value_diff": format(mv_diff, "f"),
                "positions_diff": "UNKNOWN" if not has_positions else ("MATCH" if pos_match == "MATCH" else "DIFF"),
                "status": nav_status,
            })
            out["position_diff"].append({
                "strategy_id": strategy_id, "date": d,
                "orig_cash": str(a.get("cash", "")), "conv_cash": str(b.get("cash", "")),
                "cash_diff": format(cash_diff, "f"),
                "orig_market_value": str(a.get("market_value", "")),
                "conv_market_value": str(b.get("market_value", "")),
                "mv_diff": format(mv_diff, "f"),
                "positions_summary_match": pos_match,
                "status": "UNKNOWN" if not has_positions else ("MATCH" if nav_status == "MATCH" else "MISMATCH"),
            })
    out["signals_compare"].append({
        "strategy_id": strategy_id, "date": "", "signal_type": "selection",
        "orig_value": "", "conv_value": "", "match_status": "UNKNOWN",
        "reason": "结构性缺选股日志（T2 另核）",
    })
    return out


def _first_last_by_col(rows: Any, col: str) -> tuple[Decimal, Decimal] | None:
    if not rows: return None
    try:
        first = Decimal(str(rows[0].get(col, "")).strip())
        last = Decimal(str(rows[-1].get(col, "")).strip())
    except (InvalidOperation, ValueError):
        return None
    return (first, last) if first.is_finite() and last.is_finite() else None


def _shadow_export_warnings(orig_dir: Any, conv_dir: Any) -> list[str]:
    """W-02 false-PASS advisory markers derived from exported CSVs (never flips status)."""
    warnings: list[str] = []
    dirs = [Path(d) if d is not None else None for d in (orig_dir, conv_dir)]
    def _read(dirp: Path | None, name: str):
        return _read_csv_rows(dirp / name) if dirp is not None else (None, None)
    if all(not _read(d, "trades.csv")[1] for d in dirs):
        warnings.append("SHADOW_BOTH_SIDES_ZERO_TRADES")
    dh = [_read(d, "daily_stats.csv") for d in dirs]
    bench = next((br for d in dirs for bh, br in [_read(d, "benchmark.csv")] if br and "close" in (bh or [])), None)
    if bench and all(dr and "total_asset" in (h or []) for h, dr in dh):
        rets = [_first_last_by_col(dr, "total_asset") for _h, dr in dh]
        bret = _first_last_by_col(bench, "close")
        if bret and all(rets) and bret[0] != 0 and all(f != 0 for f, _l in rets):
            bf, bl = bret
            if all((l - f) * bf == (bl - bf) * f for f, l in rets):
                warnings.append("SHADOW_BOTH_SIDES_RETURN_EQUALS_BENCHMARK")
    return warnings


def _shadow_export_path_guard(raw_path: str, base_cwd: Path, side_root: Path,
                              out_root: Path) -> tuple[Path | None, str | None]:
    try:
        raw = Path(raw_path)
        resolved = (raw if raw.is_absolute() else base_cwd / raw).resolve()
        sr, orr = side_root.resolve(), out_root.resolve()
        if sr not in resolved.parents or orr not in resolved.parents:
            return None, "SHADOW_EXPORT_PATH_OUTSIDE_ALLOWED_ROOTS"
        probe = resolved
        while True:
            if _is_symlink_or_reparse(probe):
                return None, "SHADOW_EXPORT_PATH_SYMLINK_OR_REPARSE"
            if probe == orr or probe.parent == probe:
                break
            probe = probe.parent
        return (resolved, None) if resolved.is_dir() else (None, "SHADOW_EXPORT_PATH_NOT_DIRECTORY")
    except OSError:
        return None, "SHADOW_EXPORT_PATH_RESOLVE_FAILED"


def _persist_shadow_exports(src_dir: Path, exports_dir: Path, side: str,
                            out_root: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    src_res, out_res = src_dir.resolve(), out_root.resolve()
    pending: list[tuple[Path, Path]] = []
    try:
        for dirpath, dirnames, filenames in os.walk(src_dir, followlinks=False):
            here = Path(dirpath)
            if any(_is_symlink_or_reparse(here / d) for d in dirnames):
                return None, "SHADOW_EXPORT_SYMLINK_OR_REPARSE"
            for name in sorted(filenames):
                p = here / name
                rp = p.resolve()
                if _is_symlink_or_reparse(p):
                    return None, "SHADOW_EXPORT_SYMLINK_OR_REPARSE"
                if src_res not in rp.parents or out_res not in rp.parents:
                    return None, "SHADOW_EXPORT_PATH_OUTSIDE_ALLOWED_ROOTS"
                if not rp.is_file():
                    return None, "SHADOW_EXPORT_NOT_REGULAR_FILE"
                pending.append((p, p.relative_to(src_dir)))
        exports_dir.mkdir(parents=True, exist_ok=True)
        files_info: list[dict[str, Any]] = []
        for p, rel in sorted(pending, key=lambda x: x[1].as_posix()):
            raw = p.read_bytes()
            dst = exports_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw)
            files_info.append({"path": f"shadow/{side}/exports/{rel.as_posix()}",
                               "bytes": len(raw), "sha256": _sha256_bytes(raw)})
    except OSError:
        return None, "SHADOW_EXPORT_COPY_FAILED"
    return files_info, None


def _run_shadow_cell(
    ctx: Mapping[str, Any],
    cell_dir: Path,
    artifact_path: Path,
    shadow_runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    slice_meta = ctx.get("slice_meta") or {}
    repo_root = Path(ctx["repo_root"])
    worktrees = list(ctx.get("worktrees") or [repo_root])
    env_map = dict(ctx.get("env") or os.environ)
    out_root = Path(ctx["out_root"])
    window = (ctx["suite"].get("window") or {})
    # Hard safety assertions BEFORE anything runs.
    _shadow_safety_check(
        slice_meta, slice_meta.get("db_path"), out_root / "_work", out_root,
        repo_root, worktrees, env_map,
    )
    shadow_dir = cell_dir / "shadow"
    shadow_dir.mkdir(parents=True, exist_ok=True)
    side_order = iter(("original", "converted"))
    side_records: dict[str, dict[str, Any]] = {}
    work_root = out_root / "_work" / "shadow_runs" / f"{ctx['strategy_id']}_{ctx['target']}"

    try:
        from quantstudio.strategy_compiler.validators import compare_roundtrip as cr
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNKNOWN", "reason": "SHADOW_ENGINE_ERROR",
            "message": f"compare_roundtrip import failed: {type(exc).__name__}",
            "compare": None, "max_abs_pp": None, "rms_pp": None,
            "trades_diffs": None, "nav_diffs": None,
            "tables": derive_shadow_tables(ctx["strategy_id"], Path("/nonexistent_o"), Path("/nonexistent_c")),
        }

    def _safe_run_engine(strategy_path: Path, start: str, end: str, profile: str = "daily-bar-v1"):
        try:
            side = next(side_order)
        except StopIteration:
            side = f"extra_{len(side_records)}"
        side_root = work_root / side
        side_cwd = side_root / "cwd"
        side_root.mkdir(parents=True, exist_ok=True)
        side_cwd.mkdir(parents=True, exist_ok=True)
        _shadow_safety_check(
            slice_meta, slice_meta.get("db_path"), side_root, out_root,
            repo_root, worktrees, env_map,
        )
        input_doc = _build_shadow_engine_input(ctx, Path(strategy_path), side_root, slice_meta)
        input_doc["start"] = start
        input_doc["end"] = end
        input_doc["profile"] = profile
        input_file = work_root / side / "shadow_input.json"
        env = _shadow_env(repo_root, Path(slice_meta.get("slice_dir")))
        proc_result = _execute_shadow_worker(
            input_doc, env, side_cwd, input_file, int(ctx.get("shadow_timeout_seconds", 1800))
        )
        raw_rc = int(proc_result.get("returncode", 127))
        stdout = proc_result.get("stdout", b"") or b""
        stderr = proc_result.get("stderr", b"") or b""
        side_dir = shadow_dir / side
        side_dir.mkdir(parents=True, exist_ok=True)
        (side_dir / "stdout.txt").write_bytes(stdout)
        (side_dir / "stderr.txt").write_bytes(stderr)
        text = stdout.decode("utf-8", errors="replace")
        m = re.search(r"结果导出:\s*(.+)", text)
        raw_out = m.group(1).strip() if m else None
        exports_dir = shadow_dir / side / "exports"
        export_files: list[dict[str, Any]] = []
        guard_error: str | None = None
        out_dir: Path | None = None
        if raw_out is None:
            if raw_rc == 0:
                guard_error = "SHADOW_EXPORT_PATH_MISSING"
        else:
            kept_dir, guard_error = _shadow_export_path_guard(raw_out, side_cwd, side_root, out_root)
            if kept_dir is not None:
                persisted, copy_error = _persist_shadow_exports(kept_dir, exports_dir, side, out_root)
                if copy_error is not None or persisted is None:
                    guard_error = copy_error or "SHADOW_EXPORT_COPY_FAILED"
                else:
                    export_files = persisted
                    out_dir = exports_dir
        side_records[side] = {
            "returncode": raw_rc,
            "raw_returncode": raw_rc,
            "path_guard_error": guard_error,
            "out_dir": out_dir,
            "exports": export_files,
            "stdout_rel": f"{ctx['strategy_id']}/{ctx['target']}/shadow/{side}/stdout.txt",
            "stderr_rel": f"{ctx['strategy_id']}/{ctx['target']}/shadow/{side}/stderr.txt",
            "input_doc": input_doc,
            "env": env,
            "cwd": str(side_cwd),
        }
        tail = text[-300:]
        return raw_rc, tail, (out_dir if raw_rc == 0 and out_dir is not None else None)

    orig_run_engine = cr._run_engine
    cr._run_engine = _safe_run_engine
    try:
        compare = cr.compare_roundtrip(
            ctx["source_path"], artifact_path,
            start=window.get("start"), end=window.get("end"),
            profile=str(ctx["suite"].get("engine_profile") or "daily-bar-v1"),
            excluded=False,
        )
    except Exception as exc:  # noqa: BLE001
        compare = {
            "status": "ENGINE_ERROR", "nav_equal": None, "trades_equal": None,
            "nav_diffs": 0, "trades_diffs": 0,
            "summary": f"compare_roundtrip exception: {type(exc).__name__}",
        }
    finally:
        cr._run_engine = orig_run_engine
    if not isinstance(compare, dict):
        compare = {"status": "ENGINE_ERROR", "summary": "compare_roundtrip returned non-dict"}
    # Persistent exports are copied during each side run and consumed by compare/derive/manifest.
    export_info: dict[str, list[dict[str, Any]]] = {
        side: list((side_records.get(side) or {}).get("exports") or [])
        for side in ("original", "converted")
    }
    export_dirs: dict[str, Path | None] = {
        side: (side_records.get(side) or {}).get("out_dir")
        for side in ("original", "converted")
    }
    # W-02 false-PASS advisory warnings (never changes status PASS/FAIL semantics).
    shadow_warnings = _shadow_export_warnings(
        export_dirs.get("original"), export_dirs.get("converted")
    )
    # Derive tables
    if export_dirs.get("original") and export_dirs.get("converted"):
        tables = derive_shadow_tables(
            ctx["strategy_id"], export_dirs["original"], export_dirs["converted"]
        )
    else:
        tables = derive_shadow_tables(
            ctx["strategy_id"], Path("/nonexistent_original"), Path("/nonexistent_converted")
        )
    # tech_etf signal evidence: use the C4a read-only extractor on both shadow stderr logs.
    if ctx["strategy_id"] == "tech_etf":
        try:
            rec_mod = _load_reconcile_module(repo_root)
            extractor_cfg = ctx["suite"].get("tech_etf_log_extractor") or {}
            top_n = int(extractor_cfg.get("top_n", 3))
            expected_sid = str(extractor_cfg.get("strategy_id", "tech_etf_mvo_rotation"))
            o_log = shadow_dir / "original" / "stderr.txt"
            c_log = shadow_dir / "converted" / "stderr.txt"
            o_text = o_log.read_text(encoding="utf-8", errors="replace") if o_log.is_file() else ""
            c_text = c_log.read_text(encoding="utf-8", errors="replace") if c_log.is_file() else ""
            o_ext = rec_mod.extract_tech_etf_log(o_text, top_n=top_n, expected_sid=expected_sid)
            c_ext = rec_mod.extract_tech_etf_log(c_text, top_n=top_n, expected_sid=expected_sid)
            if o_ext.get("status") == "OK" and c_ext.get("status") == "OK" and (
                o_ext.get("rebalance_dates") == c_ext.get("rebalance_dates")
            ):
                sig_rows: list[dict[str, Any]] = []
                for d in o_ext.get("rebalance_dates", []):
                    oe = o_ext["by_date"].get(d, {})
                    ce = c_ext["by_date"].get(d, {})
                    o_sel = list(oe.get("selected") or [])
                    c_sel = list(ce.get("selected") or [])
                    o_w = oe.get("weights") or {}
                    c_w = ce.get("weights") or {}
                    same = o_sel == c_sel and all(o_w.get(k) == c_w.get(k) for k in set(o_w) | set(c_w))
                    sig_rows.append({
                        "strategy_id": "tech_etf",
                        "date": d,
                        "signal_type": "selection_weight",
                        "orig_value": ",".join(f"{c}={o_w.get(c, '')}" for c in o_sel),
                        "conv_value": ",".join(f"{c}={c_w.get(c, '')}" for c in c_sel),
                        "match_status": "MATCH" if same else "MISMATCH",
                        "reason": "local stderr vs converted stderr（tech_etf_log_extractor）",
                    })
                if sig_rows:
                    tables["signals_compare"] = sig_rows
            else:
                tables["signals_compare"] = [{
                    "strategy_id": "tech_etf", "date": "", "signal_type": "selection",
                    "orig_value": "", "conv_value": "", "match_status": "UNKNOWN",
                    "reason": "结构性缺选股日志（T2 另核）",
                }]
        except Exception:  # noqa: BLE001
            tables["signals_compare"] = [{
                "strategy_id": "tech_etf", "date": "", "signal_type": "selection",
                "orig_value": "", "conv_value": "", "match_status": "UNKNOWN",
                "reason": "结构性缺选股日志（T2 另核）",
            }]
    # Consistency check against authoritative compare PASS
    consistency_error = False
    if str(compare.get("status")) == "PASS":
        for row in tables["trades_compare"]:
            if row.get("match_status") not in ("MATCH",):
                consistency_error = True
        for row in tables["nav_diff"]:
            if row.get("status") == "MISMATCH":
                consistency_error = True
        for row in tables["position_diff"]:
            if row.get("status") == "MISMATCH":
                consistency_error = True
    compare_clean = _sanitize_obj(
        compare, out_dir=out_root, repo_root=repo_root,
        slice_dir=slice_meta.get("slice_dir"), worktrees=worktrees,
    )
    shadow = {
        "schema_version": "item172_t1_shadow_compare_v1",
        "strategy_id": ctx["strategy_id"],
        "window": {"start": window.get("start"), "end": window.get("end")},
        "profile": ctx["suite"].get("engine_profile"),
        "slice": {
            "backup_id": slice_meta.get("backup_id"),
            "db_sha256": slice_meta.get("db_sha256"),
            "wal_closed": slice_meta.get("wal_closed") is True,
            "window_match": slice_meta.get("window_match") is True,
        },
        "compare": compare_clean,
        "sides": {
            side: {
                "returncode": rec.get("returncode"),
                "raw_returncode": rec.get("raw_returncode"),
                "path_guard_error": rec.get("path_guard_error"),
                "stdout_path": rec.get("stdout_rel"),
                "stderr_path": rec.get("stderr_rel"),
            }
            for side, rec in side_records.items()
        },
        "exports": export_info,
        "suite_params": _suite_params_summary(ctx["suite"]),
        "warnings": list(shadow_warnings),
        "manual_review_required": bool(shadow_warnings),
    }
    _write_json_lf(shadow_dir / "compare_result.json", shadow)
    cstatus = str(compare.get("status"))
    if cstatus == "PASS" and not consistency_error:
        status = "PASS"
        reason = "逐位相等（容差 0）"
    elif cstatus == "FAIL":
        status = "FAIL"
        reason = "影子零容差比较不一致（见 compare_result.json）"
    elif consistency_error:
        status = "UNKNOWN"
        reason = "TABLE_CONSISTENCY_ERROR"
    elif cstatus == "PASS":
        status = "PASS"
        reason = "逐位相等（容差 0）"
    else:
        status = "UNKNOWN"
        reason = "SHADOW_ENGINE_ERROR"
    max_abs = ""
    rms = ""
    if tables["nav_diff"] and tables["nav_diff"][0].get("date"):
        vals = []
        ok_vals = True
        for row in tables["nav_diff"]:
            try:
                vals.append(abs(float(row.get("diff_pp", ""))))
            except (TypeError, ValueError):
                ok_vals = False
                break
        if ok_vals and vals:
            max_abs = format(max(vals), "f")
            rms = format((sum(v * v for v in vals) / len(vals)) ** 0.5, "f")
    return {
        "status": status,
        "reason": reason,
        "message": str(compare_clean.get("summary", "")),
        "compare": compare_clean,
        "max_abs_pp": max_abs or None,
        "rms_pp": rms or None,
        "trades_diffs": compare.get("trades_diffs"),
        "nav_diffs": compare.get("nav_diffs"),
        "tables": tables,
        "exports": export_info,
        "warnings": list(shadow_warnings),
        "manual_review_required": bool(shadow_warnings),
        "suite_params": _suite_params_summary(ctx["suite"]),
        "shadow_rel_dir": "shadow",
    }


# ---------------------------------------------------------------------------
# run_cell (conversion worker + evaluation + shadow)
# ---------------------------------------------------------------------------


def run_cell(ctx: Mapping[str, Any], *, shadow_runner: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    sid = ctx["strategy_id"]
    target = ctx["target"]
    out_root = Path(ctx["out_root"])
    repo_root = Path(ctx["repo_root"])
    cell_dir = out_root / sid / target
    cell_dir.mkdir(parents=True, exist_ok=True)
    worker_work = out_root / "_work" / f"{sid}_{target}"
    out_stage = worker_work / "out"
    work_cwd = worker_work / "cwd"
    worker_work.mkdir(parents=True, exist_ok=True)
    out_stage.mkdir(parents=True, exist_ok=True)
    work_cwd.mkdir(parents=True, exist_ok=True)
    no_data_root = out_root / "_work" / "no_data_root"
    no_production_db = out_root / "_work" / "no_production_db" / "quantstudio.db"
    input_doc = {
        "source_path": str(ctx["source_path"]),
        "stage_out": str(out_stage),
        "target": "dual" if target == "ptrade" else "qmt",
        "db_path": str(no_production_db),
        "engine_profile": ctx["suite"].get("engine_profile"),
        "cell_work_dir": str(worker_work),
        "window": ctx["suite"].get("window"),
        "strategy_id": sid,
        "tool_strategy_id": ctx["tool_strategy_id"],
    }
    input_file = worker_work / "cell_input.json"
    _write_json_lf(input_file, input_doc)
    env = _base_child_env(repo_root, no_data_root)
    worker_result: dict[str, Any] | None = None
    stdout_bytes = b""
    stderr_bytes = b""
    env_error: tuple[str, str] | None = None
    timeout = int(ctx.get("cell_timeout_seconds", 300))
    try:
        proc = subprocess.run(
            [ctx.get("python_executable", sys.executable), "-B", str(_SCRIPT_PATH),
             "_cell-worker", "--input", str(input_file)],
            capture_output=True, env=env, cwd=str(work_cwd), timeout=timeout,
        )
        stdout_bytes = proc.stdout or b""
        stderr_bytes = proc.stderr or b""
        if proc.returncode != 0:
            env_error = ("ENV_WORKER_EXIT_NONZERO", f"cell worker exited rc={proc.returncode}")
        else:
            worker_result = _read_worker_result(worker_work / "worker_result.json")
            if worker_result is None:
                env_error = ("ENV_WORKER_RESULT_MISSING", "worker_result.json 缺失或格式错误")
    except subprocess.TimeoutExpired as exc:
        stdout_bytes = exc.stdout or b""
        stderr_bytes = exc.stderr or b""
        env_error = ("ENV_WORKER_TIMEOUT", f"cell worker timeout after {timeout}s")
    except FileNotFoundError:
        env_error = ("ENV_PYTHON_NOT_FOUND", "worker python executable not found")
    except OSError as exc:
        env_error = ("ENV_WORKER_SPAWN_ERROR", f"worker spawn failed: {type(exc).__name__}")
    (cell_dir / "stdout.txt").write_bytes(stdout_bytes)
    (cell_dir / "stderr.txt").write_bytes(stderr_bytes)
    if env_error is not None:
        cell = _env_error_cell(ctx, env_error[0], env_error[1])
        return cell
    if worker_result is not None:
        _write_json_lf(cell_dir / "worker_result.json", worker_result)
        stage_tool_dir = out_stage / str(ctx["tool_strategy_id"])
        _copy_tree_files(stage_tool_dir, cell_dir)
    else:
        worker_result = {}
    cell = _evaluate_common_and_artifact(ctx, cell_dir, worker_result)
    slice_meta = ctx.get("slice_meta") or {}
    slice_provided = bool(slice_meta.get("provided"))
    shadow_result: dict[str, Any] | None = None
    conversion_clean = cell["conversion_status"] == "PASS" and not any(
        c.get("blocking") and c.get("status") == "BLOCK" for c in cell["checks"]
    )
    if target == "ptrade" and slice_provided and conversion_clean:
        artifact_rel = cell.get("artifact_path")
        if artifact_rel:
            runner = shadow_runner or ctx.get("shadow_runner") or _run_shadow_cell
            try:
                shadow_result = runner(ctx, cell_dir, out_root / artifact_rel)
            except ShadowSafetyError as exc:
                shadow_result = {
                    "status": "UNKNOWN", "reason": str(exc) or "SHADOW_SAFETY_ASSERTION_FAILED",
                    "message": "影子安全硬断言失败，引擎未启动",
                    "compare": None, "max_abs_pp": None, "rms_pp": None,
                    "trades_diffs": None, "nav_diffs": None,
                    "tables": {},
                }
            except Exception as exc:  # noqa: BLE001
                shadow_result = {
                    "status": "UNKNOWN", "reason": "SHADOW_ENGINE_ERROR",
                    "message": f"shadow runner exception: {type(exc).__name__}",
                    "compare": None, "max_abs_pp": None, "rms_pp": None,
                    "trades_diffs": None, "nav_diffs": None,
                    "tables": {},
                }
    resolved = resolve_cell_status(
        cell, target, slice_provided=slice_provided, shadow_result=shadow_result
    )
    if isinstance(shadow_result, Mapping) and isinstance(shadow_result.get("tables"), Mapping):
        resolved["_shadow_rows"] = shadow_result["tables"]
    return resolved


# ---------------------------------------------------------------------------
# Worker entry (hidden): `_cell-worker --input <json>`
# ---------------------------------------------------------------------------


def _cell_worker_main(input_path: Path) -> int:
    try:
        doc = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return 3
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return 3
    cell_work = Path(doc["cell_work_dir"])
    cell_work.mkdir(parents=True, exist_ok=True)
    result_path = cell_work / "worker_result.json"
    source_path = Path(doc["source_path"])
    stage_out = Path(doc["stage_out"])
    target = doc["target"]
    db_path = doc.get("db_path")
    engine_profile = doc.get("engine_profile")
    tool_sid = _tool_strategy_id(source_path)
    stage_tool_dir = stage_out / tool_sid
    payload: dict[str, Any] = {
        "tool_strategy_id": tool_sid,
        "output_dir": str(stage_tool_dir),
        "run_card_rel": f"{tool_sid}/run_card.json",
        "status": "UNKNOWN",
        "stage": "NOT_RUN",
        "exception_type": None,
        "message": "",
        "stage_guess": None,
        "exit_code": 0,
    }
    from quantstudio.strategy_compiler import orchestrator as _orch
    try:
        run_card = _orch.orchestrate_source(
            source_path,
            out_dir=stage_out,
            run_smoke=False,
            strict=True,
            target=target,
            db_path=db_path,
            engine_profile=engine_profile,
        )
        payload["status"] = str(run_card.get("status"))
        payload["stage"] = str(run_card.get("stage"))
    except Exception as exc:  # noqa: BLE001
        known = True
        try:
            from quantstudio.strategy_compiler.render import GoldenProtectionError
            from quantstudio.strategy_compiler.contracts import ContractValidationError
            known_types = (GoldenProtectionError, _orch.StrategyPipelineError, ContractValidationError,
                           FileNotFoundError, ValueError)
            known = isinstance(exc, known_types)
        except Exception:  # noqa: BLE001
            known = isinstance(exc, (FileNotFoundError, ValueError))
        payload["exception_type"] = type(exc).__name__
        payload["message"] = str(exc)
        payload["stage"] = "EXCEPTION"
        payload["stage_guess"] = "WRITE_GATE" if type(exc).__name__ == "StrategyPipelineError" else "CONVERSION"
        payload["status"] = "BLOCK" if known else "UNKNOWN"
        if Path(stage_tool_dir / "run_card.json").is_file():
            try:
                rc = json.loads((stage_tool_dir / "run_card.json").read_text(encoding="utf-8"))
                if isinstance(rc, dict):
                    payload["status"] = str(rc.get("status") or payload["status"])
                    payload["stage"] = str(rc.get("stage") or payload["stage"])
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
    _write_json_lf(result_path, payload)
    return 0


# ---------------------------------------------------------------------------
# Shadow engine worker entry (hidden): `_shadow-engine --input <json>`
# ---------------------------------------------------------------------------


def _shadow_engine_main(input_path: Path) -> int:
    try:
        doc = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if not isinstance(doc, dict): return 3
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return 3
    required = ("strategy_path", "start", "end", "db_path", "slice_dir", "out_root", "t1_root",
                "capital", "match_price_mode", "engine_profile", "costs", "slippage",
                "benchmark", "currency", "decision_precision", "metric_rules")
    if any(k not in doc for k in required):
        sys.stderr.write("ERROR: shadow input missing required suite params\n"); return 3
    param_err = _suite_param_contract_error(doc.get("costs"), doc.get("slippage"), doc.get("benchmark"),
                                            doc.get("currency"), doc.get("decision_precision"), doc.get("metric_rules"))
    if param_err is not None:
        sys.stderr.write(f"ERROR: shadow input suite param contract mismatch: {param_err}\n"); return 3
    slice_dir, db_path = Path(doc["slice_dir"]).resolve(), Path(doc["db_path"]).resolve()
    out_root, t1_root = Path(doc["out_root"]).resolve(), Path(doc["t1_root"]).resolve()
    if not (db_path == slice_dir or slice_dir in db_path.parents):
        sys.stderr.write("ERROR: shadow db outside slice dir\n"); return 3
    for raw in doc.get("forbidden_data_paths") or []:
        try:
            p = Path(str(raw)).resolve()
        except OSError:
            continue
        if db_path == p or (p.is_dir() and p in db_path.parents):
            sys.stderr.write("ERROR: shadow db hits production data path\n"); return 3
    if not (out_root == t1_root or t1_root in out_root.parents):
        sys.stderr.write("ERROR: shadow out root outside T1 dir\n"); return 3
    try:
        import quantstudio.backtest.run_ptrade_strategy as rps
        from quantstudio.backtest.backtest_engine import TradeCost
        costs = doc["costs"]
        cost = TradeCost(commission_rate=float(Decimal(costs["commission_rate"])),
                         min_commission=float(Decimal(costs["min_commission"])),
                         stamp_tax_rate=float(Decimal(costs["stamp_tax_rate_default"])),
                         transfer_fee_rate=float(Decimal(costs["transfer_fee_rate"])),
                         slippage_rate=float(Decimal(doc["slippage"])))
        rps.ROOT = out_root
        out_root.mkdir(parents=True, exist_ok=True)
        _result, output_dir, engine = rps.run_backtest(
            doc["strategy_path"], doc["start"], doc["end"], db_path=db_path,
            capital=doc["capital"], match_price_mode=doc["match_price_mode"],
            engine_profile=doc["engine_profile"], cost=cost, coexistence=False, wait_callback=None)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: shadow engine failed ({type(exc).__name__}): {exc}\n"); return 2
    engine_cost = getattr(engine, "cost", None)
    if engine_cost is None:
        sys.stderr.write("ERROR: shadow engine missing engine.cost\n"); return 3
    for attr in ("commission_rate", "min_commission", "stamp_tax_rate",
                 "transfer_fee_rate", "slippage_rate", "fixed_slippage"):
        actual_val, expected_val = getattr(engine_cost, attr, None), getattr(cost, attr)
        if actual_val is None or not (actual_val == expected_val):
            sys.stderr.write(f"ERROR: shadow engine cost mismatch: {attr}\n"); return 3
    try:
        from quantstudio.backtest import ptrade_api as _ptrade_api_mod
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: shadow engine ptrade_api import failed ({type(exc).__name__})\n"); return 3
    api_bench = getattr(getattr(_ptrade_api_mod, "_api", None), "_benchmark", None)
    if not isinstance(api_bench, str) or not api_bench.strip():
        sys.stderr.write("ERROR: shadow engine missing ptrade_api._api._benchmark\n"); return 3
    bare_api = api_bench.strip().upper().split(".")[0]
    bare_expected = str(doc["benchmark"]).strip().upper().split(".")[0]
    if bare_api != bare_expected:
        sys.stderr.write(f"ERROR: shadow engine benchmark mismatch: api={bare_api} expected={bare_expected}\n"); return 3
    resolved_out, guard_err = _shadow_export_path_guard(
        str(output_dir), Path.cwd(), Path(doc["out_root"]), Path(doc["t1_root"])
    )
    if resolved_out is None or guard_err is not None:
        sys.stderr.write(f"ERROR: shadow export path rejected: {guard_err}\n")
        return 3
    print(f"结果导出: {resolved_out}", flush=True)
    return 0


# ---------------------------------------------------------------------------
# Aggregation, tables, manifest
# ---------------------------------------------------------------------------


def aggregate_overall(cells: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = [str(c.get("status")) for c in cells if isinstance(c, Mapping)]
    counts = {
        "total": len(cells),
        "pass": statuses.count("PASS"),
        "block": statuses.count("BLOCK"),
        "fail": statuses.count("FAIL"),
        "unknown": statuses.count("UNKNOWN"),
        "env_error": statuses.count("ENV_ERROR"),
        "warnings": sum(len(c.get("warnings") or []) for c in cells if isinstance(c, Mapping)),
    }
    if counts["env_error"] > 0:
        exit_code = 3
    elif counts["block"] > 0 or counts["fail"] > 0:
        exit_code = 1
    elif counts["unknown"] > 0:
        exit_code = 2
    else:
        exit_code = 0 if counts["pass"] == counts["total"] == 6 else 1
    if counts["block"] > 0 or counts["fail"] > 0:
        overall = "T1_BLOCKED"
        overall_zh = "T1 离线验收：存在阻断（见⑥定责单）；正式 W5 结论须待 T2 真平台对账"
    elif counts["unknown"] > 0 or counts["env_error"] > 0:
        overall = "T1_PARTIAL"
        overall_zh = "T1 离线验收：部分完成（影子待冻结切片或待 T2）；正式 W5 结论须待 T2 真平台对账"
    elif counts["pass"] == counts["total"] == 6:
        overall = "T1_OFFLINE_PASS"
        overall_zh = "T1 离线验收通过（不代表正式 W5 结论）；正式 W5 结论须待 T2 真平台对账"
    else:
        overall = "T1_BLOCKED"
        overall_zh = "T1 离线验收：存在阻断（见⑥定责单）；正式 W5 结论须待 T2 真平台对账"
    return {
        "exit_code": exit_code,
        "overall": overall,
        "overall_zh": overall_zh,
        "counts": counts,
    }


def _build_tables(
    cells: list[dict[str, Any]],
    out_root: Path,
    source_metas: list[dict[str, Any]],
    shadow_rows: Mapping[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    tables: dict[str, list[dict[str, Any]]] = {name: [] for name in TABLE_HEADERS}
    for sid, meta in zip(STRATEGY_ORDER, source_metas):
        tables["artifacts"].append({
            "strategy_id": sid, "target": "", "role": "source_strategy",
            "rel_path": meta.get("path"), "bytes": meta.get("raw_bytes"),
            "sha256": meta.get("raw_sha256"), "encoding": "utf-8",
            "bom": "False", "line_endings": "lf",
            "note": f"suite_lf_sha256={meta.get('lf_sha256')} match={meta.get('match')}",
        })
    for cell in cells:
        sid = str(cell.get("strategy_id"))
        target = str(cell.get("target"))
        shadow = cell.get("shadow") if isinstance(cell.get("shadow"), Mapping) else {}
        rules = [r for r in (cell.get("blocking_rules") or []) if isinstance(r, Mapping)]
        blocking_count = sum(1 for r in rules if str(r.get("severity")) in ("BLOCK", "FAIL"))
        attr = cell.get("attribution") if isinstance(cell.get("attribution"), Mapping) else {}
        tables["cells"].append({
            "strategy_id": sid,
            "strategy_name": cell.get("strategy_name"),
            "target": target,
            "cell_status": cell.get("status"),
            "conversion_status": cell.get("conversion_status"),
            "shadow_status": shadow.get("status", ""),
            "qmt_real_status": cell.get("qmt_real_status"),
            "blocking_count": blocking_count,
            "warning_count": len(cell.get("warnings") or []),
            "artifact_rel_path": cell.get("artifact_path") or "",
            "artifact_sha256": cell.get("artifact_sha256") or "",
            "attribution_primary": attr.get("primary") or "",
            "next_action": cell.get("next_action") or "",
        })
        for chk in cell.get("checks") or []:
            if not isinstance(chk, Mapping):
                continue
            tables["checks"].append({
                "strategy_id": sid, "target": target,
                "check_id": chk.get("check_id"),
                "label_zh": chk.get("label_zh"),
                "status": chk.get("status"),
                "blocking": "true" if chk.get("blocking") else "false",
                "rule_ids": "; ".join(str(x) for x in (chk.get("rule_ids") or [])),
                "locations": "; ".join(str(x) for x in (chk.get("locations") or [])),
                "messages": "; ".join(str(x) for x in (chk.get("messages") or [])),
                "attribution_primary": chk.get("attribution_primary") or "",
            })
        for role, key, enc in (
            ("converted_artifact", "artifact_path", cell.get("artifact_encoding") or ""),
            ("run_card", "run_card_path", "utf-8"),
            ("source_import_report", "source_import_report_path", "utf-8"),
            ("stdout", "stdout_path", "utf-8"),
            ("stderr", "stderr_path", "utf-8"),
        ):
            rel = cell.get(key)
            if not rel:
                continue
            info = _file_info_rel(out_root, str(rel))
            tables["artifacts"].append({
                "strategy_id": sid, "target": target, "role": role,
                "rel_path": rel,
                "bytes": info["bytes"] if info["exists"] else "",
                "sha256": info["sha256"] or "",
                "encoding": enc,
                "bom": info["bom"] if info["exists"] else "",
                "line_endings": info["line_endings"] if info["exists"] else "",
                "note": "" if info["exists"] else "missing",
            })
        for rule in rules:
            ra = rule.get("attribution") if isinstance(rule.get("attribution"), Mapping) else {}
            tables["blockers"].append({
                "strategy_id": sid, "target": target,
                "code": rule.get("code"), "severity": rule.get("severity"),
                "phase": rule.get("phase"), "rule_id": rule.get("rule_id"),
                "location": rule.get("location"), "message": rule.get("message"),
                "attribution_primary": ra.get("primary"),
                "attribution_secondary": ";".join(str(x) for x in (ra.get("secondary") or [])),
                "c3_followup_candidate": "true" if rule.get("c3_followup_candidate") else "false",
                "next_action": rule.get("next_action"),
            })
        if target == "qmt":
            tables["blockers"].append({
                "strategy_id": sid, "target": target,
                "code": "QMT_REAL_NOT_RUN_T2", "severity": "WARN",
                "phase": "T1-QMT-REAL", "rule_id": "QMT_REAL_NOT_RUN_T2",
                "location": "", "message": "QMT 真平台未运行（待 T2 真平台对账）；仅静态检查",
                "attribution_primary": "PLATFORM_CAPABILITY", "attribution_secondary": "",
                "c3_followup_candidate": "false", "next_action": "待 T2 另批窗口只读核验",
            })
        if target == "ptrade" and shadow.get("status") in ("NOT_PROVIDED", "UNKNOWN"):
            reason = str(shadow.get("reason") or "SHADOW_SLICE_NOT_PROVIDED")
            if reason.startswith("SHADOW_"):
                tables["blockers"].append({
                    "strategy_id": sid, "target": target,
                    "code": reason, "severity": "UNKNOWN", "phase": "T1-PT-SHADOW",
                    "rule_id": reason, "location": "",
                    "message": "PTrade 影子未提供冻结切片或引擎未跑通（不掩盖）",
                    "attribution_primary": "DATA_CALIBRATION", "attribution_secondary": "",
                    "c3_followup_candidate": "false",
                    "next_action": cell.get("next_action") or "补齐冻结切片后以新 --out 目录复跑 T1-B",
                })
    for name in ("trades_compare", "nav_diff", "position_diff", "signals_compare"):
        rows = shadow_rows.get(name) if isinstance(shadow_rows, Mapping) else None
        if rows:
            tables[name].extend([dict(r) for r in rows if isinstance(r, Mapping)])
        if not tables[name]:
            if name == "trades_compare":
                tables[name].append({
                    "strategy_id": "ALL", "row_index": "", "datetime": "", "code": "",
                    "action": "", "volume": "", "price": "", "commission": "", "tax": "",
                    "pnl": "", "amount": "", "fields_diff": "",
                    "match_status": "NOT_RUN_PENDING_T2",
                    "reason": "无影子数据（待 T1-B 冻结切片 / T2）；不填假数",
                })
            elif name == "nav_diff":
                tables[name].append({
                    "strategy_id": "ALL", "date": "", "orig_total_asset": "",
                    "conv_total_asset": "", "diff": "", "diff_pp": "", "cash_diff": "",
                    "market_value_diff": "", "positions_diff": "",
                    "status": "NOT_RUN_PENDING_T2",
                })
            elif name == "position_diff":
                tables[name].append({
                    "strategy_id": "ALL", "date": "", "orig_cash": "", "conv_cash": "",
                    "cash_diff": "", "orig_market_value": "", "conv_market_value": "",
                    "mv_diff": "", "positions_summary_match": "NOT_RUN_PENDING_T2",
                    "status": "NOT_RUN_PENDING_T2",
                })
            else:
                tables[name].append({
                    "strategy_id": "ALL", "date": "", "signal_type": "selection",
                    "orig_value": "", "conv_value": "", "match_status": "NO_SHADOW_RUN",
                    "reason": "NO_SHADOW_RUN；结构性缺选股日志（T2 另核）",
                })
    return tables


def _evidence_core_summary(out_root: Path) -> str:
    lines: list[str] = []
    for p in sorted(out_root.rglob("*"), key=lambda x: x.relative_to(out_root).as_posix()):
        if not p.is_file():
            continue
        rel = p.relative_to(out_root).as_posix()
        if rel in ("00_summary/acceptance.json", "evidence/MANIFEST-SHA256.txt"):
            continue
        lines.append(f"{_sha256_file(p)}  {rel}\n")
    return _sha256_bytes("".join(lines).encode("utf-8"))


def _write_manifest(out_root: Path) -> None:
    lines: list[str] = []
    for p in sorted(out_root.rglob("*"), key=lambda x: x.relative_to(out_root).as_posix()):
        if not p.is_file():
            continue
        rel = p.relative_to(out_root).as_posix()
        if rel == "evidence/MANIFEST-SHA256.txt":
            continue
        lines.append(f"{_sha256_file(p)}  {rel}\n")
    (out_root / "evidence").mkdir(parents=True, exist_ok=True)
    (out_root / "evidence" / "MANIFEST-SHA256.txt").write_bytes("".join(lines).encode("utf-8"))


def _snapshot_inputs(
    suite_path: Path,
    suite_raw_sha: str,
    source_metas: list[dict[str, Any]],
    slice_meta: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "suite_sha256": suite_raw_sha,
        "suite_bytes": suite_path.stat().st_size if suite_path.is_file() else -1,
        "sources": {m["id"]: m["raw_sha256"] for m in source_metas},
        "slice_files": dict(slice_meta.get("files_snapshot") or {}) if slice_meta.get("provided") else {},
    }


def _verify_inputs_unchanged(
    snapshot: Mapping[str, Any],
    suite_path: Path,
    repo_root: Path,
    source_metas: list[dict[str, Any]],
    slice_meta: Mapping[str, Any],
) -> bool:
    try:
        if not suite_path.is_file():
            return False
        if _sha256_file(suite_path) != snapshot.get("suite_sha256"):
            return False
        for m in source_metas:
            p = Path(repo_root) / str(m["path"])
            if not p.is_file() or _sha256_file(p) != m["raw_sha256"]:
                return False
        if slice_meta.get("provided"):
            now = _snapshot_dir_files(Path(slice_meta["slice_dir"]))
            if now != snapshot.get("slice_files"):
                return False
        return True
    except OSError:
        return False


def _assert_no_forbidden_text(text: str, where: str) -> None:
    for forbidden in DISALLOWED_FORMAL_CLAIMS:
        if forbidden in text:
            raise InputError(f"DISALLOWED_FORMAL_CLAIM:{where}")


# ---------------------------------------------------------------------------
# Main orchestration
# ---------------------------------------------------------------------------


def run_acceptance(
    *,
    suite_path: str | Path,
    out_dir: str | Path,
    shadow_slice: str | Path | None = None,
    generated_at: str | None = None,
    cell_timeout_seconds: int = 300,
    shadow_timeout_seconds: int = 1800,
    cell_runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    shadow_runner: Callable[..., dict[str, Any]] | None = None,
    repo_root: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    worktrees: list[Path] | None = None,
    reconcile_module: Any | None = None,
) -> tuple[int, dict[str, Any]]:
    if not isinstance(cell_timeout_seconds, int) or isinstance(cell_timeout_seconds, bool) or cell_timeout_seconds <= 0:
        raise InputError("CELL_TIMEOUT_INVALID")
    if not isinstance(shadow_timeout_seconds, int) or isinstance(shadow_timeout_seconds, bool) or shadow_timeout_seconds <= 0:
        raise InputError("SHADOW_TIMEOUT_INVALID")
    repo = Path(repo_root).resolve() if repo_root is not None else _REPO_ROOT
    env_map = dict(env if env is not None else os.environ)
    wt_list = [Path(w).resolve() for w in (worktrees if worktrees is not None else _git_worktree_roots(repo))]
    suite_path_obj = Path(suite_path)
    if not suite_path_obj.is_absolute():
        suite_path_obj = Path.cwd() / suite_path_obj
    suite_path_obj = suite_path_obj.resolve()
    reconcile_mod = reconcile_module if reconcile_module is not None else _load_reconcile_module(repo)
    _require_reconcile_interface(reconcile_mod)
    suite_loaded = _load_suite(suite_path_obj, reconcile_mod)
    suite = suite_loaded["suite"]
    source_metas, _source_texts = _strategy_sources(suite, repo)
    if generated_at is not None:
        if not _valid_generated_at(generated_at):
            raise InputError("GENERATED_AT_INVALID")
        gen_at = generated_at
    else:
        gen_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    slice_meta: dict[str, Any] = {"provided": False}
    if shadow_slice is not None:
        slice_meta = validate_shadow_slice(shadow_slice, suite, repo, wt_list, env_map)
    out_res = _validate_out_dir(
        Path(out_dir), repo, wt_list, suite_path_obj,
        Path(slice_meta.get("slice_dir")) if slice_meta.get("provided") else None,
    )
    input_snapshot = _snapshot_inputs(suite_path_obj, suite_loaded["sha256"], source_metas, slice_meta)
    out_res.mkdir(parents=True, exist_ok=True)
    for sub in ("00_summary", "tables", "evidence", "_work"):
        (out_res / sub).mkdir(parents=True, exist_ok=True)
    definitions = cells_definition(suite)
    entries: dict[str, Mapping[str, Any]] = {}
    for sid in STRATEGY_ORDER:
        entry = reconcile_mod._strategy_entry(suite, sid)
        if not _is_mapping(entry):
            raise InputError("C4A_INTERFACE_MISSING")
        entries[sid] = entry
    cells: list[dict[str, Any]] = []
    shadow_rows_accum: dict[str, list[dict[str, Any]]] = {
        "trades_compare": [], "nav_diff": [], "position_diff": [], "signals_compare": [],
    }
    for defn in definitions:
        sid = defn["strategy_id"]
        target = defn["target"]
        ctx = build_cell_ctx(
            suite, entries[sid], target, out_res, repo, slice_meta,
            cell_timeout_seconds=cell_timeout_seconds,
            shadow_timeout_seconds=shadow_timeout_seconds,
            worktrees=wt_list, env=env_map,
            shadow_runner=shadow_runner,
        )
        if cell_runner is not None:
            try:
                cell = cell_runner(ctx)
                if not isinstance(cell, dict):
                    raise TypeError("cell_runner must return dict")
            except Exception as exc:  # noqa: BLE001
                cell = _env_error_cell(ctx, "ENV_CELL_RUNNER_FAILED", f"cell runner failed: {type(exc).__name__}")
        else:
            try:
                cell = run_cell(ctx, shadow_runner=shadow_runner)
            except Exception as exc:  # noqa: BLE001
                cell = _env_error_cell(ctx, "ENV_CELL_EXCEPTION", f"cell failed: {type(exc).__name__}")
        # Normalize required identity fields
        cell.setdefault("strategy_id", sid)
        cell.setdefault("target", target)
        cell.setdefault("strategy_name", defn["strategy_name"])
        cell.setdefault("source_path", defn["source_path"])
        cell.setdefault("source_sha256", defn["source_sha256"])
        cell.setdefault("tool_strategy_id", _tool_strategy_id(defn["source_path"]))
        cell.setdefault("stage", "UNKNOWN")
        cell.setdefault("conversion_status", "UNKNOWN")
        cell.setdefault("checks", [])
        cell.setdefault("blocking_rules", [])
        cell.setdefault("warnings", [])
        cell.setdefault("artifact_path", None)
        cell.setdefault("artifact_sha256", None)
        cell.setdefault("artifact_bytes", 0)
        cell.setdefault("artifact_encoding", None)
        cell.setdefault("run_card_path", None)
        cell.setdefault("source_import_report_path", None)
        cell.setdefault("stdout_path", f"{sid}/{target}/stdout.txt")
        cell.setdefault("stderr_path", f"{sid}/{target}/stderr.txt")
        cell.setdefault("shadow", {"status": "UNKNOWN", "reason": "UNRESOLVED", "compare": None,
                                   "max_abs_pp": None, "rms_pp": None, "trades_diffs": None,
                                   "nav_diffs": None, "warnings": [], "manual_review_required": False})
        cell.setdefault("qmt_real_status", "NOT_RUN_PENDING_T2")
        cell.setdefault("qmt_numeric_shadow", "NOT_APPLICABLE")
        cell.setdefault("attribution", {"primary": None, "secondary": [], "rationale": ""})
        cell.setdefault("status", "UNKNOWN")
        cell.setdefault("next_action", "")
        internal_rows = cell.pop("_shadow_rows", None)
        if isinstance(internal_rows, Mapping):
            for name in shadow_rows_accum:
                if isinstance(internal_rows.get(name), list):
                    shadow_rows_accum[name].extend(internal_rows[name])
        # Write per-cell result files
        cell_dir = out_res / sid / target
        cell_dir.mkdir(parents=True, exist_ok=True)
        _write_json_lf(cell_dir / "cell_result.json", cell)
        artifact_info = _file_info_rel(out_res, cell.get("artifact_path"))
        rc_info = _file_info_rel(out_res, cell.get("run_card_path"))
        rep_info = _file_info_rel(out_res, cell.get("source_import_report_path"))
        out_info = _file_info_rel(out_res, cell.get("stdout_path"))
        err_info = _file_info_rel(out_res, cell.get("stderr_path"))
        _write_json_lf(cell_dir / "artifact_sha256.json", {
            "strategy_id": sid,
            "target": target,
            "converted_artifact": {
                "path": cell.get("artifact_path"),
                "bytes": artifact_info["bytes"],
                "sha256": artifact_info["sha256"],
                "encoding": cell.get("artifact_encoding"),
                "exists": artifact_info["exists"],
            },
            "run_card": {
                "path": cell.get("run_card_path"),
                "bytes": rc_info["bytes"], "sha256": rc_info["sha256"],
                "exists": rc_info["exists"],
            },
            "source_import_report": {
                "path": cell.get("source_import_report_path"),
                "bytes": rep_info["bytes"], "sha256": rep_info["sha256"],
                "exists": rep_info["exists"],
            },
            "stdout": {"path": cell.get("stdout_path"), "bytes": out_info["bytes"],
                       "sha256": out_info["sha256"], "exists": out_info["exists"]},
            "stderr": {"path": cell.get("stderr_path"), "bytes": err_info["bytes"],
                       "sha256": err_info["sha256"], "exists": err_info["exists"]},
        })
        cells.append(cell)
    if not _verify_inputs_unchanged(input_snapshot, suite_path_obj, repo, source_metas, slice_meta):
        raise InputError("INPUT_READONLY_VIOLATION")
    # Clean temp _work before manifest/evidence summary
    shutil.rmtree(out_res / "_work", ignore_errors=True)
    agg = aggregate_overall(cells)
    tables_dict = _build_tables(cells, out_res, source_metas, shadow_rows_accum)
    for name, header in TABLE_HEADERS.items():
        rows = tables_dict.get(name) or []
        _write_csv(
            out_res / "tables" / f"{name}.csv", header,
            [[row.get(col, "") for col in header] for row in rows],
        )
    try:
        suite_display = suite_path_obj.relative_to(repo).as_posix()
    except ValueError:
        suite_display = suite_path_obj.name
    slice_warnings = list(slice_meta.get("warnings") or []) if slice_meta.get("provided") else []
    acceptance: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "formal_w5_pass": False,
        "suite_id": suite.get("suite_id"),
        "suite_baseline_commit": suite.get("baseline_commit"),
        "run_baseline_commit": _git_head_commit(repo),
        "window": suite.get("window"),
        "generated_at": gen_at,
        "host": {"python_version": platform.python_version(), "platform": sys.platform},
        "shadow_slice": {
            "provided": bool(slice_meta.get("provided")),
            "backup_id": slice_meta.get("backup_id") if slice_meta.get("provided") else None,
            "wal_closed": slice_meta.get("wal_closed") if slice_meta.get("provided") else None,
            "db_sha256": slice_meta.get("db_sha256") if slice_meta.get("provided") else None,
            "window_match": slice_meta.get("window_match") if slice_meta.get("provided") else None,
            "slice_warnings": slice_warnings,
        },
        "t1_stages": {
            "t1_a": T1_A_SCOPE,
            "t1_b": T1_B_SCOPE,
            "current_mode": "T1-B" if slice_meta.get("provided") else "T1-A",
        },
        "cells": cells,
        "overall": agg["overall"],
        "overall_zh": agg["overall_zh"],
        "exit_code": agg["exit_code"],
        "counts": agg["counts"],
        "inputs": {
            "suite_path": suite_display,
            "suite_sha256": suite_loaded["sha256"],
            "suite_bytes": suite_loaded["bytes"],
            "extra": {
                "errata3_basis": ERRATA3_BASIS,
                "slice_warnings": slice_warnings,
                "t1_a_t1_b_boundary": "T1-B 须在总控与水位线岗确认 frozen_slice_v1 契约对齐后运行；未对齐前仅跑 T1-A",
            },
            "strategy_sources": source_metas,
        },
        "evidence_manifest_path": "evidence/MANIFEST-SHA256.txt",
        "evidence_manifest_sha256": "",
        "inputs_readonly_verified": True,
    }
    acceptance_text = json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n"
    _assert_no_forbidden_text(acceptance_text, "acceptance")
    acceptance_path = out_res / "00_summary" / "acceptance.json"
    _write_text_lf(acceptance_path, acceptance_text)
    initial_sha = _sha256_file(acceptance_path)
    report_mod = _load_report_module(repo)
    tables_for_render = report_mod.load_tables(out_res / "tables")
    html_text, report_json = report_mod.render_report(
        acceptance, tables_for_render,
        rendered_at=None,
        source_acceptance_path="00_summary/acceptance.json",
        source_acceptance_sha256=initial_sha,
    )
    issues = report_mod.detect_issues(html_text)
    if issues:
        raise InputError("REPORT_SELF_CHECK_FAILED:" + ",".join(issues))
    report_text = json.dumps(report_json, ensure_ascii=False, indent=2) + "\n"
    _assert_no_forbidden_text(html_text, "html")
    _assert_no_forbidden_text(report_text, "report_json")
    _write_text_lf(out_res / "01_T1_主人可视化验收包.html", html_text)
    _write_json_lf(out_res / "00_summary" / "acceptance_report.json", report_json)
    core_h = _evidence_core_summary(out_res)
    acceptance["evidence_manifest_sha256"] = core_h
    acceptance_text = json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n"
    _assert_no_forbidden_text(acceptance_text, "acceptance_final")
    _write_text_lf(acceptance_path, acceptance_text)
    _write_manifest(out_res)
    return agg["exit_code"], acceptance


class _ArgParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401
        raise InputError(f"argument error: {message}")

    def exit(self, status: int = 0, message: str | None = None) -> None:
        if status == 0:
            raise SystemExit(0)
        raise InputError("argument error")


def _build_parser() -> _ArgParser:
    p = _ArgParser(prog="item172_conversion_acceptance.py", add_help=True)
    p.add_argument("--suite", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--shadow-slice", default=None)
    p.add_argument("--generated-at", default=None)
    p.add_argument("--cell-timeout-seconds", type=int, default=300)
    p.add_argument("--shadow-timeout-seconds", type=int, default=1800)
    return p


def _hidden_input(argv: list[str]) -> Path:
    p = _ArgParser(prog="item172_conversion_acceptance.py <hidden>", add_help=False)
    p.add_argument("--input", required=True)
    args = p.parse_args(argv)
    return Path(args.input)


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in ("_cell-worker", "_shadow-engine"):
        mode = args_list[0]
        try:
            input_path = _hidden_input(args_list[1:])
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else 3
        except InputError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 3
        if mode == "_cell-worker":
            try:
                return _cell_worker_main(input_path)
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"ERROR: cell worker failed ({type(exc).__name__})\n")
                return 3
        try:
            return _shadow_engine_main(input_path)
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"ERROR: shadow engine failed ({type(exc).__name__})\n")
            return 3
    parser = _build_parser()
    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 3
    except InputError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 3
    try:
        exit_code, acceptance = run_acceptance(
            suite_path=args.suite,
            out_dir=args.out,
            shadow_slice=args.shadow_slice,
            generated_at=args.generated_at,
            cell_timeout_seconds=args.cell_timeout_seconds,
            shadow_timeout_seconds=args.shadow_timeout_seconds,
        )
    except InputError as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 3
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"ERROR: unexpected input/environment failure ({type(exc).__name__})\n")
        return 3
    print(
        f"T1_ACCEPTANCE overall={acceptance.get('overall')} "
        f"exit_code={exit_code} cells={acceptance.get('counts', {}).get('total')}"
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
