# -*- coding: utf-8 -*-
"""P0_SYNTHETIC_SMOKE · Item 172 C4a formal W5 evaluator tests.

All synthetic data here carry the mandatory label ``P0_SYNTHETIC_SMOKE`` (仅作工程
冒烟，绝不替代正式 W5 三标杆验收). Expected values are constructed independently
inside the tests with their own Fraction threshold constants; only the public
``evaluate_w5`` / ``verdict_to_exit_code`` API is called.
"""
from __future__ import annotations

import copy
import json
from fractions import Fraction

import pytest

from quantstudio.strategy_compiler.validators import w5_acceptance as wa

P0_LABEL = "P0_SYNTHETIC_SMOKE"
P0_CAVEAT = "仅作工程冒烟，绝不替代正式 W5 三标杆验收"

# Independent threshold constants per SPEC-W5-TOL-001/v2.0.
OWN_MAX_ABS_PP = Fraction(1, 100)
OWN_RMS_PP = Fraction(1, 200)
OWN_METRIC_PP = Fraction(1, 100)
OWN_SHARPE = Fraction(1, 100)

DATES4 = ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-06"]
HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64
HEX_E = "e" * 64
HEX_F = "f" * 64

QMT_UNKNOWNS = [
    "np.linalg.inv/ewm/rolling 行为未证实",
    "ContextInfo 跨 bar 持久化未证实",
    "run_daily 坍缩行为未证实",
    "面板参数与导出格式未核定",
    "get_market_data_ex 末根未核定",
    "passorder T+1 行为未核定",
    "复权锚未核定",
]

REQUIRED_FROZEN_FIELDS = [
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
]


def valid_frozen() -> dict:
    return {
        "window": {"start": "2026-07-01", "end": "2026-07-31"},
        "benchmark": "000300.SS",
        "initial_capital": "100000",
        "currency": "CNY",
        "adjustment": "pre",
        "fees": {
            "commission_rate": "0.00035",
            "min_commission": "5.0",
            "stamp_tax_rate": "0.0005",
            "transfer_fee_rate": "0.00001",
        },
        "slippage": "0.0",
        "match_mode": "close",
        "data_snapshot_sha256": HEX_A,
        "local_version": "local-v1",
        "platform_version": "ptrade-v1",
        "library": "python311-stdlib",
        "flows_adjusted": True,
        "decision_precision": 3,
        "adjustment_anchor": {
            "mode": "pre",
            "anchor_date": "2026-07-31",
            "factor_snapshot_sha256": HEX_B,
            "per_code_anchor_verified": True,
        },
        "timezone": "Asia/Shanghai",
        "calendar_sha256": HEX_C,
        "code_mapping_sha256": HEX_D,
        "data_snapshot": {
            "backup_id": "synth-backup-001",
            "wal_closed": True,
            "per_table_sha256": {"daily_bars": HEX_E, "trades": HEX_F},
        },
        "qmt_environment": {
            "version": "2.1.36.0",
            "python": "3.6.8",
            "numpy": "1.19.1",
            "pandas": "0.22.0",
            "pytz": "UNAVAILABLE",
            "timer_in_backtest": "NOT_TRIGGERED",
            "full_market_snapshot": "NOT_PROVIDED",
            "file_io": "FORBIDDEN",
            "encoding": "gbk",
            "unknowns": list(QMT_UNKNOWNS),
        },
        "strategy_source_sha256": "1" * 64,
        "converted_artifact_sha256": "2" * 64,
        "artifact_sha256": "3" * 64,
    }


def valid_metrics() -> dict:
    return {
        "total_return_pp": "1.00",
        "excess_return_pp": "0.50",
        "max_drawdown_pp": "2.00",
        "annual_return_pp": "10.00",
        "annual_volatility_pp": "12.00",
        "win_rate_pp": "50.00",
        "sharpe": "0.50",
        "trades": "2",
    }


def valid_rules(closed_pairs: int = 2) -> dict:
    return {
        "id": "qs_w5_metric_rules_v1",
        "annual_trading_days": 250,
        "risk_free_rate": "0.03",
        "std_ddof": 0,
        "volatility_divisor": "calendar_business_day_span",
        "win_rate_pairing": "per_sell_trade",
        "recompute_both_ends": True,
        "reuse_self_reported_metrics": False,
        "closed_pairs": closed_pairs,
    }


def valid_side(dates=None) -> dict:
    dates = list(dates or DATES4)
    return {
        "daily": [{"date": d, "equity": "100000"} for d in dates],
        "decisions": [[["510300.SH", "0.500"], ["510500.SH", "0.500"]] for _ in dates],
        "evidence": "explicit",
        "metrics": valid_metrics(),
        "metric_rules": valid_rules(),
        "benchmark": "000300.SS",
        "input_binding_verified": True,
    }


def valid_case(dates=None) -> dict:
    dates = list(dates or DATES4)
    return {
        "schema_version": "item172_w5_case_v1",
        "strategy_id": "tech_etf",
        "formal": True,
        "frozen": valid_frozen(),
        "dates": dates,
        "local": valid_side(dates),
        "platform": valid_side(dates),
    }


def set_platform_equity(case: dict, values: list[str]) -> None:
    for row, val in zip(case["platform"]["daily"], values):
        row["equity"] = val


def reverse_keys(obj):
    if isinstance(obj, dict):
        return {k: reverse_keys(obj[k]) for k in reversed(list(obj.keys()))}
    if isinstance(obj, list):
        return [reverse_keys(x) for x in obj]
    return obj


# ---------------------------------------------------------------- base positive


def test_base_case_is_pass_with_full_k1_frozen():
    """P0_SYNTHETIC_SMOKE base valid case -> PASS/0."""
    res = wa.evaluate_w5(valid_case())
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0
    assert res["formal_w5"] is True
    assert res["blocking_reasons"] == []
    assert res["validity"]["precheck_passed"] is True
    assert res["thresholds_version"] == "SPEC-W5-TOL-001/v2.0"
    assert res["direction"] == "platform-local"
    assert res["evaluator_version"] == "item172-c4a-v1"
    for dim in ("logic", "curve", "metrics"):
        assert res["dimensions"][dim]["status"] == "WITHIN"


# ---------------------------------------------------------------- G8-01


def test_g8_01_missing_one_day_not_zero_filled():
    """P0_SYNTHETIC_SMOKE G8-01: one end missing a day -> UNKNOWN, never zero-fill."""
    case = valid_case()
    case["platform"]["daily"] = case["platform"]["daily"][:3]
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert res["dimensions"]["curve"]["status"] == "UNKNOWN"
    assert res["dimensions"]["curve"]["max_abs_pp"] is None
    assert DATES4[3] in res["dimensions"]["curve"]["missing_dates"]


def test_g8_01_same_day_absent_from_calendar_is_legal():
    """P0_SYNTHETIC_SMOKE G8-01 positive: both ends share the same 4-day calendar."""
    case = valid_case()
    assert len(case["dates"]) == 4
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "PASS"
    assert res["dimensions"]["curve"]["missing_dates"] == []


# ---------------------------------------------------------------- G8-02 / E3 (n=4)


def test_g8_02_exact_thresholds_inclusive_n4():
    """P0_SYNTHETIC_SMOKE G8-02 + E3: n=4, max=0.01pp, RMS=0.005pp, metric=0.01, sharpe=0.01 -> PASS."""
    case = valid_case()
    n = len(case["dates"])
    assert n == 4  # E3 fixed date count
    # single day +0.01pp: N diff = 0.0001 -> equity +10.0 on 100000
    set_platform_equity(case, ["100010", "100000", "100000", "100000"])
    # verify independent math: max=0.01, rms^2 = (0.0001*100)^2*(1/4) -> rms=0.005
    d = Fraction(100) * (Fraction(100010, 100000) - 1)
    assert abs(d) == OWN_MAX_ABS_PP
    # n=4 with one 0.01pp day and three zero days: RMS^2 = 0.01^2 / 4 = (1/200)^2
    rms_sq = d * d / Fraction(4)
    assert rms_sq == OWN_RMS_PP * OWN_RMS_PP
    assert len(DATES4) == 4
    # metric exact boundary 0.01pp and Sharpe exact 0.01
    case["platform"]["metrics"]["total_return_pp"] = "1.01"
    case["platform"]["metrics"]["sharpe"] = "0.51"
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["max_abs_pp"] == "0.01"
    assert res["dimensions"]["curve"]["rms_pp"] == "0.005"
    assert res["dimensions"]["metrics"]["per_key"]["total_return_pp"]["status"] == "WITHIN"
    assert res["dimensions"]["metrics"]["per_key"]["sharpe"]["status"] == "WITHIN"
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0


def test_g8_02_all_days_exact_rms_boundary_n4():
    """P0_SYNTHETIC_SMOKE G8-02 positive: all 4 days -0.005pp -> max/RMS within."""
    case = valid_case()
    assert len(case["dates"]) == 4
    # -0.005pp -> N diff -0.00005 -> equity 99995
    set_platform_equity(case, ["99995", "99995", "99995", "99995"])
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["max_abs_pp"] == "0.005"
    assert res["dimensions"]["curve"]["rms_pp"] == "0.005"
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0


# ---------------------------------------------------------------- G8-03


def test_g8_03_exceed_by_smallest_unit_max_abs():
    """P0_SYNTHETIC_SMOKE G8-03: 0.0100000001pp > 0.01pp -> FAIL/1."""
    case = valid_case()
    set_platform_equity(case, ["100010.0000001", "100000", "100000", "100000"])
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["status"] == "EXCEEDS"
    assert "CURVE_MAX_ABS_EXCEEDED" in res["blocking_reasons"]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_03_exceed_rms_square_without_daily_exceed():
    """P0_SYNTHETIC_SMOKE G8-03: all 4 days -0.0051pp -> RMS^2 > (1/200)^2 -> FAIL/1."""
    case = valid_case()
    # -0.0051pp -> N diff -0.000051 -> equity 99994.9
    set_platform_equity(case, ["99994.9", "99994.9", "99994.9", "99994.9"])
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["status"] == "EXCEEDS"
    assert res["dimensions"]["curve"]["excess_dates"] == []
    assert "CURVE_RMS_EXCEEDED" in res["blocking_reasons"]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_03_metric_and_sharpe_exceed_minimum_unit():
    """P0_SYNTHETIC_SMOKE G8-03: metric delta 0.0100001pp / sharpe 0.0100001 -> FAIL."""
    case = valid_case()
    case["platform"]["metrics"]["total_return_pp"] = "1.0100001"
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1
    assert res["dimensions"]["metrics"]["per_key"]["total_return_pp"]["status"] == "EXCEEDS"
    case2 = valid_case()
    case2["platform"]["metrics"]["sharpe"] = "0.5100001"
    res2 = wa.evaluate_w5(case2)
    assert res2["verdict"] == "FAIL"
    assert res2["dimensions"]["metrics"]["per_key"]["sharpe"]["status"] == "EXCEEDS"


# ---------------------------------------------------------------- G8-04 / E3 n=4


def test_g8_04_single_day_spike_002pp_n4_excess_dates_only_that_day():
    """P0_SYNTHETIC_SMOKE G8-04 + E3: n=4, single day 0.02pp -> FAIL, excess_dates=[day]."""
    case = valid_case()
    assert len(case["dates"]) == 4
    # +0.02pp and others 0 -> only day index 1 exceeds
    set_platform_equity(case, ["100000", "100020", "100000", "100000"])
    res = wa.evaluate_w5(case)
    curve = res["dimensions"]["curve"]
    assert curve["status"] == "EXCEEDS"
    assert curve["excess_dates"] == [DATES4[1]]
    assert curve["first_excess_date"] == DATES4[1]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_04_single_day_001pp_others_zero_n4_within():
    """P0_SYNTHETIC_SMOKE G8-04 + E3: n=4 single 0.01pp others 0 -> RMS=0.005 within."""
    case = valid_case()
    assert len(case["dates"]) == 4
    set_platform_equity(case, ["100000", "100010", "100000", "100000"])
    res = wa.evaluate_w5(case)
    curve = res["dimensions"]["curve"]
    assert curve["status"] == "WITHIN"
    assert curve["max_abs_pp"] == "0.01"
    assert curve["rms_pp"] == "0.005"
    assert res["verdict"] == "PASS"


# ---------------------------------------------------------------- G8-05


def test_g8_05_persistent_offset_rms_only_fail():
    """P0_SYNTHETIC_SMOKE G8-05: all days -0.006pp (max<=0.01, RMS>0.005) -> FAIL."""
    case = valid_case()
    # -0.006pp -> N diff -0.00006 -> equity 99994
    set_platform_equity(case, ["99994", "99994", "99994", "99994"])
    res = wa.evaluate_w5(case)
    curve = res["dimensions"]["curve"]
    assert curve["max_abs_pp"] == "0.006"
    assert Fraction(curve["max_abs_pp"]) <= OWN_MAX_ABS_PP
    assert curve["status"] == "EXCEEDS"
    assert curve["excess_dates"] == []
    assert "CURVE_RMS_EXCEEDED" in res["blocking_reasons"]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


# ---------------------------------------------------------------- G8-06


@pytest.mark.parametrize(
    "dates",
    [
        ["2026-07-01", "2026-07-01", "2026-07-03", "2026-07-06"],  # duplicate
        ["2026-07-02", "2026-07-01", "2026-07-03", "2026-07-06"],  # out of order
        ["2026-06-30", "2026-07-02", "2026-07-03", "2026-07-06"],  # out of window
        ["2026-07-01", "2026-07-02", "2026-07-03", "2026-08-01"],  # out of window end
    ],
)
def test_g8_06_calendar_invalid(dates):
    """P0_SYNTHETIC_SMOKE G8-06: invalid dates list -> UNKNOWN/2 CALENDAR_INVALID."""
    case = valid_case()
    case["dates"] = dates
    case["local"] = valid_side(dates)
    case["platform"] = valid_side(dates)
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert "CALENDAR_INVALID" in res["blocking_reasons"]


def test_g8_06_daily_duplicate_or_out_of_order_key():
    """P0_SYNTHETIC_SMOKE G8-06: daily duplicate key / order mismatch -> UNKNOWN."""
    case = valid_case()
    case["platform"]["daily"][1]["date"] = DATES4[0]
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["status"] == "UNKNOWN"
    assert res["verdict"] == "UNKNOWN"
    case2 = valid_case()
    case2["platform"]["daily"][1], case2["platform"]["daily"][2] = (
        case2["platform"]["daily"][2],
        case2["platform"]["daily"][1],
    )
    res2 = wa.evaluate_w5(case2)
    assert res2["dimensions"]["curve"]["status"] == "UNKNOWN"
    assert res2["verdict"] == "UNKNOWN"


# ---------------------------------------------------------------- G8-07 / G8-08 / G8-09


def test_g8_07_wrong_code_same_count_fail():
    """P0_SYNTHETIC_SMOKE G8-07: same count, one code replaced -> symmetric diff >0 FAIL."""
    case = valid_case()
    case["platform"]["decisions"][1] = [["510300.SH", "0.500"], ["512100.SH", "0.500"]]
    res = wa.evaluate_w5(case)
    logic = res["dimensions"]["logic"]
    assert logic["status"] == "EXCEEDS"
    assert logic["max_symmetric_difference"] == 2
    assert logic["different_dates"] == [DATES4[1]]
    assert logic["first_date"] == DATES4[1]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_08_same_set_different_order_fail():
    """P0_SYNTHETIC_SMOKE G8-08: same code set, reversed order -> order_error_dates FAIL."""
    case = valid_case()
    case["platform"]["decisions"][2] = [["510500.SH", "0.500"], ["510300.SH", "0.500"]]
    res = wa.evaluate_w5(case)
    logic = res["dimensions"]["logic"]
    assert logic["status"] == "EXCEEDS"
    assert logic["max_symmetric_difference"] == 0
    assert logic["order_error_dates"] == [DATES4[2]]
    assert logic["weight_diff_dates"] == []
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_09_weight_last_digit_diff_precision4_fail():
    """P0_SYNTHETIC_SMOKE G8-09: 0.1667 vs 0.1668 frozen 4 digits -> FAIL."""
    case = valid_case()
    case["frozen"]["decision_precision"] = 4
    for side in ("local", "platform"):
        case[side]["decisions"] = [
            [["510300.SH", "0.1667"], ["510500.SH", "0.1667"]] for _ in DATES4
        ]
    case["platform"]["decisions"][0][1][1] = "0.1668"
    res = wa.evaluate_w5(case)
    logic = res["dimensions"]["logic"]
    assert logic["status"] == "EXCEEDS"
    assert logic["weight_diff_dates"] == [DATES4[0]]
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


@pytest.mark.parametrize(
    "weight_value",
    ["0.1667", "0.17", "0.1667 ", "1.667e-1", 0.1667, True],
)
def test_g8_09_weight_precision_exceed_or_missing_unknown(weight_value):
    """P0_SYNTHETIC_SMOKE G8-09: extra/missing precision, exponent, float/bool -> UNKNOWN."""
    case = valid_case()
    # frozen decision_precision is 3; 0.1667 has 4 digits; 0.17 has 2 digits
    if weight_value == "0.1667 ":
        # trailing space would be stripped -> still 4 digits -> UNKNOWN
        pass
    case["local"]["decisions"][0][0][1] = weight_value
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["logic"]["status"] == "UNKNOWN"
    assert "PRECISION_UNKNOWN" in res["blocking_reasons"] or "SELECTION_EVIDENCE_MISSING" in res["blocking_reasons"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


def test_g8_09_duplicate_code_same_day_unknown():
    """P0_SYNTHETIC_SMOKE G8-09 side rule: duplicate code in one day -> UNKNOWN."""
    case = valid_case()
    case["local"]["decisions"][0] = [["510300.SH", "0.500"], ["510300.SH", "0.500"]]
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["logic"]["status"] == "UNKNOWN"
    assert "DUPLICATE_CODE" in res["blocking_reasons"]
    assert res["verdict"] == "UNKNOWN"


# ---------------------------------------------------------------- G8-10


def test_g8_10_benchmark_mismatch_unknown_even_if_dimensions_within():
    """P0_SYNTHETIC_SMOKE G8-10: platform benchmark differs frozen -> precheck UNKNOWN."""
    case = valid_case()
    case["platform"]["benchmark"] = "000001.SZ"
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert "BENCHMARK_MISMATCH" in res["blocking_reasons"]
    assert res["validity"]["precheck_passed"] is False
    assert res["dimensions"]["metrics"]["per_key"]["excess_return_pp"]["status"] == "UNKNOWN"


# ---------------------------------------------------------------- G8-11


def test_g8_11_both_explicit_empty_set_legal():
    """P0_SYNTHETIC_SMOKE G8-11: both ends explicit [] -> legal, PASS."""
    case = valid_case()
    case["local"]["decisions"] = [[] for _ in DATES4]
    case["platform"]["decisions"] = [[] for _ in DATES4]
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["logic"]["status"] == "WITHIN"
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0


def test_g8_11_one_empty_one_nonempty_fail():
    """P0_SYNTHETIC_SMOKE G8-11: one [] vs one non-empty -> FAIL."""
    case = valid_case()
    case["local"]["decisions"][1] = []
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["logic"]["status"] == "EXCEEDS"
    assert res["dimensions"]["logic"]["max_symmetric_difference"] == 2
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


@pytest.mark.parametrize("mode", ["missing", "not_explicit"])
def test_g8_11_both_missing_evidence_unknown_not_empty(mode):
    """P0_SYNTHETIC_SMOKE G8-11: missing/non-explicit decisions -> UNKNOWN, never empty set."""
    case = valid_case()
    for side in ("local", "platform"):
        if mode == "missing":
            case[side].pop("decisions")
        else:
            case[side]["evidence"] = "inferred"
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["logic"]["status"] == "UNKNOWN"
    assert "SELECTION_EVIDENCE_MISSING" in res["blocking_reasons"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


# ---------------------------------------------------------------- G8-12


@pytest.mark.parametrize("bad_value", ["NaN", "Inf", "-Inf", 1.5, True])
def test_g8_12_non_finite_metric_values_unknown(bad_value):
    """P0_SYNTHETIC_SMOKE G8-12: NaN/Inf/float/bool metric -> UNKNOWN."""
    case = valid_case()
    case["local"]["metrics"]["total_return_pp"] = bad_value
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["metrics"]["status"] == "UNKNOWN"
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


@pytest.mark.parametrize("bad_equity", [100000.0, True, "NaN", "Inf", None])
def test_g8_12_invalid_equity_type_unknown(bad_equity):
    """P0_SYNTHETIC_SMOKE G8-12: float/bool/NaN/Inf/None equity -> UNKNOWN."""
    case = valid_case()
    case["local"]["daily"][0]["equity"] = bad_equity
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["curve"]["status"] == "UNKNOWN"
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


def test_g8_12_bool_trades_rejected_unknown():
    """P0_SYNTHETIC_SMOKE G8-12: boolean trades count -> UNKNOWN."""
    case = valid_case()
    case["platform"]["metrics"]["trades"] = True
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["metrics"]["per_key"]["trades"]["status"] == "UNKNOWN"
    assert res["verdict"] == "UNKNOWN"


# ---------------------------------------------------------------- G8-13


@pytest.mark.parametrize("cap", ["0", "-100", "0.0"])
def test_g8_13_non_positive_initial_capital_unknown(cap):
    """P0_SYNTHETIC_SMOKE G8-13: zero/negative initial capital -> precheck UNKNOWN."""
    case = valid_case()
    case["frozen"]["initial_capital"] = cap
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert "INITIAL_CAPITAL_NON_POSITIVE" in res["blocking_reasons"]


def test_g8_13_missing_initial_capital_unknown():
    """P0_SYNTHETIC_SMOKE G8-13: missing initial capital -> FROZEN_PARAM_MISSING UNKNOWN."""
    case = valid_case()
    case["frozen"].pop("initial_capital")
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert "FROZEN_PARAM_MISSING:initial_capital" in res["blocking_reasons"]


# ---------------------------------------------------------------- G8-14


def test_g8_14_two_decimal_percent_display_only_unknown():
    """P0_SYNTHETIC_SMOKE G8-14: '12.34%' values -> display delta + interval, UNKNOWN not WITHIN."""
    case = valid_case()
    case["local"]["metrics"]["total_return_pp"] = "12.34%"
    case["platform"]["metrics"]["total_return_pp"] = "12.35%"
    res = wa.evaluate_w5(case)
    item = res["dimensions"]["metrics"]["per_key"]["total_return_pp"]
    assert item["status"] == "UNKNOWN"
    assert item["reason"] == "PERCENT_DISPLAY_ONLY"
    assert item["display_delta_pp"] == "0.01"
    assert item["interval_pp"] == ["-0.01", "0.01"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


def test_g8_14_declared_two_digit_precision_unknown():
    """P0_SYNTHETIC_SMOKE G8-14: declared 2-digit display precision -> MISSING_PRECISION UNKNOWN."""
    case = valid_case()
    case["local"]["display_precision"] = 2
    case["platform"]["display_precision"] = 2
    case["local"]["metrics"]["total_return_pp"] = "12.34"
    case["platform"]["metrics"]["total_return_pp"] = "12.35"
    res = wa.evaluate_w5(case)
    item = res["dimensions"]["metrics"]["per_key"]["total_return_pp"]
    assert item["status"] == "UNKNOWN"
    assert item["reason"] == "MISSING_PRECISION"
    assert item["display_delta_pp"] == "0.01"
    assert item["interval_pp"] == ["-0.01", "0.01"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


# ---------------------------------------------------------------- G8-15


def test_g8_15_zero_variance_sharpe_unknown():
    """P0_SYNTHETIC_SMOKE G8-15: annual_volatility_pp<=0 -> sharpe UNKNOWN ZERO_VARIANCE."""
    case = valid_case()
    for side in ("local", "platform"):
        case[side]["metrics"]["annual_volatility_pp"] = "0"
        case[side]["metrics"]["sharpe"] = "0"
    res = wa.evaluate_w5(case)
    item = res["dimensions"]["metrics"]["per_key"]["sharpe"]
    assert item["status"] == "UNKNOWN"
    assert item["reason"] == "ZERO_VARIANCE"
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


def test_g8_15_no_samples_closed_pairs_missing_or_zero_unknown():
    """P0_SYNTHETIC_SMOKE G8-15: metric_rules.closed_pairs missing/0 -> NO_SAMPLES UNKNOWN."""
    case = valid_case()
    for side in ("local", "platform"):
        case[side]["metric_rules"].pop("closed_pairs")
    res = wa.evaluate_w5(case)
    item = res["dimensions"]["metrics"]["per_key"]["win_rate_pp"]
    assert item["status"] == "UNKNOWN"
    assert item["reason"] == "NO_SAMPLES"
    assert res["verdict"] == "UNKNOWN"
    case2 = valid_case()
    for side in ("local", "platform"):
        case2[side]["metric_rules"]["closed_pairs"] = 0
    res2 = wa.evaluate_w5(case2)
    assert res2["dimensions"]["metrics"]["per_key"]["win_rate_pp"]["reason"] == "NO_SAMPLES"
    assert res2["verdict"] == "UNKNOWN"
    assert res2["exit_code"] == 2


# ---------------------------------------------------------------- G8-16 / G8-17


def test_g8_16_missing_trades_metric_no_inference_unknown():
    """P0_SYNTHETIC_SMOKE G8-16: metrics.trades missing -> METRIC_MISSING UNKNOWN."""
    case = valid_case()
    case["local"]["metrics"].pop("trades")
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["metrics"]["per_key"]["trades"]["status"] == "UNKNOWN"
    assert "METRIC_MISSING" in res["blocking_reasons"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


@pytest.mark.parametrize("mode", ["missing", "different"])
def test_g8_17_metric_rules_unfrozen_unknown(mode):
    """P0_SYNTHETIC_SMOKE G8-17: metric_rules missing or differing -> METRIC_RULE_UNFROZEN."""
    case = valid_case()
    for side in ("local", "platform"):
        if mode == "missing":
            case[side].pop("metric_rules")
    if mode == "different":
        case["platform"]["metric_rules"]["id"] = "other_rules_v2"
    res = wa.evaluate_w5(case)
    assert res["dimensions"]["metrics"]["status"] == "UNKNOWN"
    assert "METRIC_RULE_UNFROZEN" in res["blocking_reasons"]
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


# ---------------------------------------------------------------- G8-18 (E2 split)


def test_g8_18_all_within_pass_0():
    """P0_SYNTHETIC_SMOKE G8-18: all WITHIN -> PASS/0."""
    res = wa.evaluate_w5(valid_case())
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0


def test_g8_18_any_exceeds_fail_1():
    """P0_SYNTHETIC_SMOKE G8-18: any EXCEEDS -> FAIL/1."""
    case = valid_case()
    case["platform"]["decisions"][0] = [["510500.SH", "0.500"], ["510300.SH", "0.500"]]
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1


def test_g8_18_any_unknown_unknown_2():
    """P0_SYNTHETIC_SMOKE G8-18: any UNKNOWN -> UNKNOWN/2."""
    case = valid_case()
    for side in ("local", "platform"):
        case[side].pop("metric_rules")
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2


def test_g8_18_non_precheck_fail_plus_unknown_is_fail_with_both_reasons():
    """P0_SYNTHETIC_SMOKE G8-18 + E2: FAIL+UNKNOWN (non-precheck) -> FAIL/1, both reasons retained."""
    case = valid_case()
    set_platform_equity(case, ["100020", "100000", "100000", "100000"])
    case["platform"]["decisions"][2] = [["510500.SH", "0.500"], ["510300.SH", "0.500"]]
    for side in ("local", "platform"):
        case[side].pop("metric_rules")
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "FAIL"
    assert res["exit_code"] == 1
    assert any(r.startswith("CURVE_") for r in res["blocking_reasons"])
    assert "SELECTION_ORDER_ERROR" in res["blocking_reasons"]
    assert "METRIC_RULE_UNFROZEN" in res["blocking_reasons"]


def test_g8_18_precheck_unknown_overrides_dimension_fail():
    """P0_SYNTHETIC_SMOKE G8-18 + E2: precheck UNKNOWN + dimension FAIL -> UNKNOWN/2."""
    case = valid_case()
    case["frozen"]["initial_capital"] = "0"
    case["platform"]["decisions"][2] = [["510500.SH", "0.500"], ["510300.SH", "0.500"]]
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert "INITIAL_CAPITAL_NON_POSITIVE" in res["blocking_reasons"]
    assert "SELECTION_ORDER_ERROR" in res["blocking_reasons"]


def test_g8_18_formal_false_degraded_never_zero():
    """P0_SYNTHETIC_SMOKE G8-18 + E2: formal=False -> DEGRADED, exit code non-zero (2)."""
    case = valid_case()
    case["formal"] = False
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "DEGRADED"
    assert res["exit_code"] == 2
    assert res["exit_code"] != 0
    assert res["formal_w5"] is False
    case2 = valid_case()
    case2.pop("formal")
    res2 = wa.evaluate_w5(case2)
    assert res2["verdict"] == "DEGRADED"
    assert res2["exit_code"] == 2


def test_g8_20_verdict_to_exit_code_table():
    """P0_SYNTHETIC_SMOKE G8-18/20: verdict_to_exit_code mapping frozen."""
    assert wa.verdict_to_exit_code("PASS") == 0
    assert wa.verdict_to_exit_code("FAIL") == 1
    assert wa.verdict_to_exit_code("UNKNOWN") == 2
    assert wa.verdict_to_exit_code("DEGRADED") == 2
    assert wa.verdict_to_exit_code("DEGRADED") != 0
    assert wa.verdict_to_exit_code("INPUT_ERROR") == 3
    assert wa.verdict_to_exit_code("SOMETHING_ELSE") == 3


# ---------------------------------------------------------------- G8-19 determinism


def test_g8_19_determinism_same_input_and_shuffled_keys_byte_identical():
    """P0_SYNTHETIC_SMOKE G8-19: same input twice and shuffled key order -> byte identical output."""
    case = valid_case()
    r1 = wa.evaluate_w5(case)
    r2 = wa.evaluate_w5(copy.deepcopy(case))
    j1 = json.dumps(r1, ensure_ascii=False, separators=(",", ":"))
    j2 = json.dumps(r2, ensure_ascii=False, separators=(",", ":"))
    assert j1 == j2
    shuffled = reverse_keys(case)
    r3 = wa.evaluate_w5(shuffled)
    j3 = json.dumps(r3, ensure_ascii=False, separators=(",", ":"))
    assert j1 == j3
    assert res_has_required_fields(r1)


def res_has_required_fields(res: dict) -> bool:
    required_top = (
        "status" if False else "verdict",
        "thresholds_version",
        "direction",
        "evaluator_version",
        "blocking_reasons",
        "first_divergence",
        "validity",
    )
    for key in required_top:
        if key not in res:
            return False
    curve_keys = (
        "status",
        "max_abs_pp",
        "rms_pp",
        "last_pp",
        "daily_pp",
        "excess_dates",
        "first_excess_date",
        "missing_dates",
    )
    for key in curve_keys:
        if key not in res["dimensions"]["curve"]:
            return False
    logic_keys = (
        "status",
        "max_symmetric_difference",
        "order_error_dates",
        "weight_diff_dates",
        "different_dates",
        "first_date",
        "per_day",
    )
    for key in logic_keys:
        if key not in res["dimensions"]["logic"]:
            return False
    metrics = res["dimensions"]["metrics"]
    for key in (
        "total_return_pp",
        "excess_return_pp",
        "max_drawdown_pp",
        "annual_return_pp",
        "annual_volatility_pp",
        "win_rate_pp",
        "sharpe",
        "trades",
    ):
        if key not in metrics["per_key"]:
            return False
    return True


# ---------------------------------------------------------------- K-1 frozen fields


@pytest.mark.parametrize("field", REQUIRED_FROZEN_FIELDS)
def test_k1_missing_frozen_field_blocks_unknown(field):
    """P0_SYNTHETIC_SMOKE K-1: missing any frozen field -> FROZEN_PARAM_MISSING UNKNOWN/2."""
    case = valid_case()
    case["frozen"].pop(field)
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert res["validity"]["precheck_passed"] is False
    assert any(f"FROZEN_PARAM_MISSING:{field}" in r for r in res["blocking_reasons"])


@pytest.mark.parametrize(
    "mutator,expected_reason",
    [
        (lambda f: f["adjustment_anchor"].update(per_code_anchor_verified=False), "FROZEN_PARAM_MISMATCH:adjustment_anchor.per_code_anchor_verified"),
        (lambda f: f["adjustment_anchor"].update(per_code_anchor_verified="true"), "FROZEN_PARAM_MISMATCH:adjustment_anchor.per_code_anchor_verified"),
        (lambda f: f["adjustment_anchor"].update(factor_snapshot_sha256="xyz"), "FROZEN_PARAM_MISMATCH:adjustment_anchor.factor_snapshot_sha256"),
        (lambda f: f["adjustment_anchor"].update(mode=""), "FROZEN_PARAM_MISMATCH:adjustment_anchor.mode"),
        (lambda f: f["adjustment_anchor"].update(anchor_date="2026/07/31"), "FROZEN_PARAM_MISMATCH:adjustment_anchor.anchor_date"),
        (lambda f: f["adjustment_anchor"].pop("per_code_anchor_verified"), "FROZEN_PARAM_MISSING:adjustment_anchor.per_code_anchor_verified"),
        (lambda f: f["data_snapshot"].update(wal_closed=False), "FROZEN_PARAM_MISMATCH:data_snapshot.wal_closed"),
        (lambda f: f["data_snapshot"].update(wal_closed="true"), "FROZEN_PARAM_MISMATCH:data_snapshot.wal_closed"),
        (lambda f: f["data_snapshot"].update(backup_id=""), "FROZEN_PARAM_MISMATCH:data_snapshot.backup_id"),
        (lambda f: f["data_snapshot"].update(per_table_sha256={}), "FROZEN_PARAM_MISMATCH:data_snapshot.per_table_sha256"),
        (lambda f: f["data_snapshot"].update(per_table_sha256={"daily_bars": "short"}), "FROZEN_PARAM_MISMATCH:data_snapshot.per_table_sha256"),
        (lambda f: f["data_snapshot"].pop("per_table_sha256"), "FROZEN_PARAM_MISSING:data_snapshot.per_table_sha256"),
        (lambda f: f["qmt_environment"].update(version="2.1.35.0"), "FROZEN_PARAM_MISMATCH:qmt_environment.version"),
        (lambda f: f["qmt_environment"].update(python="3.11.9"), "FROZEN_PARAM_MISMATCH:qmt_environment.python"),
        (lambda f: f["qmt_environment"].update(numpy="2.0.0"), "FROZEN_PARAM_MISMATCH:qmt_environment.numpy"),
        (lambda f: f["qmt_environment"].update(pandas="2.0.0"), "FROZEN_PARAM_MISMATCH:qmt_environment.pandas"),
        (lambda f: f["qmt_environment"].update(pytz="AVAILABLE"), "FROZEN_PARAM_MISMATCH:qmt_environment.pytz"),
        (lambda f: f["qmt_environment"].update(timer_in_backtest="TRIGGERED"), "FROZEN_PARAM_MISMATCH:qmt_environment.timer_in_backtest"),
        (lambda f: f["qmt_environment"].update(full_market_snapshot="PROVIDED"), "FROZEN_PARAM_MISMATCH:qmt_environment.full_market_snapshot"),
        (lambda f: f["qmt_environment"].update(file_io="ALLOWED"), "FROZEN_PARAM_MISMATCH:qmt_environment.file_io"),
        (lambda f: f["qmt_environment"].update(encoding="utf-8"), "FROZEN_PARAM_MISMATCH:qmt_environment.encoding"),
        (lambda f: f["qmt_environment"].update(unknowns=[]), "FROZEN_PARAM_MISMATCH:qmt_environment.unknowns"),
        (lambda f: f["qmt_environment"].update(unknowns=["ContextInfo 未证实"]), "FROZEN_PARAM_MISMATCH:qmt_environment.unknowns_topics"),
        (lambda f: f.update(timezone=""), "FROZEN_PARAM_MISMATCH:timezone"),
        (lambda f: f.update(calendar_sha256="bad"), "FROZEN_PARAM_MISMATCH:calendar_sha256"),
        (lambda f: f.update(code_mapping_sha256="bad"), "FROZEN_PARAM_MISMATCH:code_mapping_sha256"),
        (lambda f: f.update(data_snapshot_sha256="bad"), "FROZEN_PARAM_MISMATCH:data_snapshot_sha256"),
        (lambda f: f.update(flows_adjusted=False), "FLOWS_ADJUSTED_NOT_TRUE"),
        (lambda f: f.update(decision_precision=3.0), "FROZEN_PARAM_MISMATCH:decision_precision"),
        (lambda f: f.update(decision_precision=True), "FROZEN_PARAM_MISMATCH:decision_precision"),
        (lambda f: f.update(slippage="-0.1"), "FROZEN_PARAM_MISMATCH:slippage"),
        (lambda f: f.update(fees={"commission_rate": "0.00035"}), "FROZEN_PARAM_MISSING:fees.min_commission"),
        (lambda f: f.update(local_version=""), "FROZEN_PARAM_MISMATCH:local_version"),
        (lambda f: f.update(platform_version=""), "FROZEN_PARAM_MISMATCH:platform_version"),
        (lambda f: f.update(library=""), "FROZEN_PARAM_MISMATCH:library"),
        (lambda f: f.update(strategy_source_sha256="bad"), "FROZEN_PARAM_MISMATCH:strategy_source_sha256"),
    ],
)
def test_k1_frozen_value_mismatch_blocks_unknown(mutator, expected_reason):
    """P0_SYNTHETIC_SMOKE K-1: any wrong frozen value -> FROZEN_* UNKNOWN/2."""
    case = valid_case()
    mutator(case["frozen"])
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert res["exit_code"] == 2
    assert expected_reason in res["blocking_reasons"]


def test_k1_pytz_available_false_alternative_accepted():
    """P0_SYNTHETIC_SMOKE K-1: pytz_available:false alternative accepted."""
    case = valid_case()
    env = case["frozen"]["qmt_environment"]
    env.pop("pytz")
    env["pytz_available"] = False
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "PASS"
    assert res["exit_code"] == 0


def test_k1_ptrade_also_requires_qmt_environment():
    """P0_SYNTHETIC_SMOKE K-1: PTrade case still validates frozen qmt_environment."""
    case = valid_case()
    case["frozen"].pop("qmt_environment")
    case["strategy_id"] = "canslim"
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert "FROZEN_PARAM_MISSING:qmt_environment" in res["blocking_reasons"]


def test_schema_version_unknown_and_end_missing():
    """P0_SYNTHETIC_SMOKE schema/end precheck: wrong schema or missing end -> UNKNOWN."""
    case = valid_case()
    case["schema_version"] = "other"
    res = wa.evaluate_w5(case)
    assert res["verdict"] == "UNKNOWN"
    assert "SCHEMA_VERSION_UNKNOWN" in res["blocking_reasons"]
    case2 = valid_case()
    case2.pop("platform")
    res2 = wa.evaluate_w5(case2)
    assert res2["verdict"] == "UNKNOWN"
    assert "END_MISSING:platform" in res2["blocking_reasons"]
