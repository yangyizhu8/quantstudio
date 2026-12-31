# -*- coding: utf-8 -*-
"""SPEC-CONV-EDGE-001 / AC-CONV-EDGE-01/05 source lookahead counterexamples and whitelist boundary."""
from __future__ import annotations

import inspect
import json
import types
from pathlib import Path

import pytest

from quantstudio.backtest.ptrade_api import PtradeAPI
from quantstudio.strategy_compiler import orchestrator
from quantstudio.strategy_compiler.validators.scan_lookahead import scan_lookahead
from tests.item172_c2_p0._helpers import (
    assert_line_contains,
    assert_synthetic_smoke,
    load_fixture,
    make_synthetic_result,
    read_repo_line,
    read_repo_text,
)

FIXTURE = "source_lookahead_case.json"


def _fake_ir(
    bar_freq: str = "1d",
    execution_clock: str = "current_bar",
    cutoff: str = "T-close",
    market_data_frequency: str = "1d",
):
    return types.SimpleNamespace(
        engine_profile={"bar_frequency": bar_freq},
        time_model={
            "execution_clock": execution_clock,
            "signal_data_cutoff": cutoff,
            "market_data_frequency": market_data_frequency,
        },
        nodes=[],
    )


def _issuer(result) -> list[str]:
    return [v.rule_id for v in result[1]]


def test_scan_lookahead_blocks_before_trading_start_current_bar_data():
    code = (
        "def before_trading_start(context, data):\n"
        "    x = data['510300.SH'].close\n"
        "    return x\n"
    )
    result = scan_lookahead(_fake_ir(), code)
    assert result[0] is False
    assert "DATALOAD-PIT-PREVIOUS-DATE" in _issuer(result)
    synthetic = make_synthetic_result(
        case="before_trading_start_same_day_close",
        blocked=True,
        rule_ids=sorted(_issuer(result)),
    )
    assert_synthetic_smoke(synthetic)


@pytest.mark.parametrize(
    "code",
    [
        "def before_trading_start(context, data):\n"
        "    x = get_history(2, '1d', fq='pre', include=True)\n",
        "def handle_data(context, data):\n"
        "    x = get_history(2, '1d', include=True)\n",
    ],
)
def test_scan_lookahead_blocks_include_true_outside_allowed_daily_shape(code):
    result = scan_lookahead(_fake_ir(), code)
    assert result[0] is False
    assert "DATALOAD-NO-INCLUDE-TRUE" in _issuer(result)


def test_scan_lookahead_allows_only_documented_completed_daily_include_true():
    allowed = (
        "def handle_data(context, data):\n"
        "    x = get_history(2, '1d', fq='pre', include=True)\n"
    )
    result = scan_lookahead(_fake_ir(bar_freq="1d"), allowed)
    assert result[0] is True
    assert result[1] == []
    blocked_minute = (
        "def handle_data(context, data):\n"
        "    x = get_history(2, '1d', fq='pre', include=True)\n"
    )
    minute_result = scan_lookahead(_fake_ir(bar_freq="1m"), blocked_minute)
    assert minute_result[0] is False
    assert "DATALOAD-NO-INCLUDE-TRUE" in _issuer(minute_result)


def test_scan_lookahead_blocks_fundamentals_current_date():
    code = (
        "def handle_data(context, data):\n"
        "    x = get_fundamentals('valuation', date=context.current_date)\n"
    )
    result = scan_lookahead(_fake_ir(), code)
    assert result[0] is False
    assert "DATALOAD-PIT-ANN-DATE" in _issuer(result)


def test_source_minute_get_history_without_include_false_blocks_item9():
    ctx = {
        "origin": "source_import",
        "profile": "minute-bar-v1",
        "lifecycle": "handle_data+close_run_daily",
    }
    negative = (
        "def handle_data(context, data):\n"
        "    bar = get_history(10, '1m', security_list=['000001.SZ'], field='close')\n"
    )
    ok_neg, violations, _ = scan_lookahead(None, negative, source_context=ctx)
    assert ok_neg is False
    assert [v.rule_id for v in violations] == ["INDICATOR-NO-FUTURE-BAR"]
    assert all(v.severity == "BLOCK" for v in violations)
    positive = (
        "def handle_data(context, data):\n"
        "    bar = get_history(10, '1m', security_list=['000001.SZ'], field='close', include=False)\n"
    )
    ok_pos, pos_violations, _ = scan_lookahead(None, positive, source_context=ctx)
    assert ok_pos is True
    assert pos_violations == []


def test_source_minute_item9_orchestrate_source_blocks_no_artifacts(tmp_path):
    source = tmp_path / "minute_item9_probe.py"
    source.write_text(
        "def initialize(context):\n"
        "    g.ready = True\n\n"
        "def handle_data(context, data):\n"
        "    bar = get_history(10, '1m', security_list=['000001.SZ'], field='close')\n"
        "    order_target_value('510300.SH', 10000)\n",
        encoding="utf-8",
    )
    card = orchestrator.orchestrate_source(
        str(source),
        start="2026-01-05",
        end="2026-01-06",
        out_dir=tmp_path / "out",
        run_smoke=False,
        target="dual",
        engine_profile="minute-bar-v1",
    )
    assert card["validation"]["timing"] == "BLOCKED"
    assert card["status"] == "BLOCKED"
    assert card["profile"]["execution_status"] == "BLOCKED"
    assert card["artifacts"] == []
    assert any(
        "INDICATOR-NO-FUTURE-BAR" in k for k in card["known_limitations"]
    )
    out_dir = tmp_path / "out" / source.stem
    assert (out_dir / "run_card.json").is_file()
    assert not list(out_dir.glob("*_ptrade.py"))


@pytest.fixture(scope="module")
def lookahead_run(tmp_path_factory):
    data = load_fixture(FIXTURE)
    base = tmp_path_factory.mktemp("item172_lookahead")
    source = base / "item172_lookahead_probe.py"
    source.write_text(data["source_code"], encoding="utf-8")
    card = orchestrator.orchestrate_source(
        str(source),
        start="2026-01-05",
        end="2026-01-06",
        out_dir=base / "out",
        run_smoke=False,
        target="dual",
    )
    return data, source, card, base


def test_gap_conv_09_orchestrate_source_must_block_lookahead(lookahead_run):
    """GAP-CONV-09 / AC-CONV-EDGE-05 (post-fix)."""
    data, source, card, base = lookahead_run
    synthetic = make_synthetic_result(
        card_status=card.get("status"),
        timing=card.get("validation", {}).get("timing"),
        gap="GAP-CONV-09",
    )
    assert_synthetic_smoke(synthetic)
    assert card["validation"]["timing"] == "BLOCKED", (
        "GAP-CONV-09: orchestrate_source did not route source product through "
        "scan_lookahead (expected timing=BLOCKED, got NOT_RUN)"
    )
    assert card["status"] == "BLOCKED"
    assert card["profile"]["execution_status"] == "BLOCKED"
    assert card["artifacts"] == []
    kls = "\n".join(card["known_limitations"])
    assert "DATALOAD-PIT-PREVIOUS-DATE" in kls
    assert "PORTABILITY-SYNTAX" not in kls
    out_dir = base / "out" / source.stem.replace("_quantstudio", "")
    assert (out_dir / "run_card.json").is_file()
    assert not list(out_dir.glob("*_ptrade.py"))


def test_source_lookahead_current_counterexample_pins_gap(lookahead_run):
    data, _source, card, _base = lookahead_run
    assert_synthetic_smoke(data)
    # Fixture lines 7-8 stay as preserved pre-fix facts only.
    assert data["expected_current_timing"] == "NOT_RUN"
    assert data["expected_current_status"] == "PARTIAL"
    ok, violations, _warnings = scan_lookahead(
        None,
        data["source_code"],
        source_context={
            "origin": "source_import",
            "profile": "daily-bar-v1",
            "lifecycle": "handle_data+close_run_daily",
        },
    )
    assert ok is False
    rule_ids = sorted({v.rule_id for v in violations})
    assert rule_ids == [data["expected_scan_rule"]], rule_ids
    assert "DATALOAD-PIT-PREVIOUS-DATE" in rule_ids

    assert card["validation"]["timing"] == "BLOCKED"
    assert card["status"] == "BLOCKED"
    assert card["profile"]["execution_status"] == "BLOCKED"
    kls = "\n".join(card["known_limitations"])
    assert "DATALOAD-PIT-PREVIOUS-DATE" in kls
    assert "PORTABILITY-SYNTAX" not in kls

    orchestrator_src = read_repo_text(
        "quantstudio/strategy_compiler/orchestrator.py"
    )
    assert "scan_lookahead" in orchestrator_src
    synthetic = make_synthetic_result(
        case="source_lookahead_counterexample",
        independent_scan_blocked=True,
        current_timing=card["validation"]["timing"],
        current_status=card["status"],
        scan_rule=data["expected_scan_rule"],
    )
    assert_synthetic_smoke(synthetic)


def test_gap_conv_09_qmt_target_also_blocks_lookahead(tmp_path):
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    source = tmp_path / "item172_qmt_lookahead_probe.py"
    source.write_text(data["source_code"], encoding="utf-8")
    card = orchestrator.orchestrate_source(
        str(source),
        start="2026-01-05",
        end="2026-01-06",
        out_dir=tmp_path / "out",
        run_smoke=False,
        target="qmt",
    )
    assert card["validation"]["timing"] == "BLOCKED"
    assert card["status"] == "BLOCKED"
    assert card["profile"]["execution_status"] == "BLOCKED"
    assert card["artifacts"] == []
    assert any(
        "DATALOAD-PIT-PREVIOUS-DATE" in k for k in card["known_limitations"]
    )
    out_dir = tmp_path / "out" / source.stem
    assert (out_dir / "run_card.json").is_file()
    assert not list(out_dir.rglob("*_qmt.py"))


def _convert_index_day_source(tmp_path):
    src = tmp_path / "idx_probe.py"
    src.write_text(
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    g.ready = True\n\n"
        "def handle_data(context, data):\n"
        "    idx = get_index_day_bar('000001.SS', count=2, fields=['pctChg'])\n"
        "    if idx is not None:\n"
        "        order_target_value('510300.SS', 10000)\n",
        encoding="utf-8",
    )
    from quantstudio.strategy_compiler.source_import import convert_source

    result = convert_source(
        str(src),
        strategy_id="idx_probe",
        verbose=False,
        engine_profile="daily-bar-v1",
    )
    assert result.errors == []
    return src, result.converted_code


def test_get_index_day_bar_include_true_whitelist_boundary_current_gap(tmp_path):
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    source_import = read_repo_text("quantstudio/strategy_compiler/source_import.py")
    assert_line_contains(
        "quantstudio/strategy_compiler/source_import.py", 6554, "def get_index_day_bar"
    )
    assert_line_contains(
        "quantstudio/strategy_compiler/source_import.py", 6580, "include=True"
    )
    scanner = read_repo_text(
        "quantstudio/strategy_compiler/validators/scan_lookahead.py"
    )
    assert "get_index_day_bar" in scanner
    assert "白名单" in scanner or "whitelist" in scanner.lower()

    src, converted = _convert_index_day_source(tmp_path)
    assert "# [qs-import-generated]" in converted
    assert "def get_index_day_bar" in converted
    daily_ctx = {
        "origin": "source_import",
        "profile": "daily-bar-v1",
        "lifecycle": "handle_data+close_run_daily",
    }
    ok_pos, pos_violations, _warnings = scan_lookahead(
        None, converted, source_context=daily_ctx
    )
    assert ok_pos is True, [str(v) for v in pos_violations]
    assert pos_violations == []

    # Real orchestrate_source positive: only documented shim include=True is
    # allowed in the daily close handle_data lifecycle; timing check now RUNS.
    card = orchestrator.orchestrate_source(
        str(src),
        start="2026-01-05",
        end="2026-01-06",
        out_dir=tmp_path / "out",
        run_smoke=False,
        target="dual",
        engine_profile="daily-bar-v1",
    )
    assert card["status"] in ("PASS", "PARTIAL"), card["status"]
    assert card["validation"]["timing"] == "PASS"
    assert any(
        a.get("name", "").endswith("_ptrade.py") for a in card["artifacts"]
    )

    negative_cases = {
        "user_same_name": (
            "def get_index_day_bar(security, count=1, fields=None):\n"
            "    return get_history(count, frequency='1d', "
            "field=['open'], security_list=[security], fq='pre', include=True)\n"
            "\ndef handle_data(context, data):\n"
            "    get_index_day_bar('000001.SS', 2)\n"
        ),
        "alias_bypass": (
            "def handle_data(context, data):\n"
            "    gh = get_history\n"
            "    gh(2, '1d', fq='pre', include=True)\n"
        ),
        "ordinary_call": (
            "def handle_data(context, data):\n"
            "    x = get_history(2, '1d', fq='pre', include=True)\n"
        ),
        "dynamic_unknown": (
            "def handle_data(context, data):\n"
            "    fn = globals()['get_history']\n"
            "    fn(2, '1d', fq='pre', include=True)\n"
        ),
        "window_out_of_range": (
            "def handle_data(context, data):\n"
            "    x = get_index_day_bar('000001.SS', count=300)\n"
        ),
    }
    for name, code in negative_cases.items():
        ok_neg, violations, _ = scan_lookahead(
            None, code, source_context=daily_ctx
        )
        assert ok_neg is False, name
        assert any(
            v.rule_id == "DATALOAD-NO-INCLUDE-TRUE" and v.severity == "BLOCK"
            for v in violations
        ), (name, [str(v) for v in violations])

    # Minute profile denies the shim whitelist.
    ok_minute, minute_violations, _ = scan_lookahead(
        None,
        converted,
        source_context=dict(daily_ctx, profile="minute-bar-v1"),
    )
    assert ok_minute is False
    assert any(
        v.rule_id == "DATALOAD-NO-INCLUDE-TRUE" for v in minute_violations
    )

    # Premarket / before_trading_start reachability denies the whitelist.
    premarket_code = converted + (
        "\ndef before_trading_start(context, data):\n"
        "    return get_index_day_bar('000001.SS', count=2)\n"
    )
    ok_pre, pre_violations, _ = scan_lookahead(
        None, premarket_code, source_context=daily_ctx
    )
    assert ok_pre is False
    assert any(
        v.rule_id == "DATALOAD-NO-INCLUDE-TRUE" for v in pre_violations
    )

    # Redefinition of the injected shim name invalidates the whitelist.
    redefined_code = converted + (
        "\ndef get_index_day_bar(security, count=1, fields=None):\n"
        "    return get_history(count, frequency='1d', field=['open'], "
        "security_list=[security], fq='pre', include=True)\n"
    )
    ok_red, red_violations, _ = scan_lookahead(
        None, redefined_code, source_context=daily_ctx
    )
    assert ok_red is False
    assert any(
        v.rule_id == "DATALOAD-NO-INCLUDE-TRUE" for v in red_violations
    )

    # before_trading_start data read remains independently blocked.
    simulated = (
        "def before_trading_start(context, data):\n"
        "    x = get_history(2, '1d', fq='pre', include=True)\n"
    )
    ok_sim, sim_violations, _ = scan_lookahead(
        None, simulated, source_context=daily_ctx
    )
    assert ok_sim is False
    assert "DATALOAD-NO-INCLUDE-TRUE" in [v.rule_id for v in sim_violations]

    ok_data, data_violations, _ = scan_lookahead(
        None, data["source_code"], source_context=daily_ctx
    )
    assert ok_data is False
    assert "DATALOAD-PIT-PREVIOUS-DATE" in [
        v.rule_id for v in data_violations
    ]

    # Missing/unknown source context fails closed with an UNKNOWN reason.
    ok_unknown, unknown_violations, _ = scan_lookahead(
        None,
        converted,
        source_context={
            "origin": "source_import",
            "profile": "daily-bar-v1",
            "lifecycle": "",
        },
    )
    assert ok_unknown is False
    assert "DATALOAD-TIMING-UNKNOWN" in [
        v.rule_id for v in unknown_violations
    ]
    assert any("UNKNOWN" in v.message for v in unknown_violations)

    assert "include=True" in source_import

    sig = inspect.signature(PtradeAPI.get_history)
    assert sig.parameters["include"].default is False
    assert_line_contains("quantstudio/backtest/ptrade_api.py", 1493, "include=False")

    synthetic = make_synthetic_result(
        case="get_index_day_bar_include_true_boundary",
        shim_line=6580,
        shim_exception_documented=True,
        scanner_has_whitelist=True,
        generic_include_true_blocked=True,
        injected_shim_daily_positive=True,
        minute_and_premarket_negative=True,
        ptrade_get_history_default_include=False,
    )
    assert_synthetic_smoke(synthetic)
