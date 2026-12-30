# -*- coding: utf-8 -*-
"""SPEC-CONV-EDGE-001/005 source lookahead counterexamples and whitelist boundary."""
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
    return data, source, card


@pytest.mark.xfail(
    strict=True,
    reason=(
        "GAP-CONV-09/AC-CONV-EDGE-05: orchestrator.py:413-654 orchestrate_source "
        "never calls scan_lookahead; source product returns PARTIAL/NOT_RUN on "
        "a known lookahead sample; wiring + get_index_day_bar-only whitelist in C3"
    ),
)
def test_gap_conv_09_orchestrate_source_must_block_lookahead(lookahead_run):
    """strict xfail: GAP-CONV-09 / AC-CONV-EDGE-05.

    orchestrator.py:276 wires scan_lookahead only in the spec path; lines
    413-654 (orchestrate_source) never invoke scan_lookahead. Current source
    path returns PARTIAL/STATIC_VALIDATED with timing=NOT_RUN even though the
    independent scan_lookahead BLOCKs the same code. C3 must wire the source
    conversion product through scan_lookahead and maintain an explicit
    whitelist for get_index_day_bar's documented include=True shim only.
    """
    data, _source, card = lookahead_run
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


def test_source_lookahead_current_counterexample_pins_gap(lookahead_run):
    data, _source, card = lookahead_run
    assert_synthetic_smoke(data)
    ok, violations, _warnings = scan_lookahead(_fake_ir(), data["source_code"])
    assert ok is False
    assert data["expected_scan_rule"] in [v.rule_id for v in violations]

    assert card["validation"]["timing"] == data["expected_current_timing"]
    assert card["status"] == data["expected_current_status"]
    assert card["status"] != "BLOCKED"

    source_segment = "\n".join(
        read_repo_text("quantstudio/strategy_compiler/orchestrator.py").splitlines()[
            412:654
        ]
    )
    assert "scan_lookahead" not in source_segment
    assert_line_contains("quantstudio/strategy_compiler/orchestrator.py", 276, "scan_lookahead")
    synthetic = make_synthetic_result(
        case="source_lookahead_counterexample",
        independent_scan_blocked=True,
        current_timing=card["validation"]["timing"],
        current_status=card["status"],
        scan_rule=data["expected_scan_rule"],
    )
    assert_synthetic_smoke(synthetic)


def test_get_index_day_bar_include_true_whitelist_boundary_current_gap():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    source_import = read_repo_text("quantstudio/strategy_compiler/source_import.py")
    assert_line_contains(
        "quantstudio/strategy_compiler/source_import.py", 5611, "def get_index_day_bar"
    )
    assert_line_contains(
        "quantstudio/strategy_compiler/source_import.py", 5637, "include=True"
    )
    scanner = read_repo_text(
        "quantstudio/strategy_compiler/validators/scan_lookahead.py"
    )
    # Current gap: the scanner has no get_index_day_bar whitelist concept. A
    # source call with include=True is blocked outside the completed-daily
    # handle_data shape, so C3 must keep the documented shim as the only
    # explicit exception (no broad include=True pass-through).
    assert "get_index_day_bar" not in scanner
    assert "白名单" not in scanner and "whitelist" not in scanner.lower()
    simulated = (
        "def before_trading_start(context, data):\n"
        "    x = get_history(2, '1d', fq='pre', include=True)\n"
    )
    ok, violations, _ = scan_lookahead(_fake_ir(), simulated)
    assert ok is False
    assert "DATALOAD-NO-INCLUDE-TRUE" in [v.rule_id for v in violations]
    assert "include=True" in source_import

    sig = inspect.signature(PtradeAPI.get_history)
    assert sig.parameters["include"].default is False
    assert_line_contains("quantstudio/backtest/ptrade_api.py", 1493, "include=False")

    synthetic = make_synthetic_result(
        case="get_index_day_bar_include_true_boundary",
        shim_line=5637,
        shim_exception_documented=True,
        scanner_has_whitelist=False,
        generic_include_true_blocked=True,
        ptrade_get_history_default_include=False,
    )
    assert_synthetic_smoke(synthetic)
