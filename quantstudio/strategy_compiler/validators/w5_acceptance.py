# -*- coding: utf-8 -*-
"""Item 172 C4a · Formal W5 acceptance evaluator (SPEC-W5-TOL-001 v2.0).

Pure-function library: no file I/O, no network, no subprocess, no clock,
no random, no environment access. Only the Python standard library is used.

Public API:
    evaluate_w5(case: Mapping[str, Any]) -> dict[str, Any]
    verdict_to_exit_code(verdict: str) -> int

Aggregation priority (E2 pin):
    0. Input/environment errors are handled by the CLI (exit 3).
    1. ``formal is not True`` -> verdict ``DEGRADED`` (exit 2; never 0).
    2. Otherwise, any precheck/validity blocking UNKNOWN reason
       (schema/frozen missing or mismatch/flows_adjusted not true/non-positive
       initial capital/invalid calendar/benchmark mismatch/end missing) ->
       verdict ``UNKNOWN`` (exit 2). This has priority over any dimension FAIL
       because the inputs are not comparable.
    3. After precheck passes: any dimension EXCEEDS/FAIL -> verdict ``FAIL``
       (exit 1). If another dimension is simultaneously UNKNOWN, both reasons
       are retained in ``blocking_reasons`` and the final verdict is FAIL.
    4. Otherwise any dimension UNKNOWN -> verdict ``UNKNOWN`` (exit 2).
    5. All three dimensions WITHIN with no UNKNOWN/FAIL -> verdict ``PASS``
       (exit 0).

Thresholds (SPEC-W5-TOL-001/v2.0, exact Fraction/Decimal, equality inclusive):
    curve max abs(d) <= 0.01pp AND RMS <= 0.005pp (compared as RMS^2 <= (1/200)^2)
    each percentage metric abs(delta) <= 0.01pp; Sharpe abs(delta) <= 0.01;
    trades count delta == 0.
Direction: platform - local (pp for percentage fields).

Input numbers must be decimal strings or integers. JSON floats, booleans,
NaN/Inf are rejected fail-closed (UNKNOWN). No rounding before comparison.
"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any, Mapping

CASE_SCHEMA_VERSION = "item172_w5_case_v1"
EVALUATOR_VERSION = "item172-c4a-v1"
THRESHOLDS_VERSION = "SPEC-W5-TOL-001/v2.0"
DIRECTION = "platform-local"

CURVE_MAX_ABS_PP = Fraction(1, 100)
CURVE_RMS_PP = Fraction(1, 200)
METRIC_PCT_ABS_PP = Fraction(1, 100)
SHARPE_ABS = Fraction(1, 100)
TRADES_DIFF = 0

METRIC_KEYS = (
    "total_return_pp",
    "excess_return_pp",
    "max_drawdown_pp",
    "annual_return_pp",
    "annual_volatility_pp",
    "win_rate_pp",
    "sharpe",
    "trades",
)
PCT_METRIC_KEYS = (
    "total_return_pp",
    "excess_return_pp",
    "max_drawdown_pp",
    "annual_return_pp",
    "annual_volatility_pp",
    "win_rate_pp",
)

# K-3 frozen metric rules aligned with quantstudio/backtest/ptrade_metrics.py.
ANNUAL_TRADING_DAYS = 250
RISK_FREE_RATE = "0.03"
STD_DDOF = 0
VOLATILITY_DIVISOR = "calendar_business_day_span"
WIN_RATE_PAIRING = "per_sell_trade"
RECOMPUTE_BOTH_ENDS = True
REUSE_SELF_REPORTED_METRICS = False
METRIC_RULES_ID = "qs_w5_metric_rules_v1"
METRIC_RULES = {
    "id": METRIC_RULES_ID,
    "annual_trading_days": ANNUAL_TRADING_DAYS,
    "risk_free_rate": RISK_FREE_RATE,
    "std_ddof": STD_DDOF,
    "volatility_divisor": VOLATILITY_DIVISOR,
    "win_rate_pairing": WIN_RATE_PAIRING,
    "recompute_both_ends": RECOMPUTE_BOTH_ENDS,
    "reuse_self_reported_metrics": REUSE_SELF_REPORTED_METRICS,
}

REQUIRED_FROZEN_FIELDS = (
    "window",
    "benchmark",
    "initial_capital",
    "currency",
    "adjustment",
    "fees",
    "slippage",
    "match_mode",
    "data_snapshot_sha256",
    "local_version",
    "platform_version",
    "library",
    "flows_adjusted",
    "decision_precision",
    "adjustment_anchor",
    "timezone",
    "calendar_sha256",
    "code_mapping_sha256",
    "data_snapshot",
    "qmt_environment",
)
REQUIRED_FEE_KEYS = (
    "commission_rate",
    "min_commission",
    "stamp_tax_rate",
    "transfer_fee_rate",
)
REQUIRED_ANCHOR_FIELDS = (
    "mode",
    "anchor_date",
    "factor_snapshot_sha256",
    "per_code_anchor_verified",
)
REQUIRED_DATA_SNAPSHOT_FIELDS = ("backup_id", "wal_closed", "per_table_sha256")
QMT_EXPECTED_FIELDS = {
    "version": "2.1.36.0",
    "python": "3.6.8",
    "numpy": "1.19.1",
    "pandas": "0.22.0",
    "timer_in_backtest": "NOT_TRIGGERED",
    "full_market_snapshot": "NOT_PROVIDED",
    "file_io": "FORBIDDEN",
    "encoding": "gbk",
}
QMT_UNKNOWN_TOPIC_GROUPS = (
    ("np.linalg.inv", "ewm", "rolling"),
    ("ContextInfo",),
    ("run_daily",),
    ("面板",),
    ("导出格式",),
    ("get_market_data_ex",),
    ("末根",),
    ("passorder",),
    ("T+1",),
    ("复权锚",),
)
OPTIONAL_HASH_FIELDS = (
    "strategy_source_sha256",
    "converted_artifact_sha256",
    "artifact_sha256",
    "data_snapshot_sha256",
)

_DEC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_UINT_RE = re.compile(r"^\d+$")


def verdict_to_exit_code(verdict: str) -> int:
    """Map verdict to CLI exit code (E2 pin).

    PASS -> 0
    FAIL -> 1
    UNKNOWN -> 2
    DEGRADED -> 2 (never 0: DEGRADED is not a formal pass)
    anything else / input-error convention -> 3
    """
    if verdict == "PASS":
        return 0
    if verdict == "FAIL":
        return 1
    if verdict in ("UNKNOWN", "DEGRADED"):
        return 2
    return 3


def _is_mapping(value: Any) -> bool:
    return isinstance(value, Mapping)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_iso_date(value: Any) -> bool:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.fullmatch(value))


def _parse_decimal(value: Any) -> Decimal | None:
    """Strict decimal input: str decimal or int; reject bool/float/NaN/Inf."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or not _DEC_RE.fullmatch(text):
            return None
        try:
            num = Decimal(text)
        except (InvalidOperation, ValueError):
            return None
        if not num.is_finite():
            return None
        return num
    return None


def _parse_nonneg_int(value: Any) -> int | None:
    if _is_int(value):
        return value if value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if _UINT_RE.fullmatch(text):
            return int(text)
    return None


def _frac_from_decimal(value: Decimal) -> Fraction:
    return Fraction(value)


def _dec_from_fraction(value: Fraction) -> Decimal:
    if value == 0:
        return Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 50
        return Decimal(value.numerator) / Decimal(value.denominator)


def _frac_str(value: Fraction) -> str:
    with localcontext() as ctx:
        ctx.prec = 50
        dec = _dec_from_fraction(value)
        return format(dec, "f")


def _sqrt_fraction(value: Fraction) -> Decimal:
    if value <= 0:
        return Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 50
        dec = Decimal(value.numerator) / Decimal(value.denominator)
        return dec.sqrt()


def _sqrt_str(value: Fraction) -> str:
    with localcontext() as ctx:
        ctx.prec = 50
        return format(_sqrt_fraction(value), "f")


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _canonical_rule_identity(rules: Any) -> Any:
    """Rule identity for cross-end equality; closed_pairs is per-end sample data."""
    if isinstance(rules, Mapping):
        out = {}
        for key in sorted(rules.keys(), key=str):
            if key == "closed_pairs":
                continue
            out[str(key)] = rules[key]
        try:
            return json.dumps(out, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except TypeError:
            return None
    if isinstance(rules, str):
        return rules if rules.strip() else None
    return None


# C4a errata #3 (owner e6128): frozen baseline rule identity, derived from
# METRIC_RULES after _canonical_rule_identity. Basis: w5_acceptance.py:294-295
# (string branch accepts non-empty strings, so exact METRIC_RULES_ID strings
# stay accepted; any other non-baseline identity is blocked as unfrozen).
_FROZEN_METRIC_RULES_IDENTITY = _canonical_rule_identity(METRIC_RULES)


def _validate_frozen(frozen: Any) -> tuple[list[str], dict[str, Any]]:
    reasons: list[str] = []
    info: dict[str, Any] = {}
    if not _is_mapping(frozen):
        return ["FROZEN_PARAM_MISSING:frozen"], info

    for field in REQUIRED_FROZEN_FIELDS:
        if field not in frozen:
            reasons.append(f"FROZEN_PARAM_MISSING:{field}")

    window_start = None
    window_end = None
    if "window" in frozen:
        window = frozen.get("window")
        if not _is_mapping(window):
            reasons.append("FROZEN_PARAM_MISMATCH:window")
        else:
            start = window.get("start")
            end = window.get("end")
            if not _is_iso_date(start) or not _is_iso_date(end) or start > end:
                reasons.append("FROZEN_PARAM_MISMATCH:window")
            else:
                window_start, window_end = start, end
    info["window_start"] = window_start
    info["window_end"] = window_end

    if "benchmark" in frozen and not _is_nonempty_str(frozen.get("benchmark")):
        reasons.append("FROZEN_PARAM_MISMATCH:benchmark")
    info["benchmark"] = frozen.get("benchmark") if _is_nonempty_str(frozen.get("benchmark")) else None

    if "initial_capital" in frozen:
        cap = _parse_decimal(frozen.get("initial_capital"))
        if cap is None:
            reasons.append("FROZEN_PARAM_MISMATCH:initial_capital")
        elif cap <= 0:
            reasons.append("INITIAL_CAPITAL_NON_POSITIVE")
        else:
            info["initial_capital"] = _frac_from_decimal(cap)
    if "currency" in frozen and not _is_nonempty_str(frozen.get("currency")):
        reasons.append("FROZEN_PARAM_MISMATCH:currency")
    if "adjustment" in frozen and not _is_nonempty_str(frozen.get("adjustment")):
        reasons.append("FROZEN_PARAM_MISMATCH:adjustment")

    if "fees" in frozen:
        fees = frozen.get("fees")
        if not _is_mapping(fees):
            reasons.append("FROZEN_PARAM_MISMATCH:fees")
        else:
            for key in REQUIRED_FEE_KEYS:
                if key not in fees:
                    reasons.append(f"FROZEN_PARAM_MISSING:fees.{key}")
                    continue
                num = _parse_decimal(fees.get(key))
                if num is None or num < 0:
                    reasons.append(f"FROZEN_PARAM_MISMATCH:fees.{key}")

    if "slippage" in frozen:
        slip = _parse_decimal(frozen.get("slippage"))
        if slip is None or slip < 0:
            reasons.append("FROZEN_PARAM_MISMATCH:slippage")
    if "match_mode" in frozen and not _is_nonempty_str(frozen.get("match_mode")):
        reasons.append("FROZEN_PARAM_MISMATCH:match_mode")
    if "data_snapshot_sha256" in frozen and not _is_hex64(frozen.get("data_snapshot_sha256")):
        reasons.append("FROZEN_PARAM_MISMATCH:data_snapshot_sha256")
    for field in ("local_version", "platform_version", "library"):
        if field in frozen and not _is_nonempty_str(frozen.get(field)):
            reasons.append(f"FROZEN_PARAM_MISMATCH:{field}")

    if "flows_adjusted" in frozen and frozen.get("flows_adjusted") is not True:
        reasons.append("FLOWS_ADJUSTED_NOT_TRUE")

    if "decision_precision" in frozen:
        prec = frozen.get("decision_precision")
        if not _is_int(prec) or prec < 0 or prec > 12:
            reasons.append("FROZEN_PARAM_MISMATCH:decision_precision")
        else:
            info["decision_precision"] = prec
    else:
        info["decision_precision"] = None

    if "adjustment_anchor" in frozen:
        anchor = frozen.get("adjustment_anchor")
        if not _is_mapping(anchor):
            reasons.append("FROZEN_PARAM_MISMATCH:adjustment_anchor")
        else:
            for sub in REQUIRED_ANCHOR_FIELDS:
                if sub not in anchor:
                    reasons.append(f"FROZEN_PARAM_MISSING:adjustment_anchor.{sub}")
                    continue
                val = anchor.get(sub)
                if sub == "mode":
                    if not _is_nonempty_str(val):
                        reasons.append("FROZEN_PARAM_MISMATCH:adjustment_anchor.mode")
                elif sub == "anchor_date":
                    if not _is_iso_date(val):
                        reasons.append("FROZEN_PARAM_MISMATCH:adjustment_anchor.anchor_date")
                elif sub == "factor_snapshot_sha256":
                    if not _is_hex64(val):
                        reasons.append(
                            "FROZEN_PARAM_MISMATCH:adjustment_anchor.factor_snapshot_sha256"
                        )
                elif sub == "per_code_anchor_verified":
                    if val is not True:
                        reasons.append(
                            "FROZEN_PARAM_MISMATCH:adjustment_anchor.per_code_anchor_verified"
                        )

    if "timezone" in frozen and not _is_nonempty_str(frozen.get("timezone")):
        reasons.append("FROZEN_PARAM_MISMATCH:timezone")
    for field in ("calendar_sha256", "code_mapping_sha256"):
        if field in frozen and not _is_hex64(frozen.get(field)):
            reasons.append(f"FROZEN_PARAM_MISMATCH:{field}")

    if "data_snapshot" in frozen:
        snap = frozen.get("data_snapshot")
        if not _is_mapping(snap):
            reasons.append("FROZEN_PARAM_MISMATCH:data_snapshot")
        else:
            for sub in REQUIRED_DATA_SNAPSHOT_FIELDS:
                if sub not in snap:
                    reasons.append(f"FROZEN_PARAM_MISSING:data_snapshot.{sub}")
                    continue
                val = snap.get(sub)
                if sub == "backup_id":
                    if not _is_nonempty_str(val):
                        reasons.append("FROZEN_PARAM_MISMATCH:data_snapshot.backup_id")
                elif sub == "wal_closed":
                    if val is not True:
                        reasons.append("FROZEN_PARAM_MISMATCH:data_snapshot.wal_closed")
                elif sub == "per_table_sha256":
                    if not _is_mapping(val) or len(val) == 0:
                        reasons.append("FROZEN_PARAM_MISMATCH:data_snapshot.per_table_sha256")
                    else:
                        bad = False
                        for tbl_key in val.keys():
                            if not _is_nonempty_str(tbl_key) or not _is_hex64(val.get(tbl_key)):
                                bad = True
                                break
                        if bad:
                            reasons.append(
                                "FROZEN_PARAM_MISMATCH:data_snapshot.per_table_sha256"
                            )

    if "qmt_environment" in frozen:
        env = frozen.get("qmt_environment")
        if not _is_mapping(env):
            reasons.append("FROZEN_PARAM_MISMATCH:qmt_environment")
        else:
            for key, expected in QMT_EXPECTED_FIELDS.items():
                if key not in env:
                    reasons.append(f"FROZEN_PARAM_MISSING:qmt_environment.{key}")
                    continue
                if env.get(key) != expected:
                    reasons.append(f"FROZEN_PARAM_MISMATCH:qmt_environment.{key}")
            has_pytz = "pytz" in env
            has_pytz_avail = "pytz_available" in env
            if not has_pytz and not has_pytz_avail:
                reasons.append("FROZEN_PARAM_MISSING:qmt_environment.pytz")
            else:
                if has_pytz and env.get("pytz") != "UNAVAILABLE":
                    reasons.append("FROZEN_PARAM_MISMATCH:qmt_environment.pytz")
                if has_pytz_avail and env.get("pytz_available") is not False:
                    reasons.append("FROZEN_PARAM_MISMATCH:qmt_environment.pytz_available")
            if "unknowns" not in env:
                reasons.append("FROZEN_PARAM_MISSING:qmt_environment.unknowns")
            else:
                unknowns = env.get("unknowns")
                if (
                    not isinstance(unknowns, list)
                    or len(unknowns) == 0
                    or any(not _is_nonempty_str(u) for u in unknowns)
                ):
                    reasons.append("FROZEN_PARAM_MISMATCH:qmt_environment.unknowns")
                else:
                    joined = " | ".join(unknowns)
                    for group in QMT_UNKNOWN_TOPIC_GROUPS:
                        if not all(tok in joined for tok in group):
                            reasons.append(
                                "FROZEN_PARAM_MISMATCH:qmt_environment.unknowns_topics"
                            )
                            break

    for field in OPTIONAL_HASH_FIELDS:
        if field in frozen and not _is_hex64(frozen.get(field)):
            reasons.append(f"FROZEN_PARAM_MISMATCH:{field}")

    return _dedupe(reasons), info


def _validate_dates(dates: Any, window_start: str | None, window_end: str | None) -> list[str]:
    reasons: list[str] = []
    if not isinstance(dates, list) or len(dates) == 0:
        return ["CALENDAR_INVALID"]
    prev = None
    for item in dates:
        if not _is_iso_date(item):
            reasons.append("CALENDAR_INVALID")
            continue
        if prev is not None and item <= prev:
            reasons.append("CALENDAR_INVALID")
        prev = item if prev is None or item > prev else prev
        if window_start and window_end and not (window_start <= item <= window_end):
            reasons.append("CALENDAR_INVALID")
    return _dedupe(reasons)


def _extract_daily(
    side: Any, dates: list[str], label: str
) -> tuple[list[str] | None, dict[str, Any], list[str]]:
    reasons: list[str] = []
    missing_dates: list[str] = []
    result: dict[str, Any] = {
        "equities": None,
        "raw_equities": {},
        "status": "UNKNOWN",
    }
    if not _is_mapping(side):
        return None, result, [f"END_MISSING:{label}"]
    daily = side.get("daily")
    if not isinstance(daily, list):
        return None, result, ["DAILY_MISSING"]
    row_dates: list[str] = []
    equities: list[Decimal] = []
    raw_equities: dict[str, str] = {}
    for idx, row in enumerate(daily):
        if not _is_mapping(row):
            reasons.append("CALENDAR_INVALID")
            continue
        d = row.get("date")
        if not _is_iso_date(d):
            reasons.append("CALENDAR_INVALID")
            continue
        row_dates.append(d)
        eq = _parse_decimal(row.get("equity"))
        if eq is None:
            reasons.append("CURVE_EQUITY_INVALID")
            continue
        equities.append(eq)
        raw_equities[d] = str(row.get("equity"))
    if len(set(row_dates)) != len(row_dates):
        reasons.append("CALENDAR_INVALID")
    if row_dates != sorted(row_dates):
        reasons.append("CALENDAR_INVALID")
    expected = list(dates)
    for d in expected:
        if d not in row_dates:
            missing_dates.append(d)
    if len(row_dates) != len(expected) or row_dates != expected:
        reasons.append("CALENDAR_INVALID" if not missing_dates else "CURVE_MISSING_DAY")
    if reasons or missing_dates:
        result["missing_dates"] = missing_dates
        extra = ["CALENDAR_INVALID"] if missing_dates else []
        return None, result, _dedupe(reasons + extra)
    result["equities"] = equities
    result["raw_equities"] = raw_equities
    result["status"] = "OK"
    return equities, result, []


def _evaluate_curve(
    local: Any,
    platform: Any,
    dates: list[str],
    frozen_info: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    out: dict[str, Any] = {
        "status": "UNKNOWN",
        "max_abs_pp": None,
        "rms_pp": None,
        "last_pp": None,
        "daily_pp": {},
        "excess_dates": [],
        "first_excess_date": None,
        "missing_dates": [],
        "reasons": [],
        "first_nonzero": None,
    }
    initial = frozen_info.get("initial_capital")
    if initial is None or initial <= 0:
        reasons.append("INITIAL_CAPITAL_NON_POSITIVE")
    local_daily = None
    platform_daily = None
    for side, label in ((local, "local"), (platform, "platform")):
        equities, detail, side_reasons = _extract_daily(side, dates, label)
        if equities is not None:
            equities = equities
        if side_reasons:
            reasons.extend(side_reasons)
        if detail.get("missing_dates"):
            out["missing_dates"].extend(detail["missing_dates"])
        if label == "local":
            local_daily = (equities, detail)
        else:
            platform_daily = (equities, detail)
    if reasons or not initial or initial <= 0 or not local_daily or not platform_daily:
        out["reasons"] = _dedupe(reasons)
        out["missing_dates"] = _dedupe(out["missing_dates"])
        return out
    if local_daily[0] is None or platform_daily[0] is None:
        out["reasons"] = _dedupe(reasons or ["CALENDAR_INVALID"])
        out["missing_dates"] = _dedupe(out["missing_dates"])
        return out
    local_eq: list[Decimal] = local_daily[0]  # type: ignore[assignment]
    platform_eq: list[Decimal] = platform_daily[0]  # type: ignore[assignment]
    daily_pp: dict[str, str] = {}
    diffs: list[Fraction] = []
    excess_dates: list[str] = []
    first_nonzero = None
    first_excess = None
    for idx, d in enumerate(dates):
        n_local = _frac_from_decimal(local_eq[idx]) / initial
        n_platform = _frac_from_decimal(platform_eq[idx]) / initial
        diff = Fraction(100) * (n_platform - n_local)
        diffs.append(diff)
        daily_pp[d] = _frac_str(diff)
        if abs(diff) > CURVE_MAX_ABS_PP:
            excess_dates.append(d)
            if first_excess is None:
                first_excess = d
        if diff != 0 and first_nonzero is None:
            first_nonzero = {
                "date": d,
                "local": local_daily[1].get("raw_equities", {}).get(d),
                "platform": platform_daily[1].get("raw_equities", {}).get(d),
                "local_nav": _frac_str(n_local),
                "platform_nav": _frac_str(n_platform),
                "d_pp": _frac_str(diff),
                "reason": "CURVE_DIFF_NONZERO",
            }
    max_abs = max(abs(x) for x in diffs)
    rms_sq = sum((x * x for x in diffs), Fraction(0)) / Fraction(len(diffs))
    rms = _sqrt_fraction(rms_sq)
    max_exceeded = max_abs > CURVE_MAX_ABS_PP
    rms_exceeded = rms_sq > (CURVE_RMS_PP * CURVE_RMS_PP)
    if max_exceeded:
        reasons.append("CURVE_MAX_ABS_EXCEEDED")
    if rms_exceeded:
        reasons.append("CURVE_RMS_EXCEEDED")
    out["max_abs_pp"] = _frac_str(max_abs)
    out["rms_pp"] = _sqrt_str(rms_sq)
    out["last_pp"] = daily_pp[dates[-1]]
    out["daily_pp"] = daily_pp
    out["excess_dates"] = excess_dates
    out["first_excess_date"] = first_excess
    out["reasons"] = _dedupe(reasons)
    out["first_nonzero"] = first_nonzero
    out["status"] = "EXCEEDS" if (max_exceeded or rms_exceeded) else "WITHIN"
    return out


def _normalize_decisions(
    side: Any,
    dates: list[str],
    decision_precision: int | None,
    label: str,
) -> tuple[list[list[tuple[str, Decimal]]] | None, dict[str, Any], list[str]]:
    reasons: list[str] = []
    details: list[str] = []
    if not _is_mapping(side):
        return None, {"evidence": "missing", "invalid_days": {}}, [f"END_MISSING:{label}"]
    decisions = side.get("decisions")
    evidence = side.get("evidence")
    if isinstance(decisions, Mapping):
        if "evidence" in decisions:
            evidence = decisions.get("evidence")
        records = decisions.get("records")
    else:
        records = decisions
    if evidence != "explicit" or not isinstance(records, list) or len(records) != len(dates):
        return (
            None,
            {"evidence": "missing", "invalid_days": {}},
            ["SELECTION_EVIDENCE_MISSING"],
        )
    parsed: list[list[tuple[str, Decimal]]] = []
    invalid_days: dict[str, str] = {}
    for idx, d in enumerate(dates):
        day = records[idx]
        day_evidence = "explicit"
        if isinstance(day, Mapping):
            day_evidence = day.get("evidence")
            day_records = day.get("records")
        else:
            day_records = day
        if day_evidence != "explicit" or not isinstance(day_records, (list, tuple)):
            reasons.append("SELECTION_EVIDENCE_MISSING")
            invalid_days[d] = "SELECTION_EVIDENCE_MISSING"
            parsed.append([])
            continue
        codes_seen: set[str] = set()
        day_out: list[tuple[str, Decimal]] = []
        day_ok = True
        for rec_idx, rec in enumerate(day_records):
            if not isinstance(rec, (list, tuple)) or len(rec) != 2:
                reasons.append("INVALID_DECISION_RECORD")
                details.append(f"{d}[{rec_idx}]")
                day_ok = False
                continue
            code_raw, weight_raw = rec[0], rec[1]
            if not isinstance(code_raw, str) or not code_raw.strip():
                reasons.append("INVALID_CODE")
                details.append(f"{d}[{rec_idx}].code")
                day_ok = False
                continue
            code = code_raw.strip()
            if code in codes_seen:
                reasons.append("DUPLICATE_CODE")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            codes_seen.add(code)
            if decision_precision is None:
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            if not isinstance(weight_raw, str):
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            wtxt = weight_raw.strip()
            if not _DEC_RE.fullmatch(wtxt):
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            if "." in wtxt:
                frac_digits = len(wtxt.split(".", 1)[1])
            else:
                frac_digits = 0
            if frac_digits != decision_precision:
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            try:
                wdec = Decimal(wtxt)
            except (InvalidOperation, ValueError):
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            if not wdec.is_finite():
                reasons.append("PRECISION_UNKNOWN")
                details.append(f"{d}:{code}")
                day_ok = False
                continue
            day_out.append((code, wdec))
        if not day_ok:
            invalid_days[d] = reasons[-1] if reasons else "INVALID_DECISION_RECORD"
        parsed.append(day_out)
    if reasons:
        return parsed, {"evidence": "explicit", "invalid_days": invalid_days}, _dedupe(reasons)
    return parsed, {"evidence": "explicit", "invalid_days": invalid_days}, []


def _normalize_logic_trace(side: Any, dates: list[str]) -> tuple[list[str] | None, bool]:
    if not _is_mapping(side) or "logic_trace" not in side or side.get("logic_trace") is None:
        return None, False
    trace = side.get("logic_trace")
    if not isinstance(trace, list) or len(trace) != len(dates):
        return None, True
    if any(not isinstance(x, str) for x in trace):
        return None, True
    return list(trace), True


def _evaluate_logic(
    local: Any,
    platform: Any,
    dates: list[str],
    frozen_info: dict[str, Any],
) -> dict[str, Any]:
    precision = frozen_info.get("decision_precision")
    local_days, local_meta, local_reasons = _normalize_decisions(
        local, dates, precision, "local"
    )
    platform_days, platform_meta, platform_reasons = _normalize_decisions(
        platform, dates, precision, "platform"
    )
    reasons: list[str] = []
    reasons.extend(local_reasons)
    reasons.extend(platform_reasons)
    out: dict[str, Any] = {
        "status": "UNKNOWN",
        "max_symmetric_difference": 0,
        "order_error_dates": [],
        "weight_diff_dates": [],
        "different_dates": [],
        "first_date": None,
        "per_day": [],
        "evidence": {
            "local": local_meta.get("evidence"),
            "platform": platform_meta.get("evidence"),
        },
        "reasons": [],
        "trace_diff_dates": [],
    }
    if local_days is None or platform_days is None:
        out["reasons"] = _dedupe(reasons or ["SELECTION_EVIDENCE_MISSING"])
        return out

    local_invalid = local_meta.get("invalid_days", {})
    platform_invalid = platform_meta.get("invalid_days", {})
    max_symdiff = 0
    order_error_dates: list[str] = []
    weight_diff_dates: list[str] = []
    different_dates: list[str] = []
    per_day: list[dict[str, Any]] = []
    first_different = None

    for idx, d in enumerate(dates):
        lrecs = local_days[idx]
        precs = platform_days[idx]
        lcodes = [c for c, _ in lrecs]
        pcodes = [c for c, _ in precs]
        lw = {c: w for c, w in lrecs}
        pw = {c: w for c, w in precs}
        day_status = "WITHIN"
        symdiff = 0
        order_error = False
        weight_diff = False
        if d in local_invalid or d in platform_invalid:
            day_status = "UNKNOWN"
        else:
            lset = set(lcodes)
            pset = set(pcodes)
            symdiff = len(lset ^ pset)
            if symdiff > 0:
                day_status = "EXCEEDS"
                different_dates.append(d)
            else:
                if lcodes != pcodes:
                    order_error = True
                    order_error_dates.append(d)
                    day_status = "EXCEEDS"
                    different_dates.append(d)
                for code in lcodes:
                    if lw[code] != pw[code]:
                        weight_diff = True
                        break
                if weight_diff:
                    weight_diff_dates.append(d)
                    day_status = "EXCEEDS"
                    if d not in different_dates:
                        different_dates.append(d)
            if symdiff > max_symdiff:
                max_symdiff = symdiff
        if day_status != "WITHIN" and first_different is None:
            first_different = {
                "date": d,
                "local": [list(x) for x in [[c, format(w, "f")] for c, w in lrecs]],
                "platform": [list(x) for x in [[c, format(w, "f")] for c, w in precs]],
                "reason": (
                    "SELECTION_SYMMETRIC_DIFF"
                    if symdiff > 0
                    else "SELECTION_ORDER_ERROR"
                    if order_error
                    else "WEIGHT_MISMATCH"
                    if weight_diff
                    else "SELECTION_EVIDENCE_MISSING"
                ),
            }
        per_day.append(
            {
                "date": d,
                "local_codes": lcodes,
                "platform_codes": pcodes,
                "symmetric_difference": symdiff,
                "order_error": order_error,
                "weight_diff": weight_diff,
                "status": day_status,
            }
        )

    trace_diff_dates: list[str] = []
    l_trace, l_has = _normalize_logic_trace(local, dates)
    p_trace, p_has = _normalize_logic_trace(platform, dates)
    if l_has and l_trace is None:
        reasons.append("LOGIC_TRACE_INVALID")
    if p_has and p_trace is None:
        reasons.append("LOGIC_TRACE_INVALID")
    if l_trace is not None and p_trace is not None:
        for d, a, b in zip(dates, l_trace, p_trace):
            if a != b:
                trace_diff_dates.append(d)

    if max_symdiff > 0:
        reasons.append("SELECTION_SYMMETRIC_DIFF")
    if order_error_dates:
        reasons.append("SELECTION_ORDER_ERROR")
    if weight_diff_dates:
        reasons.append("WEIGHT_MISMATCH")
    if trace_diff_dates:
        reasons.append("LOGIC_TRACE_DIFF")

    if max_symdiff > 0 or order_error_dates or weight_diff_dates or trace_diff_dates:
        status = "EXCEEDS"
    elif reasons:
        status = "UNKNOWN"
    else:
        status = "WITHIN"

    out.update(
        {
            "status": status,
            "max_symmetric_difference": max_symdiff,
            "order_error_dates": order_error_dates,
            "weight_diff_dates": weight_diff_dates,
            "different_dates": different_dates,
            "first_date": first_different["date"] if first_different else None,
            "per_day": per_day,
            "reasons": _dedupe(reasons),
            "trace_diff_dates": trace_diff_dates,
            "first_difference": first_different,
        }
    )
    return out


def _evaluate_metrics(
    local: Any,
    platform: Any,
    frozen_info: dict[str, Any],
    benchmark_ok: bool,
) -> dict[str, Any]:
    reasons: list[str] = []
    lmap = local.get("metrics") if _is_mapping(local) else None
    pmap = platform.get("metrics") if _is_mapping(platform) else None
    lrules = local.get("metric_rules") if _is_mapping(local) else None
    prules = platform.get("metric_rules") if _is_mapping(platform) else None
    l_identity = _canonical_rule_identity(lrules)
    p_identity = _canonical_rule_identity(prules)
    _allowed_frozen_identities = (_FROZEN_METRIC_RULES_IDENTITY, METRIC_RULES_ID)
    rules_ok = (
        l_identity is not None
        and p_identity is not None
        and l_identity == p_identity
        and l_identity in _allowed_frozen_identities
    )
    if not rules_ok:
        reasons.append("METRIC_RULE_UNFROZEN")
    if not benchmark_ok:
        reasons.append("BENCHMARK_MISMATCH")

    def _display_precision(side: Any) -> int | None:
        if not _is_mapping(side):
            return None
        val = side.get("metrics_display_precision", side.get("display_precision"))
        if _is_int(val):
            return val
        return None

    l_dp = _display_precision(local)
    p_dp = _display_precision(platform)

    def _closed_pairs(side: Any, rules: Any) -> int | None:
        if _is_mapping(side) and "closed_pairs" in side:
            val = side.get("closed_pairs")
            return val if _is_int(val) else None
        if _is_mapping(rules) and "closed_pairs" in rules:
            val = rules.get("closed_pairs")
            return val if _is_int(val) else None
        return None

    l_pairs = _closed_pairs(local, lrules)
    p_pairs = _closed_pairs(platform, prules)

    per_key: dict[str, dict[str, Any]] = {}
    vols: dict[str, Decimal | None] = {}
    for key in ("annual_volatility_pp",):
        for tag, m in (("local", lmap), ("platform", pmap)):
            val = None
            if _is_mapping(m) and key in m:
                raw = m.get(key)
                if isinstance(raw, str) and raw.strip().endswith("%"):
                    val = None
                else:
                    val = _parse_decimal(raw)
            vols[tag] = val

    for key in METRIC_KEYS:
        item: dict[str, Any] = {
            "local": None,
            "platform": None,
            "delta": None,
            "limit": "0" if key == "trades" else "0.01",
            "status": "UNKNOWN",
            "reason": None,
        }
        lraw = lmap.get(key) if _is_mapping(lmap) else None
        praw = pmap.get(key) if _is_mapping(pmap) else None
        if _is_mapping(lmap):
            item["local"] = lraw if isinstance(lraw, (str, int)) and not isinstance(lraw, bool) else None
        if _is_mapping(pmap):
            item["platform"] = praw if isinstance(praw, (str, int)) and not isinstance(praw, bool) else None
        if not _is_mapping(lmap) or not _is_mapping(pmap):
            item["reason"] = "METRIC_MISSING"
            per_key[key] = item
            reasons.append("METRIC_MISSING")
            continue
        if key not in lmap or key not in pmap:
            item["reason"] = "METRIC_MISSING"
            per_key[key] = item
            reasons.append("METRIC_MISSING")
            continue

        if key == "trades":
            lnum = _parse_nonneg_int(lraw)
            pnum = _parse_nonneg_int(praw)
            if lnum is None or pnum is None:
                item["reason"] = "NON_FINITE"
                per_key[key] = item
                reasons.append("NON_FINITE")
                continue
            delta = pnum - lnum
            item["delta"] = str(delta)
            if not rules_ok:
                item["reason"] = "METRIC_RULE_UNFROZEN"
            elif delta != 0:
                item["status"] = "EXCEEDS"
                item["reason"] = "TRADES_COUNT_DIFF"
                reasons.append("TRADES_COUNT_DIFF")
            else:
                item["status"] = "WITHIN"
            per_key[key] = item
            continue

        # percentage / sharpe keys
        l_display = isinstance(lraw, str) and lraw.strip().endswith("%")
        p_display = isinstance(praw, str) and praw.strip().endswith("%")
        l_missing_precision = key in PCT_METRIC_KEYS and l_dp is not None and l_dp < 3
        p_missing_precision = key in PCT_METRIC_KEYS and p_dp is not None and p_dp < 3
        if l_display or p_display:
            lnum = None
            pnum = None
            if l_display:
                with localcontext() as ctx:
                    ctx.prec = 50
                    try:
                        lnum = Fraction(Decimal(lraw.strip()[:-1]))
                    except (InvalidOperation, ValueError):
                        lnum = None
            if p_display:
                with localcontext() as ctx:
                    ctx.prec = 50
                    try:
                        pnum = Fraction(Decimal(praw.strip()[:-1]))
                    except (InvalidOperation, ValueError):
                        pnum = None
            item["status"] = "UNKNOWN"
            item["reason"] = "PERCENT_DISPLAY_ONLY"
            item["interval_pp"] = ["-0.01", "0.01"]
            if lnum is not None and pnum is not None:
                item["display_delta_pp"] = _frac_str(pnum - lnum)
            per_key[key] = item
            reasons.append("PERCENT_DISPLAY_ONLY")
            continue
        if l_missing_precision or p_missing_precision:
            lnum = _parse_decimal(lraw)
            pnum = _parse_decimal(praw)
            item["status"] = "UNKNOWN"
            item["reason"] = "MISSING_PRECISION"
            item["interval_pp"] = ["-0.01", "0.01"]
            if lnum is not None and pnum is not None:
                item["display_delta_pp"] = _frac_str(
                    _frac_from_decimal(pnum) - _frac_from_decimal(lnum)
                )
            per_key[key] = item
            reasons.append("MISSING_PRECISION")
            continue

        lnum = _parse_decimal(lraw)
        pnum = _parse_decimal(praw)
        if lnum is None or pnum is None:
            item["reason"] = "NON_FINITE"
            per_key[key] = item
            reasons.append("NON_FINITE")
            continue
        delta = _frac_from_decimal(pnum) - _frac_from_decimal(lnum)
        item["delta"] = _frac_str(delta)
        if not rules_ok:
            item["status"] = "UNKNOWN"
            item["reason"] = "METRIC_RULE_UNFROZEN"
            per_key[key] = item
            continue
        if key == "excess_return_pp" and not benchmark_ok:
            item["status"] = "UNKNOWN"
            item["reason"] = "BENCHMARK_MISMATCH"
            per_key[key] = item
            continue
        if key == "sharpe":
            lvol = vols.get("local")
            pvol = vols.get("platform")
            if lvol is None or pvol is None:
                item["status"] = "UNKNOWN"
                item["reason"] = "ZERO_VARIANCE"
                per_key[key] = item
                reasons.append("ZERO_VARIANCE")
                continue
            if lvol <= 0 or pvol <= 0:
                item["status"] = "UNKNOWN"
                item["reason"] = "ZERO_VARIANCE"
                per_key[key] = item
                reasons.append("ZERO_VARIANCE")
                continue
            if abs(delta) > SHARPE_ABS:
                item["status"] = "EXCEEDS"
                item["reason"] = "METRIC_LIMIT_EXCEEDED"
                reasons.append("METRIC_LIMIT_EXCEEDED:sharpe")
            else:
                item["status"] = "WITHIN"
            per_key[key] = item
            continue
        if key == "win_rate_pp":
            if l_pairs is None or p_pairs is None or l_pairs <= 0 or p_pairs <= 0:
                item["status"] = "UNKNOWN"
                item["reason"] = "NO_SAMPLES"
                per_key[key] = item
                reasons.append("NO_SAMPLES")
                continue
        if abs(delta) > METRIC_PCT_ABS_PP:
            item["status"] = "EXCEEDS"
            item["reason"] = "METRIC_LIMIT_EXCEEDED"
            reasons.append(f"METRIC_LIMIT_EXCEEDED:{key}")
        else:
            item["status"] = "WITHIN"
        per_key[key] = item

    statuses = [per_key[k]["status"] for k in METRIC_KEYS]
    if "EXCEEDS" in statuses:
        status = "EXCEEDS"
    elif "UNKNOWN" in statuses:
        status = "UNKNOWN"
    else:
        status = "WITHIN"
    return {
        "status": status,
        "per_key": per_key,
        "items": per_key,
        "reasons": _dedupe(reasons),
        "rules_frozen": rules_ok,
        "local_closed_pairs": l_pairs,
        "platform_closed_pairs": p_pairs,
    }


def _first_metric_divergence(metrics: dict[str, Any]) -> dict[str, Any] | None:
    per_key = metrics.get("per_key", {})
    for key in METRIC_KEYS:
        item = per_key.get(key)
        if item and item.get("status") != "WITHIN":
            return {
                "dimension": "metrics",
                "date": None,
                "metric": key,
                "local": item.get("local"),
                "platform": item.get("platform"),
                "delta": item.get("delta"),
                "reason": item.get("reason"),
            }
    return None


def evaluate_w5(case: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate a W5 reconciliation case; deterministic and fail-closed."""
    if not _is_mapping(case):
        case = {}
    schema_ok = case.get("schema_version") == CASE_SCHEMA_VERSION
    formal_value = case.get("formal")
    formal_effective = formal_value is True
    strategy_id = case.get("strategy_id") if isinstance(case.get("strategy_id"), str) else ""
    frozen_reasons, frozen_info = _validate_frozen(case.get("frozen"))
    dates_raw = case.get("dates")
    calendar_reasons = _validate_dates(
        dates_raw, frozen_info.get("window_start"), frozen_info.get("window_end")
    )
    dates: list[str] = []
    if isinstance(dates_raw, list) and all(_is_iso_date(x) for x in dates_raw):
        dates = list(dates_raw)

    local = case.get("local")
    platform = case.get("platform")
    precheck_reasons: list[str] = []
    if not schema_ok:
        precheck_reasons.append("SCHEMA_VERSION_UNKNOWN")
    if not formal_effective:
        precheck_reasons.append("FORMAL_NOT_TRUE")
    precheck_reasons.extend(frozen_reasons)
    precheck_reasons.extend(calendar_reasons)
    if not _is_mapping(local):
        precheck_reasons.append("END_MISSING:local")
    if not _is_mapping(platform):
        precheck_reasons.append("END_MISSING:platform")
    benchmark = frozen_info.get("benchmark")
    benchmark_ok = True
    if benchmark is None:
        benchmark_ok = False
    else:
        for side in (local, platform):
            if not _is_mapping(side):
                benchmark_ok = False
                continue
            side_bench = side.get("benchmark")
            if side_bench != benchmark:
                benchmark_ok = False
    if not benchmark_ok:
        precheck_reasons.append("BENCHMARK_MISMATCH")
    precheck_reasons = _dedupe(precheck_reasons)

    curve = _evaluate_curve(local, platform, dates, frozen_info)
    logic = _evaluate_logic(local, platform, dates, frozen_info)
    metrics = _evaluate_metrics(local, platform, frozen_info, benchmark_ok)

    if not formal_effective:
        verdict = "DEGRADED"
    elif precheck_reasons:
        verdict = "UNKNOWN"
    else:
        statuses = [logic["status"], curve["status"], metrics["status"]]
        if "EXCEEDS" in statuses:
            verdict = "FAIL"
        elif "UNKNOWN" in statuses:
            verdict = "UNKNOWN"
        else:
            verdict = "PASS"

    blocking: list[str] = []
    blocking.extend(precheck_reasons)
    for dim_name, dim in (("logic", logic), ("curve", curve), ("metrics", metrics)):
        if dim.get("status") != "WITHIN":
            for r in dim.get("reasons", []):
                blocking.append(r)
    blocking = _dedupe(blocking)
    if verdict == "PASS":
        blocking = []

    first_divergence = None
    if precheck_reasons:
        first_divergence = {
            "dimension": "validity",
            "date": None,
            "local": None,
            "platform": None,
            "reason": precheck_reasons[0],
        }
    elif logic.get("status") != "WITHIN":
        if logic.get("first_difference"):
            fd = logic["first_difference"]
            first_divergence = {
                "dimension": "logic",
                "date": fd.get("date"),
                "local": fd.get("local"),
                "platform": fd.get("platform"),
                "reason": fd.get("reason"),
            }
        else:
            first_divergence = {
                "dimension": "logic",
                "date": None,
                "local": None,
                "platform": None,
                "reason": (logic.get("reasons") or ["SELECTION_EVIDENCE_MISSING"])[0],
            }
    elif curve.get("status") != "WITHIN":
        if curve.get("first_nonzero"):
            fn = curve["first_nonzero"]
            first_divergence = {
                "dimension": "curve",
                "date": fn.get("date"),
                "local": fn.get("local"),
                "platform": fn.get("platform"),
                "local_nav": fn.get("local_nav"),
                "platform_nav": fn.get("platform_nav"),
                "d_pp": fn.get("d_pp"),
                "reason": (curve.get("reasons") or ["CURVE_DIFF_NONZERO"])[0],
            }
        else:
            first_divergence = {
                "dimension": "curve",
                "date": None,
                "local": None,
                "platform": None,
                "reason": (curve.get("reasons") or ["CALENDAR_INVALID"])[0],
            }
    elif metrics.get("status") != "WITHIN":
        first_divergence = _first_metric_divergence(metrics)

    binding_local = _is_mapping(local) and local.get("input_binding_verified") is True
    binding_platform = _is_mapping(platform) and platform.get("input_binding_verified") is True
    validity = {
        "precheck_passed": len(precheck_reasons) == 0,
        "schema_version_ok": schema_ok,
        "formal_ok": formal_effective,
        "frozen_ok": len(frozen_reasons) == 0,
        "calendar_ok": len(calendar_reasons) == 0,
        "binding": "VERIFIED" if (binding_local and binding_platform) else "DECLARED",
        "reasons": precheck_reasons,
        "blocking_reasons": precheck_reasons,
        "frozen_missing": [r for r in frozen_reasons if r.startswith("FROZEN_PARAM_MISSING:")],
        "frozen_mismatch": [r for r in frozen_reasons if r.startswith("FROZEN_PARAM_MISMATCH:")] + [
            r for r in frozen_reasons if r in ("INITIAL_CAPITAL_NON_POSITIVE", "FLOWS_ADJUSTED_NOT_TRUE")
        ],
        "calendar_reasons": calendar_reasons,
    }

    exit_code = verdict_to_exit_code(verdict)
    result: dict[str, Any] = {
        "schema_version": CASE_SCHEMA_VERSION,
        "strategy_id": strategy_id,
        "formal": formal_effective,
        "diagnostic_only": not formal_effective,
        "verdict": verdict,
        "exit_code": exit_code,
        "formal_w5": verdict == "PASS",
        "thresholds_version": THRESHOLDS_VERSION,
        "direction": DIRECTION,
        "evaluator_version": EVALUATOR_VERSION,
        "blocking_reasons": blocking,
        "first_divergence": first_divergence,
        "validity": validity,
        "dimensions": {"logic": logic, "curve": curve, "metrics": metrics},
        "logic": logic,
        "curve": curve,
        "metrics": metrics,
    }
    return result


__all__ = [
    "evaluate_w5",
    "verdict_to_exit_code",
    "CASE_SCHEMA_VERSION",
    "EVALUATOR_VERSION",
    "THRESHOLDS_VERSION",
    "DIRECTION",
    "CURVE_MAX_ABS_PP",
    "CURVE_RMS_PP",
    "METRIC_PCT_ABS_PP",
    "SHARPE_ABS",
    "TRADES_DIFF",
    "METRIC_KEYS",
    "METRIC_RULES",
    "REQUIRED_FROZEN_FIELDS",
    "REQUIRED_FEE_KEYS",
    "REQUIRED_ANCHOR_FIELDS",
    "REQUIRED_DATA_SNAPSHOT_FIELDS",
    "QMT_EXPECTED_FIELDS",
    "QMT_UNKNOWN_TOPIC_GROUPS",
]
