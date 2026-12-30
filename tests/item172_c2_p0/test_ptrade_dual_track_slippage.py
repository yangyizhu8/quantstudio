# -*- coding: utf-8 -*-
"""PTrade C2-P0 dual-track syntax / feature_version / slippage default tests."""
from __future__ import annotations

import ast
import inspect
import sys
import types

import pytest

from quantstudio.backtest.backtest_engine import (
    BacktestEngine,
    DEFAULT_TRADE_COST,
    TradeCost,
)
from quantstudio.backtest.libs.shared_cost_model import SharedCostModel
from quantstudio.backtest.ptrade_api import PtradeAPI
from quantstudio.strategy_compiler.validators.validate_ptrade_portability import (
    validate_ptrade_portability,
)
from quantstudio.strategy_compiler.validators import validate_ptrade_portability as vp
from tests.item172_c2_p0._helpers import (
    assert_line_contains,
    assert_synthetic_smoke,
    feature_version_parse,
    load_fixture,
    make_synthetic_result,
    read_repo_line,
    read_repo_text,
)

FIXTURE = "ptrade_cases.json"


def test_feature_version_oracle_matches_independent_expectations():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    for case in data["syntax_cases"]:
        ok35, err35 = feature_version_parse(case["code"], (3, 5))
        ok311, _ = feature_version_parse(case["code"], (3, 11))
        if (
            case["case_id"] == "fstring_py35_incompatible"
            and sys.version_info >= (3, 12)
        ):
            # F-3/D-4 known limitation: CPython >=3.12 accepts f-string with
            # feature_version=(3,5), so the raw parser oracle is recorded but
            # not asserted to reject. The fixture's 3.5-incompatible
            # expectation and independent 3.11-tree node check stay active.
            assert case["py35_ok"] is False
            assert isinstance(ok35, bool)
            tree311 = ast.parse(case["code"], feature_version=(3, 11))
            assert any(
                isinstance(n, (ast.JoinedStr, ast.FormattedValue))
                for n in ast.walk(tree311)
            )
        else:
            assert ok35 is case["py35_ok"], (case["case_id"], err35)
        assert ok311 is case["py311_ok"], case["case_id"]


def test_ptrade_doc_anchors_and_return_shape_dual_track():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    seen = set()
    for anchor in data["doc_anchors"]:
        assert_line_contains(anchor["path"], anchor["line"], anchor["contains"])
        seen.add((anchor["path"], anchor["line"], anchor["contains"]))
    assert any("3.11" in c and "3.5" in c for _, _, c in seen) or (
        ("knowledge/platform/ptrade/01-API文档主页/001-page.md", 88, "3.11") in seen
        and ("knowledge/platform/ptrade/01-API文档主页/001-page.md", 88, "3.5") in seen
    )
    line88 = read_repo_line("knowledge/platform/ptrade/01-API文档主页/001-page.md", 88)
    assert "3.11" in line88 and "3.5" in line88
    line1324 = read_repo_line("knowledge/platform/ptrade/01-API文档主页/001-page.md", 1324)
    assert "默认滑点比例为0.1" in line1324
    result = make_synthetic_result(
        doc_anchor_line=88,
        dual_track="python3.5/python3.11",
        default_slippage_doc="0.1",
    )
    assert_synthetic_smoke(result)


@pytest.mark.parametrize(
    "case_id",
    [
        "fstring_py35_incompatible",
        "walrus_py35_incompatible",
        "match_py35_incompatible",
    ],
)
def test_gap_conv_01_validator_must_reject_py35_syntax(case_id):
    """GAP-CONV-01 / AC-CONV-EDGE-04 / AC-CONV-FIXTURE-01/02 (post-fix)."""
    data = load_fixture(FIXTURE)
    case = next(c for c in data["syntax_cases"] if c["case_id"] == case_id)
    # Independent expectation computed here, not derived from the validator.
    assert case["py35_ok"] is False
    if (
        case_id == "fstring_py35_incompatible"
        and sys.version_info >= (3, 12)
    ):
        ok35 = None
        err35 = "raw (3,5) parser accepts f-string on >=3.12; F-1 must block"
        tree311 = ast.parse(case["code"], feature_version=(3, 11))
        assert any(
            isinstance(n, (ast.JoinedStr, ast.FormattedValue))
            for n in ast.walk(tree311)
        )
    else:
        ok35, err35 = feature_version_parse(case["code"], (3, 5))
        assert ok35 is False, err35
    ok, violations, _warnings = validate_ptrade_portability(case["code"])
    result = make_synthetic_result(
        case_id=case_id,
        independent_py35_ok=ok35,
        validator_accepts=ok,
        violations=[str(v) for v in violations],
    )
    assert_synthetic_smoke(result)
    assert ok is False, (
        "GAP-CONV-01: validate_ptrade_portability accepted syntax that the "
        "independent python3.5 feature_version oracle rejects"
    )
    assert any(
        v.rule_id == "PORTABILITY-SYNTAX" and v.severity == "BLOCK"
        for v in violations
    ), [str(v) for v in violations]


def test_gap_conv_01_dual_track_validator_reports_independent_diagnostics():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    for case in data["syntax_cases"]:
        ok, violations, _warnings = validate_ptrade_portability(case["code"])
        if case["py35_ok"] and case["py311_ok"]:
            assert ok is True, (case["case_id"], [str(v) for v in violations])
            assert violations == []
        else:
            assert ok is False, case["case_id"]
            assert any(
                v.rule_id == "PORTABILITY-SYNTAX" and v.severity == "BLOCK"
                for v in violations
            ), (case["case_id"], [str(v) for v in violations])
            assert all(v.location for v in violations)
        result = make_synthetic_result(
            case_id=case["case_id"],
            independent_py35_ok=case["py35_ok"],
            independent_py311_ok=case["py311_ok"],
            validator_accepts=ok,
            rule_ids=sorted({v.rule_id for v in violations}),
        )
        assert_synthetic_smoke(result)


def test_f1_ast_blocks_fstring_even_when_both_tracks_accept(monkeypatch):
    """F-1: both tracks accepting an f-string still yields PORTABILITY-SYNTAX/BLOCK."""
    code = "x = f'{1}'\n"
    original_parse = ast.parse

    def _both_tracks_accept(source, *args, **kwargs):
        if source == code:
            return original_parse(source, feature_version=(3, 11))
        return original_parse(source, *args, **kwargs)

    monkeypatch.setattr(vp.ast, "parse", _both_tracks_accept)
    ok, violations, _warnings = validate_ptrade_portability(code)
    assert ok is False
    assert any(
        v.rule_id == "PORTABILITY-SYNTAX"
        and v.severity == "BLOCK"
        and "JoinedStr" in v.message
        and "3.5" in v.message
        for v in violations
    ), [str(v) for v in violations]


@pytest.mark.parametrize(
    "canary_index,expectation_index",
    [(0, 2), (0, 3), (1, 2), (1, 3)],
)
def test_f2_capability_canary_reversal_fails_closed(
    monkeypatch, canary_index, expectation_index
):
    canaries = [list(item) for item in vp._SYNTAX_CAPABILITY_CANARIES]
    canaries[canary_index][expectation_index] = not canaries[canary_index][
        expectation_index
    ]
    monkeypatch.setattr(
        vp, "_SYNTAX_CAPABILITY_CANARIES", [tuple(item) for item in canaries]
    )
    ok, reason = vp._syntax_capability_check()
    assert ok is False, canaries
    assert "canary" in reason
    valid_ok, violations, _warnings = validate_ptrade_portability("x = 1\n")
    assert valid_ok is False
    assert any(
        v.rule_id == "PORTABILITY-SYNTAX"
        and v.severity == "BLOCK"
        and "capability probe failed" in v.message
        for v in violations
    ), [str(v) for v in violations]


def test_f2_host_below_311_fails_closed(monkeypatch):
    monkeypatch.setattr(vp, "sys", types.SimpleNamespace(version_info=(3, 10, 9)))
    ok, reason = vp._syntax_capability_check()
    assert ok is False
    assert "below required" in reason
    valid_ok, violations, _warnings = validate_ptrade_portability("x = 1\n")
    assert valid_ok is False
    assert any(
        v.rule_id == "PORTABILITY-SYNTAX"
        and v.severity == "BLOCK"
        and "capability probe failed" in v.message
        for v in violations
    ), [str(v) for v in violations]


def test_slippage_default_difference_doc_vs_local_and_explicit_only():
    docs_line = read_repo_line(
        "knowledge/platform/ptrade/01-API文档主页/001-page.md", 1324
    )
    assert "默认滑点比例为0.1" in docs_line
    assert "委托价格±委托价格*slippage(float)/2" in docs_line
    assert_line_contains("docs/strategy_toolbox.md", 89, "set_slippage(slippage=0.1)")

    sig = inspect.signature(PtradeAPI.set_slippage)
    assert sig.parameters["slippage"].default == 0.0
    assert TradeCost().slippage_rate == 0.0
    assert DEFAULT_TRADE_COST.slippage_rate == 0.0

    api = PtradeAPI()
    engine = types.SimpleNamespace(cost=TradeCost())
    api._engine = engine
    api.set_slippage()  # local default: no explicit platform 0.1 is injected
    assert engine.cost.slippage_rate == 0.0
    api.set_slippage(0.1)
    assert engine.cost.slippage_rate == 0.1
    api.set_fixed_slippage(0.02)
    assert engine.cost.fixed_slippage == 0.02
    assert engine.cost.slippage_rate == 0.0

    result = make_synthetic_result(
        doc_default_slippage="0.1",
        local_default_slippage=0.0,
        explicit_set_slippage=engine.cost.fixed_slippage,
        explicit_ratio_only=True,
        default_changed=False,
    )
    assert_synthetic_smoke(result)


def test_fee_boundary_probe_stamp_switch_and_shared_cost_model():
    holder = types.SimpleNamespace(cost=TradeCost())
    assert BacktestEngine._stamp_tax_rate(holder, "2023-08-27") == 0.001
    assert BacktestEngine._stamp_tax_rate(holder, "2023-08-28") == 0.0005
    assert BacktestEngine._stamp_tax_rate(holder, "2023-08-28 09:30:00") == 0.0005

    model = SharedCostModel()
    assert model.commission_rate == 0.00035
    assert model.commission_min == 5.0
    assert model.stamp_tax == 0.001
    assert model.transfer_fee == 0.00001
    assert model.slippage_ratio == 0.0
    assert model.apply_slippage(10.0, "buy") == 10.0
    assert model.calc_commission(100.0) == 5.0
    assert model.calc_commission(100000.0) == 35.0
    assert model.calc_stamp_tax(10000.0, "buy") == 0.0
    assert model.calc_stamp_tax(10000.0, "sell") == 10.0
    assert model.calc_transfer_fee(10000.0, "510300.SH") == 0.1
    assert model.calc(10.0, 100, "buy") == (10.0, 5.01)

    result = make_synthetic_result(
        boundary="fees",
        stamp_before_switch=0.001,
        stamp_after_switch=0.0005,
        min_commission=5.0,
        local_default_slippage=0.0,
    )
    assert_synthetic_smoke(result)
