# -*- coding: utf-8 -*-
"""PTrade C2-P0 dual-track syntax / feature_version / slippage default tests."""
from __future__ import annotations

import inspect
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


@pytest.mark.xfail(
    strict=True,
    reason=(
        "GAP-CONV-01/AC-CONV-EDGE-04: validate_ptrade_portability.py:435 "
        "only ast.parse(code) (no feature_version); 3.5/3.11 dual-track "
        "grammar gate required in C3"
    ),
)
@pytest.mark.parametrize(
    "case_id",
    [
        "fstring_py35_incompatible",
        "walrus_py35_incompatible",
        "match_py35_incompatible",
    ],
)
def test_gap_conv_01_validator_must_reject_py35_syntax(case_id):
    """strict xfail: GAP-CONV-01 / AC-CONV-EDGE-04 / AC-CONV-FIXTURE-01/02.

    validate_ptrade_portability.py:435 only calls ``ast.parse(code)`` without
    ``feature_version``; it therefore accepts Python 3.6/3.8/3.10 syntax while
    the PTrade python3.5 track must reject it. C3 must add 3.5/3.11 dual-track
    parsing; C2 only records this pre-fix counterexample.
    """
    data = load_fixture(FIXTURE)
    case = next(c for c in data["syntax_cases"] if c["case_id"] == case_id)
    # Independent expectation computed here, not derived from the validator.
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


def test_gap_conv_01_current_counterexample_pins_pre_fix_behavior():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    src = read_repo_text(
        "quantstudio/strategy_compiler/validators/validate_ptrade_portability.py"
    )
    assert "feature_version" not in src
    assert "tree = ast.parse(code)" in src
    for case in data["syntax_cases"]:
        if case["py35_ok"]:
            continue
        ok35, _ = feature_version_parse(case["code"], (3, 5))
        assert ok35 is False
        ok, _violations, _warnings = validate_ptrade_portability(case["code"])
        assert ok is True, case["case_id"]
        result = make_synthetic_result(
            case_id=case["case_id"],
            feature_version_present=False,
            independent_py35_ok=ok35,
            current_validator_accepts=ok,
            gap_disclosed=True,
        )
        assert_synthetic_smoke(result)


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
