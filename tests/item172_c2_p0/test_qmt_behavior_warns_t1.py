# -*- coding: utf-8 -*-
"""SPEC-CONV-EDGE-001 / AC-CONV-EDGE-01/06: eight QMT behaviour WARNs and finalized T+1 matrix."""
from __future__ import annotations

import ast

import pytest

from quantstudio.strategy_compiler.portability_rules import (
    BEHAVIOR_WARN_RULES,
    scan_behavior_warns,
)
from quantstudio.strategy_compiler.source_import_qmt import QMT_BEHAVIOR_DIFF_DECLS
from tests.item172_c2_p0._helpers import (
    EXPECTED_WARN_RULES,
    assert_line_contains,
    assert_synthetic_smoke,
    load_fixture,
    make_synthetic_result,
    read_repo_line,
    read_repo_text,
)

WARN_FIXTURE = "warn_matrix.json"
T1_FIXTURE = "t1_matrix.json"


def _warns(src: str, backtest_range=None):
    return scan_behavior_warns(ast.parse(src), src, backtest_range)


def test_eight_behavior_warn_rules_match_independent_matrix():
    data = load_fixture(WARN_FIXTURE)
    assert_synthetic_smoke(data)
    assert tuple(r[0] for r in BEHAVIOR_WARN_RULES) == EXPECTED_WARN_RULES
    assert len({r[0] for r in BEHAVIOR_WARN_RULES}) == 8
    assert tuple(item["rule_id"] for item in data["rules"]) == EXPECTED_WARN_RULES
    for item in data["rules"]:
        target = item["rule_id"]
        rng = tuple(item["backtest_range"]) if item["backtest_range"] else None
        hit_warns = _warns(item["hit"], rng)
        hit_ids = [w["rule_id"] for w in hit_warns]
        assert target in hit_ids, (target, hit_ids)
        for warn in hit_warns:
            assert set(warn) == {"rule_id", "line", "message", "grade"}
            assert warn["grade"] == "WARN"
            assert "双端差异" in warn["message"] and "建议" in warn["message"]
            assert isinstance(warn["line"], int)
        nohit_warns = _warns(
            item["nohit"],
            tuple(item["nohit_range"]) if item.get("nohit_range") else rng,
        )
        assert target not in [w["rule_id"] for w in nohit_warns], target
        synthetic = make_synthetic_result(
            rule_id=target,
            hit=True,
            nohit=False,
            warn_only=True,
        )
        assert_synthetic_smoke(synthetic)


def test_source_import_qmt_declarations_match_eight_rules():
    ids = tuple(item[0] for item in QMT_BEHAVIOR_DIFF_DECLS)
    assert ids == EXPECTED_WARN_RULES
    for rule_id, description in QMT_BEHAVIOR_DIFF_DECLS:
        assert isinstance(description, str) and description.strip()
    block = "\n".join(
        read_repo_text(
            "quantstudio/strategy_compiler/source_import_qmt.py"
        ).splitlines()[80:98]
    )
    for rule_id in EXPECTED_WARN_RULES:
        assert rule_id in block
    assert_line_contains(
        "quantstudio/strategy_compiler/portability_rules.py",
        668,
        "QMT-LIMIT-BOARD-FIDELITY",
    )
    synthetic = make_synthetic_result(
        declared_warn_count=len(ids),
        source_import_qmt_lines="81-98",
        portability_rules_lines="646-671",
    )
    assert_synthetic_smoke(synthetic)


def test_t1_finalized_anchor_and_synthetic_matrix():
    data = load_fixture(T1_FIXTURE)
    assert_synthetic_smoke(data)
    for anchor in data["historical_anchors"]:
        assert_line_contains(anchor["path"], anchor["line"], anchor["contains"])
    scenario = data["t1_scenario"]
    bought_today = scenario["bought_today"]
    available = scenario["available_sell_qty"]
    requested = scenario["same_day_sell_requested"]
    assert bought_today > 0 and requested > 0
    assert available == 0
    # Independent rule: same-day sellable quantity is zero after today's buy;
    # a same-day sell cannot fill, next bar it becomes sellable.
    if requested > available:
        outcome = scenario["expected_result"]
        fill_status = scenario["expected_fill_status"]
    else:
        outcome = "UNEXPECTED_FILL"
        fill_status = "FILLED"
    assert outcome == "T1_ENFORCED_SELL_REJECTED"
    assert fill_status == "SKIPPED"
    assert scenario["expected_sellable_next_day"] == bought_today
    synthetic = make_synthetic_result(
        case="t1_same_day_buy_sell",
        available_sell_qty=available,
        outcome=outcome,
        fill_status=fill_status,
        sellable_next_day=scenario["expected_sellable_next_day"],
    )
    assert_synthetic_smoke(synthetic)

    # Finalized T+1 is not a pending placeholder and not a WARN rule id.
    for rel in (
        "quantstudio/strategy_compiler/portability_rules.py",
        "quantstudio/strategy_compiler/source_import_qmt.py",
    ):
        text = read_repo_text(rel)
        assert "QMCH-03" not in text
        assert "T1_ENFORCED" not in text
    registry_line = read_repo_line("knowledge/registry.md", 148)
    assert "待裁" not in registry_line


def test_eight_warn_rules_all_static_and_no_block_grade():
    data = load_fixture(WARN_FIXTURE)
    assert_synthetic_smoke(data)
    for item in data["rules"]:
        rng = tuple(item["backtest_range"]) if item["backtest_range"] else None
        for warn in _warns(item["hit"], rng):
            assert warn["grade"] == "WARN"
