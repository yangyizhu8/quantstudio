# -*- coding: utf-8 -*-
"""Shared independent expected values and pure-Python fixture helpers.

All synthetic outputs/results in this package carry the mandatory labels:
``P0_SYNTHETIC_SMOKE`` and ``仅作工程冒烟，绝不替代正式 W5 三标杆验收``.
"""
from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

P0_LABEL = "P0_SYNTHETIC_SMOKE"
P0_CAVEAT = "仅作工程冒烟，绝不替代正式 W5 三标杆验收"
DISALLOWED_FORMAL_CLAIMS = ("正式 W5 通过", "阶段 1A 收敛")

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"

EXPECTED_SPEC_IDS = (
    "SPEC-CONV-RECON-001",
    "SPEC-CONV-EDGE-001",
    "SPEC-CONV-FIXTURE-001",
    "SPEC-CONV-DRIFT-001",
)

EXPECTED_AC_IDS = (
    "AC-CONV-RECON-01",
    "AC-CONV-RECON-02",
    "AC-CONV-RECON-03",
    "AC-CONV-RECON-04",
    "AC-CONV-EDGE-01",
    "AC-CONV-EDGE-02",
    "AC-CONV-EDGE-03",
    "AC-CONV-EDGE-04",
    "AC-CONV-EDGE-05",
    "AC-CONV-EDGE-06",
    "AC-CONV-FIXTURE-01",
    "AC-CONV-FIXTURE-02",
    "AC-CONV-FIXTURE-03",
    "AC-CONV-FIXTURE-04",
    "AC-CONV-DRIFT-01",
    "AC-CONV-DRIFT-02",
    "AC-CONV-DRIFT-03",
    "AC-CONV-DRIFT-04",
)

EXPECTED_17_FIELDS = (
    "artifact_id",
    "ptrade_backtest_path",
    "ptrade_backtest_sha256",
    "alignment_report_path",
    "alignment_verdict",
    "spec_ref",
    "source_commit_sha",
    "alignment_basis",
    "equiv_report_path",
    "equiv_report_sha256",
    "contract_table_sha256",
    "transform_policy",
    "source_strategy_sha256",
    "db_path_requested",
    "db_path_used",
    "producer_commit",
    "created_at",
)

EXPECTED_VERDICTS = ("PASS", "DEGRADED", "FAIL", "UNKNOWN")
EXPECTED_BLOCKED_VERDICTS = ("FAIL", "UNKNOWN")

EXPECTED_WARN_RULES = (
    "QMT-POS-FIELD-UNIMPL",
    "QMT-FEE-COMMISSION-TRI",
    "QMT-FEE-STAMP-BUY",
    "QMT-FEE-TRANSFER-ALIAS",
    "QMT-DAT-NULL-TRIPLE",
    "QMT-CODE-FORM-MASK",
    "QMT-FEE-STAMP-PERIOD",
    "QMT-LIMIT-BOARD-FIDELITY",
)

RECON_METRIC_KEYS = (
    "total_return_pp",
    "excess_return_pp",
    "max_drawdown_pp",
    "annual_return_pp",
    "annual_volatility_pp",
    "sharpe",
    "win_rate_pp",
    "trades",
)

RECON_TRADE_FIELDS = (
    "time",
    "code",
    "direction",
    "price",
    "qty",
    "fee",
    "status",
    "fill_price",
)


def repo_path(*parts: str) -> Path:
    return REPO_ROOT.joinpath(*parts)


def read_repo_text(rel: str) -> str:
    return repo_path(rel).read_text(encoding="utf-8")


def read_repo_line(rel: str, lineno: int) -> str:
    lines = read_repo_text(rel).splitlines()
    if lineno < 1 or lineno > len(lines):
        raise AssertionError(f"line {lineno} out of range for {rel} ({len(lines)} lines)")
    return lines[lineno - 1]


def assert_line_contains(rel: str, lineno: int, needle: str) -> str:
    line = read_repo_line(rel, lineno)
    assert needle in line, f"{rel}:{lineno} must contain {needle!r}, got: {line!r}"
    return line


def load_fixture(name: str) -> dict[str, Any]:
    path = FIXTURES / name
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def assert_synthetic_smoke(payload: dict[str, Any]) -> dict[str, Any]:
    """Mandatory P0 synthetic label/caveat and no formal-W5-pass claim."""
    assert isinstance(payload, dict)
    assert payload.get("label") == P0_LABEL, "missing mandatory label P0_SYNTHETIC_SMOKE"
    assert payload.get("caveat") == P0_CAVEAT, "missing mandatory engineering-smoke caveat"
    assert payload.get("formal_w5_pass") is False
    blob = json.dumps(payload, ensure_ascii=False)
    for forbidden in DISALLOWED_FORMAL_CLAIMS:
        assert forbidden not in blob, f"formal claim {forbidden!r} is forbidden in P0 output"
    return payload


def require_synthetic_label(payload: dict[str, Any]) -> dict[str, Any]:
    """Enforcement helper used by assertions; raises on missing/weakened labels."""
    try:
        assert_synthetic_smoke(payload)
    except AssertionError as exc:
        raise ValueError(f"P0 synthetic output label enforcement failed: {exc}") from exc
    return payload


def make_synthetic_result(**fields: Any) -> dict[str, Any]:
    result = {
        "label": P0_LABEL,
        "caveat": P0_CAVEAT,
        "formal_w5_pass": False,
        "scope": "工程冒烟",
    }
    result.update(fields)
    return require_synthetic_label(result)


def _apply_mutations(case: dict[str, Any], mutations: list[dict[str, Any]]) -> dict[str, Any]:
    for mut in mutations:
        op = mut.get("op", "set")
        side = mut.get("side")
        target = case if side is None else case[side]
        path = list(mut.get("path", []))
        if op == "copy_index":
            lst = target
            for key in path:
                lst = lst[key]
            lst[mut["to"]] = copy.deepcopy(lst[mut["from"]])
            continue
        parent = target
        for key in path[:-1]:
            parent = parent[key]
        last = path[-1]
        if op == "set":
            parent[last] = copy.deepcopy(mut["value"])
        elif op == "pop":
            if isinstance(parent, list):
                parent.pop(int(last))
            else:
                parent.pop(last)
        else:
            raise ValueError(f"unknown mutation op {op!r}")
    return case


def feature_version_parse(code: str, version: tuple[int, int]) -> tuple[bool, str]:
    """Independent Python grammar oracle (no production code involved)."""
    try:
        ast.parse(code, feature_version=version)
        return True, ""
    except SyntaxError as exc:
        return False, str(exc)


def raw_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lf_normalized_sha(path: Path) -> str:
    raw = Path(path).read_bytes()
    norm = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(norm).hexdigest()


def finite_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        num = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return num if num.is_finite() else None


def _validate_selection(group: dict[str, Any]) -> tuple[list[str], list[str], str]:
    codes: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    rows = group.get("selection")
    if not isinstance(rows, list) or not rows:
        return ["selection"], [], "UNKNOWN"
    seen_dates: set[str] = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            missing.append(f"selection[{i}]")
            continue
        date = row.get("date")
        if not isinstance(date, str) or not date:
            missing.append(f"selection[{i}].date")
            continue
        if date in seen_dates:
            codes.append("duplicate_key")
            missing.append(f"selection[{i}].date")
        seen_dates.add(date)
        decisions = row.get("decisions")
        if not isinstance(decisions, list) or not decisions:
            missing.append(f"selection[{i}].decisions")
            continue
        seen_codes: set[str] = set()
        for j, rec in enumerate(decisions):
            if not isinstance(rec, dict):
                missing.append(f"selection[{i}].decisions[{j}]")
                continue
            code = rec.get("code")
            if not isinstance(code, str) or not code.strip():
                missing.append(f"selection[{i}].decisions[{j}].code")
            elif code in seen_codes:
                codes.append("duplicate_key")
                missing.append(f"selection[{i}].decisions[{j}].code")
            else:
                seen_codes.add(code)
            weight = finite_decimal(rec.get("weight"))
            if weight is None:
                codes.append("non_finite")
                missing.append(f"selection[{i}].decisions[{j}].weight")
    counterpart = group.get("counterpart_selection")
    if not isinstance(counterpart, list) or not counterpart:
        missing.append("counterpart_selection")
    elif not missing:
        if len(rows) != len(counterpart):
            codes.append("selection_symmetric_diff")
            reasons.append("selection date count differs")
            return codes, missing, "FAIL"
        for left, right in zip(rows, counterpart):
            if left.get("date") != right.get("date"):
                codes.append("selection_symmetric_diff")
                reasons.append("selection date mismatch")
                return codes, missing, "FAIL"
            ldec = left.get("decisions") or []
            rdec = right.get("decisions") or []
            if len(ldec) != len(rdec):
                codes.append("selection_symmetric_diff")
                reasons.append("decision count mismatch")
                continue
            lcodes = [r.get("code") for r in ldec]
            rcodes = [r.get("code") for r in rdec]
            if set(lcodes) != set(rcodes):
                codes.append("selection_symmetric_diff")
                reasons.append("code set symmetric difference")
            elif lcodes != rcodes:
                codes.append("selection_order_diff")
                reasons.append("same code set but order differs")
            for a, b in zip(ldec, rdec):
                if a.get("code") == b.get("code"):
                    wa = finite_decimal(a.get("weight"))
                    wb = finite_decimal(b.get("weight"))
                    if wa is None or wb is None or wa != wb:
                        codes.append("selection_weight_diff")
                        reasons.append("weight differs")
    if missing:
        return codes, missing, "UNKNOWN"
    return codes, missing, ("FAIL" if reasons else "WITHIN")


def _validate_trades(group: dict[str, Any]) -> tuple[list[str], list[str], str]:
    codes: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    trades = group.get("trades")
    if not isinstance(trades, list) or not trades:
        return codes, ["trades"], "UNKNOWN"
    for i, trade in enumerate(trades):
        if not isinstance(trade, dict):
            missing.append(f"trades[{i}]")
            continue
        for field in RECON_TRADE_FIELDS:
            if field not in trade or trade[field] is None or (
                isinstance(trade[field], str) and not trade[field].strip()
            ):
                missing.append(f"trades[{i}].{field}")
        if any(x.startswith(f"trades[{i}].") for x in missing):
            codes.append("missing_field")
        if any(x.startswith(f"trades[{i}].fill_price") for x in missing):
            codes.append("missing_fill_price")
            reasons.append("per-trade fill_price missing; UNKNOWN/FAIL must block")
        for field in ("price", "fee", "fill_price"):
            val = trade.get(field)
            if val is None or (isinstance(val, str) and not val.strip()):
                continue
            if field == "fill_price":
                # The fixture uses null/empty to mean missing; explicit 0 would
                # be a fabricated zero and must not be accepted as evidence.
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val == 0:
                    codes.append("missing_fill_price")
                    reasons.append("fill_price zero is not evidence")
                    missing.append(f"trades[{i}].fill_price")
                    continue
            if finite_decimal(val) is None:
                codes.append("non_finite")
                missing.append(f"trades[{i}].{field}")
            elif field == "fill_price" and finite_decimal(val) <= 0:
                codes.append("missing_fill_price")
                missing.append(f"trades[{i}].fill_price")
        qty = trade.get("qty")
        if qty is not None and not (isinstance(qty, int) and not isinstance(qty, bool) and qty > 0):
            qnum = finite_decimal(qty)
            if qnum is None or qnum <= 0:
                codes.append("invalid_qty")
                reasons.append("qty must be positive")
            elif qnum != qnum.to_integral_value():
                codes.append("invalid_qty")
                reasons.append("qty must be integral shares")
        direction = trade.get("direction")
        if direction not in (None, "", "buy", "sell"):
            codes.append("invalid_direction")
            reasons.append("direction must be buy/sell")
        status = trade.get("status")
        if status not in (None, "", "filled", "partial", "rejected", "cancelled"):
            codes.append("invalid_status")
            reasons.append("status unknown")
    if missing:
        return codes, missing, "UNKNOWN"
    return codes, missing, ("FAIL" if reasons else "WITHIN")


def _validate_curve(group: dict[str, Any]) -> tuple[list[str], list[str], str]:
    codes: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    curve = group.get("curve")
    if not isinstance(curve, dict):
        return codes, ["curve"], "UNKNOWN"
    raw_initial = curve.get("initial")
    if raw_initial is None or (isinstance(raw_initial, str) and not raw_initial.strip()):
        codes.append("missing_field")
        missing.append("curve.initial")
    else:
        initial = finite_decimal(raw_initial)
        if initial is None:
            codes.append("non_finite")
            missing.append("curve.initial")
        elif initial <= 0:
            codes.append("non_positive_initial")
            missing.append("curve.initial")
    if curve.get("flows_adjusted") is not True:
        codes.append("flows_unconfirmed")
        missing.append("curve.flows_adjusted")
    expected_dates = group.get("expected_dates")
    daily = curve.get("daily")
    if not isinstance(expected_dates, list) or not expected_dates:
        missing.append("curve.expected_dates")
    if not isinstance(daily, list):
        missing.append("curve.daily")
    else:
        actual_dates = [row.get("date") if isinstance(row, dict) else None for row in daily]
        if actual_dates != expected_dates:
            if len(set(actual_dates)) != len(actual_dates):
                codes.append("duplicate_key")
            if sorted(d for d in actual_dates if isinstance(d, str)) != sorted(expected_dates):
                codes.append("missing_day")
            else:
                codes.append("date_order")
            for d in expected_dates:
                if d not in actual_dates:
                    missing.append(f"curve.daily:{d}")
            if not any(x.startswith("curve.daily:") or x == "curve.daily" for x in missing):
                missing.append("curve.daily")
        for i, row in enumerate(daily):
            equity = finite_decimal(row.get("equity")) if isinstance(row, dict) else None
            if equity is None:
                codes.append("non_finite")
                missing.append(f"curve.daily[{i}].equity")
    if missing:
        return codes, missing, "UNKNOWN"
    return codes, missing, ("FAIL" if reasons else "WITHIN")


def _validate_metrics(group: dict[str, Any]) -> tuple[list[str], list[str], str]:
    codes: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    metrics = group.get("metrics")
    if not isinstance(metrics, dict):
        return codes, ["metrics"], "UNKNOWN"
    for key in RECON_METRIC_KEYS:
        if key not in metrics:
            missing.append(f"metrics.{key}")
            continue
        val = metrics[key]
        if not isinstance(val, str):
            codes.append("missing_precision")
            missing.append(f"metrics.{key}")
            continue
        num = finite_decimal(val)
        if num is None:
            codes.append("non_finite")
            missing.append(f"metrics.{key}")
    deltas = group.get("metric_deltas")
    if isinstance(deltas, dict):
        for key, raw_delta in deltas.items():
            delta = finite_decimal(raw_delta)
            if delta is None:
                codes.append("non_finite")
                missing.append(f"metric_deltas.{key}")
                continue
            limit = Decimal("0") if key == "trades" else (
                Decimal("0.01") if key == "sharpe" else Decimal("0.01")
            )
            if abs(delta) > limit:
                codes.append("metric_threshold_exceeded")
                reasons.append(f"{key} delta {delta} exceeds limit {limit}")
    if missing:
        return codes, missing, "UNKNOWN"
    return codes, missing, ("FAIL" if reasons else "WITHIN")


def _validate_handoff(group: dict[str, Any]) -> tuple[list[str], list[str], str]:
    codes: list[str] = []
    missing: list[str] = []
    reasons: list[str] = []
    payload = copy.deepcopy(group.get("valid_handoff") or {})
    for key in group.get("handoff_remove", []):
        payload.pop(key, None)
    if "handoff_verdict" in group:
        payload["alignment_verdict"] = group["handoff_verdict"]
    if not isinstance(payload, dict):
        return codes, ["handoff"], "UNKNOWN"
    for key in EXPECTED_17_FIELDS:
        if key not in payload or payload[key] is None or (
            isinstance(payload[key], str) and not payload[key].strip()
        ):
            missing.append(f"handoff.{key}")
    verdict = payload.get("alignment_verdict")
    if verdict not in EXPECTED_VERDICTS:
        codes.append("verdict_blocked")
        reasons.append("alignment_verdict outside controlled enum")
        status = "FAIL"
    elif verdict in EXPECTED_BLOCKED_VERDICTS:
        codes.append("verdict_blocked")
        reasons.append(f"alignment_verdict={verdict} blocks")
        status = verdict
    elif verdict == "DEGRADED":
        codes.append("verdict_degraded_not_pass")
        status = "DEGRADED"
    else:
        status = "WITHIN"
    if missing:
        return codes, missing, "UNKNOWN"
    if reasons:
        return codes, missing, status
    return codes, missing, status


def reconcile_reference(case: dict[str, Any], valid_handoff: dict[str, Any] | None = None) -> dict[str, Any]:
    """Independent SPEC-CONV-RECON-001 field/missing/UNKNOWN-FAIL oracle."""
    groups = list(case.get("groups") or [])
    codes: list[str] = []
    missing: list[str] = []
    statuses: list[str] = []
    reasons: list[str] = []
    for group in groups:
        if group == "selection":
            c, m, st = _validate_selection(case)
        elif group == "trades":
            c, m, st = _validate_trades(case)
        elif group == "curve":
            c, m, st = _validate_curve(case)
        elif group == "metrics":
            c, m, st = _validate_metrics(case)
        elif group == "handoff":
            hcase = {"valid_handoff": valid_handoff}
            hcase.update(case)
            c, m, st = _validate_handoff(hcase)
        else:
            raise ValueError(f"unknown group {group!r}")
        codes.extend(c)
        missing.extend(m)
        statuses.append(st)
        if st == "UNKNOWN":
            reasons.append(f"{group}: missing/non-finite evidence")
        elif st == "FAIL":
            reasons.append(f"{group}: definite violation")
    if "UNKNOWN" in statuses:
        status = "UNKNOWN"
    elif "FAIL" in statuses:
        status = "FAIL"
    elif "DEGRADED" in statuses:
        status = "DEGRADED"
    else:
        status = "WITHIN"
    result = make_synthetic_result(
        status=status,
        blocked=status != "WITHIN",
        missing=sorted(dict.fromkeys(missing)),
        codes=sorted(dict.fromkeys(codes)),
        reasons=reasons,
        case_id=case.get("case_id"),
    )
    assert_synthetic_smoke(result)
    return result


def apply_diagnose_mutations(base: dict[str, Any], mutations: list[dict[str, Any]]) -> dict[str, Any]:
    case = copy.deepcopy(base)
    _apply_mutations(case, mutations)
    return case


def sandbox_open_monkeypatch(monkeypatch, fake_bytes: bytes, called: dict[str, Any]):
    """Patch builtins.open with a context-manager returning fake bytes."""

    class _FakeFile:
        def __init__(self, path, mode="r", *args, **kwargs):
            called.setdefault("calls", []).append((str(path), mode))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return fake_bytes

    monkeypatch.setattr(builtins, "open", _FakeFile)
