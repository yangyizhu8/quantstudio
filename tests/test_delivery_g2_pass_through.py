# -*- coding: utf-8 -*-
"""RFP-M2-007 (M2-S6): 卡 01 G2 消费层只读适配与双字段透传契约验收单测（T7-01–T7-17）。"""
from __future__ import annotations

import ast
import copy
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quantstudio.delivery import stats
from quantstudio.delivery.g2_pass_through import (
    CONTRACT_VERSION,
    VALID_APPLICABILITY_STATUSES,
    VALID_DISPLAY_CLOUD_COMPARISONS,
    VALID_RAW_CLOUD_COMPARISONS,
    VALID_VERSION_CONSISTENCIES,
    project_cloud_comparison_item,
    project_diagnose_sync_result,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_key(table: str = "stock_basic", *, source: str = "mcp", freq: str = "daily") -> tuple:
    return ("mcp_only", source, table, freq, "gen1", "cut1", "Asia/Shanghai")


def _make_item(
    table: str = "stock_basic",
    *,
    cloud_comparison: object = "UNKNOWN",
    health: str = "OK",
    reason_codes: list[str] | None = None,
    task: str = "task_a",
    key: object | None = None,
) -> dict:
    return {
        "task": task,
        "key": _make_key(table) if key is None else key,
        "cloud_latest": None,
        "cloud_comparison": cloud_comparison,
        "health": health,
        "reason_codes": [] if reason_codes is None else list(reason_codes),
    }


def _make_diagnosis(items: list[dict]) -> dict:
    return {
        "items": items,
        "scope": {"inventory_status": "ENUMERATED", "watermarks": []},
        "reads": {"attempts": len(items), "stopped": None},
    }


# T7-01: G2 核心场景（cloud_applicable=False + raw="UNKNOWN"）
@pytest.mark.parametrize("via", ["policy", "applicability_rules"])
def test_t7_01_g2_not_applicable_with_raw_unknown(via: str) -> None:
    item = _make_item("stock_basic", cloud_comparison="UNKNOWN")
    if via == "policy":
        proj = project_cloud_comparison_item(
            item,
            policy={"tables": {"stock_basic": {"cloud_applicable": False}}},
        )
    else:
        proj = project_cloud_comparison_item(
            item,
            applicability_rules={_make_key("stock_basic"): False},
        )
    assert proj["contract_version"] == CONTRACT_VERSION
    assert proj["raw_cloud_comparison"] == "UNKNOWN"
    assert proj["cloud_applicable"] is False
    assert proj["cloud_applicability_status"] == "NOT_APPLICABLE"
    assert proj["display_cloud_comparison"] == "NOT_APPLICABLE"
    assert proj["footnote_code"] == "G2_NOT_APPLICABLE_RAW_UNKNOWN"
    assert proj["footnote_zh"] and "UNKNOWN" in proj["footnote_zh"]
    assert proj["diagnostic_notes"] == ()


# T7-02: 正常适用已比较场景（EQUAL / NEWER / OLDER）
@pytest.mark.parametrize("raw_val", ["EQUAL", "NEWER", "OLDER"])
def test_t7_02_applicable_compared_values(raw_val: str) -> None:
    item = _make_item("stock_daily", cloud_comparison=raw_val)
    proj = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_daily": {"cloud_applicable": True}}},
    )
    assert proj["cloud_applicable"] is True
    assert proj["cloud_applicability_status"] == "APPLICABLE"
    assert proj["raw_cloud_comparison"] == raw_val
    assert proj["display_cloud_comparison"] == raw_val
    assert proj["footnote_code"] is None
    assert proj["footnote_zh"] is None
    assert proj["diagnostic_notes"] == ()


# T7-03: 真适用但结果未知（strictly distinct from T7-01）
def test_t7_03_applicable_with_unknown_distinguished_from_g2() -> None:
    item = _make_item("stock_daily", cloud_comparison="UNKNOWN")
    proj = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_daily": {"cloud_applicable": True}}},
    )
    assert proj["raw_cloud_comparison"] == "UNKNOWN"
    assert proj["cloud_applicable"] is True
    assert proj["cloud_applicability_status"] == "APPLICABLE"
    assert proj["display_cloud_comparison"] == "UNKNOWN"
    assert proj["footnote_code"] == "CLOUD_COMPARISON_UNKNOWN_WHILE_APPLICABLE"
    assert proj["footnote_zh"] and "UNKNOWN" in proj["footnote_zh"]


# T7-04: 规则不适用却出现比较值冲突（保留原值，显式 CONFLICT）
@pytest.mark.parametrize("raw_val", ["EQUAL", "NEWER", "OLDER"])
def test_t7_04_not_applicable_with_compared_value_is_conflict(raw_val: str) -> None:
    item = _make_item("trade_cal", cloud_comparison=raw_val)
    proj = project_cloud_comparison_item(
        item,
        policy={"tables": {"trade_cal": {"cloud_applicable": False}}},
    )
    assert proj["raw_cloud_comparison"] == raw_val
    assert proj["cloud_applicable"] is False
    assert proj["cloud_applicability_status"] == "NOT_APPLICABLE"
    assert proj["display_cloud_comparison"] == "CONFLICT"
    assert proj["footnote_code"] == "G2_NOT_APPLICABLE_RAW_COMPARED_CONFLICT"


# T7-05: 规则源或目标表缺失 -> UNKNOWN
def test_t7_05_missing_rule_source_or_table_is_unknown() -> None:
    item = _make_item("stock_basic", cloud_comparison="EQUAL")
    p_none = project_cloud_comparison_item(item, policy=None, applicability_rules=None)
    assert p_none["cloud_applicable"] is None
    assert p_none["cloud_applicability_status"] == "UNKNOWN"
    assert p_none["display_cloud_comparison"] == "UNKNOWN"
    assert p_none["raw_cloud_comparison"] == "EQUAL"
    assert p_none["rule_source"] == "missing"
    assert p_none["footnote_code"] == "APPLICABILITY_RULE_UNRESOLVED"
    assert "RULE_SOURCE_MISSING" in p_none["diagnostic_notes"]

    p_tbl = project_cloud_comparison_item(item, policy={"tables": {}})
    assert p_tbl["cloud_applicable"] is None
    assert p_tbl["cloud_applicability_status"] == "UNKNOWN"
    assert "RULE_MISSING" in p_tbl["diagnostic_notes"]


# T7-06: 显式缺键与非严格 bool 值 -> UNKNOWN（绝不默认 True）
@pytest.mark.parametrize("bad_val", ["false", "true", 0, 1, None])
def test_t7_06_missing_key_or_non_strict_bool_is_unknown(bad_val: object) -> None:
    item = _make_item("stock_basic", cloud_comparison="UNKNOWN")
    proj_missing_key = project_cloud_comparison_item(item, policy={"tables": {"stock_basic": {}}})
    assert proj_missing_key["cloud_applicable"] is None
    assert proj_missing_key["cloud_applicability_status"] == "UNKNOWN"
    assert "APPLICABILITY_KEY_MISSING" in proj_missing_key["diagnostic_notes"]

    proj_bad_type = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": bad_val}}},
    )
    assert proj_bad_type["cloud_applicable"] is None
    assert proj_bad_type["cloud_applicability_status"] == "UNKNOWN"
    assert "INVALID_APPLICABILITY_TYPE" in proj_bad_type["diagnostic_notes"]


# T7-07: 规则间冲突（双源冲突 + applicability_rules 内 7 元组键与表名键冲突）
def test_t7_07_rule_conflicts_fail_closed() -> None:
    item = _make_item("stock_basic", cloud_comparison="EQUAL")
    proj_cross = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": True}}},
        applicability_rules={"stock_basic": False},
    )
    assert proj_cross["cloud_applicable"] is None
    assert proj_cross["cloud_applicability_status"] == "UNKNOWN"
    assert proj_cross["rule_source"] == "conflict"
    assert proj_cross["raw_cloud_comparison"] == "EQUAL"
    assert "RULE_CONFLICT" in proj_cross["diagnostic_notes"]

    proj_inner = project_cloud_comparison_item(
        item,
        applicability_rules={_make_key("stock_basic"): True, "stock_basic": False},
    )
    assert proj_inner["cloud_applicable"] is None
    assert proj_inner["cloud_applicability_status"] == "UNKNOWN"
    assert proj_inner["rule_source"] == "conflict"
    assert "RULE_CONFLICT" in proj_inner["diagnostic_notes"]


# T7-08: 显式传入 rule_snapshot_version 与规则版本冲突
def test_t7_08_explicit_snapshot_version_conflict() -> None:
    item = _make_item("stock_basic", cloud_comparison="UNKNOWN")
    proj = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": False, "version": "v1"}}},
        rule_snapshot_version="v2",
    )
    assert proj["cloud_applicable"] is None
    assert proj["cloud_applicability_status"] == "UNKNOWN"
    assert proj["rule_source"] == "conflict"
    assert proj["rule_snapshot_version"] is None
    assert "RULE_VERSION_CONFLICT" in proj["diagnostic_notes"]


# T7-09: 严禁由 reason_codes / health / cloud_comparison 反推适用性
@pytest.mark.parametrize(
    "item_kwargs",
    [
        {"cloud_comparison": "UNKNOWN", "health": "OK", "reason_codes": []},
        {"cloud_comparison": "UNKNOWN", "health": "ATTENTION", "reason_codes": ["CLOUD_UNKNOWN"]},
        {"cloud_comparison": "EQUAL", "health": "OK", "reason_codes": []},
    ],
)
def test_t7_09_never_infer_applicability_from_item_fields(item_kwargs: dict) -> None:
    item = _make_item("stock_basic", **item_kwargs)
    proj = project_cloud_comparison_item(item, policy=None, applicability_rules=None)
    assert proj["cloud_applicable"] is None
    assert proj["cloud_applicability_status"] == "UNKNOWN"
    assert proj["display_cloud_comparison"] == "UNKNOWN"


# T7-10: 畸形 key 与缺失/非法 cloud_comparison 原样保留且 fail-closed
@pytest.mark.parametrize("bad_cmp", [None, "UNSUPPORTED_ENUM", 123])
def test_t7_10_malformed_key_and_invalid_raw_comparison(bad_cmp: object) -> None:
    bad_key_item = _make_item(key=("only", "three", "parts"), cloud_comparison="UNKNOWN")
    proj_key = project_cloud_comparison_item(
        bad_key_item,
        policy={"tables": {"parts": {"cloud_applicable": False}}},
    )
    assert proj_key["cloud_applicable"] is None
    assert proj_key["cloud_applicability_status"] == "UNKNOWN"
    assert proj_key["rule_source"] == "unresolved"
    assert "INVALID_ITEM_KEY" in proj_key["diagnostic_notes"]

    item_bad_cmp = _make_item("stock_basic", cloud_comparison=bad_cmp)
    proj_cmp = project_cloud_comparison_item(
        item_bad_cmp,
        policy={"tables": {"stock_basic": {"cloud_applicable": False}}},
    )
    assert proj_cmp["raw_cloud_comparison"] == bad_cmp
    assert proj_cmp["display_cloud_comparison"] == "NOT_APPLICABLE"
    assert proj_cmp["footnote_code"] == "G2_NOT_APPLICABLE_RAW_INVALID"
    assert "RAW_CLOUD_COMPARISON_INVALID" in proj_cmp["diagnostic_notes"]


# T7-11: 不可变性与零 mutate（含返回对象修改不影响入参）
def test_t7_11_immutability_and_no_input_mutation() -> None:
    diagnosis = _make_diagnosis(
        [
            _make_item("stock_basic", cloud_comparison="UNKNOWN", reason_codes=["OTHER"]),
            _make_item("stock_daily", cloud_comparison="EQUAL"),
        ]
    )
    policy = {
        "rule_snapshot_version": "v1",
        "tables": {
            "stock_basic": {"cloud_applicable": False},
            "stock_daily": {"cloud_applicable": True},
        },
    }
    rules = {_make_key("stock_basic"): False, _make_key("stock_daily"): True}

    snap_diag = copy.deepcopy(diagnosis)
    snap_policy = copy.deepcopy(policy)
    snap_rules = copy.deepcopy(rules)

    out = project_diagnose_sync_result(diagnosis, policy=policy, applicability_rules=rules)
    assert diagnosis == snap_diag
    assert policy == snap_policy
    assert rules == snap_rules

    # 修改返回件不应反向污染入参
    out["items"][0]["reason_codes"].append("MUTATED")
    out["items"][0]["cloud_g2"]["display_label_zh"] = "MUTATED"
    out["scope"]["watermarks"].append("MUTATED")
    assert diagnosis == snap_diag
    assert out["items"][0]["cloud_comparison"] == "UNKNOWN"


# T7-12: 重复调用确定性与枚举完备性校验
def test_t7_12_deterministic_repeat_calls() -> None:
    diagnosis = _make_diagnosis(
        [
            _make_item("stock_basic", cloud_comparison="UNKNOWN"),
            _make_item("stock_daily", cloud_comparison="EQUAL"),
            _make_item("trade_cal", cloud_comparison="OLDER"),
            _make_item("unconfigured_tbl", cloud_comparison="UNKNOWN"),
        ]
    )
    policy = {
        "rule_snapshot_version": "2026-12-18",
        "tables": {
            "stock_basic": {"cloud_applicable": False},
            "stock_daily": {"cloud_applicable": True},
            "trade_cal": {"cloud_applicable": False},
        },
    }
    runs = [project_diagnose_sync_result(diagnosis, policy=policy) for _ in range(5)]
    for run in runs[1:]:
        assert run == runs[0]
        assert [list(it["cloud_g2"].keys()) for it in run["items"]] == [
            list(it["cloud_g2"].keys()) for it in runs[0]["items"]
        ]
    assert VALID_RAW_CLOUD_COMPARISONS == frozenset({"UNKNOWN", "EQUAL", "NEWER", "OLDER"})
    assert VALID_APPLICABILITY_STATUSES == frozenset({"APPLICABLE", "NOT_APPLICABLE", "UNKNOWN"})
    assert VALID_VERSION_CONSISTENCIES == frozenset({"UNIFORM", "PARTIAL", "MIXED", "UNSPECIFIED"})
    assert "CONFLICT" in VALID_DISPLAY_CLOUD_COMPARISONS


# T7-13: 对接真实 stats.diagnose_sync 只读联调（零改动 stats.py）
def test_t7_13_end_to_end_readonly_integration_with_real_diagnose_sync() -> None:
    sh = ZoneInfo("Asia/Shanghai")
    as_of = datetime(2026, 12, 18, 15, 5, tzinfo=sh)
    key_na = ("mcp_only", "mcp", "stock_basic", "daily", None, None, "Asia/Shanghai")
    key_app = ("mcp_only", "mcp", "stock_daily", "daily", None, None, "Asia/Shanghai")

    tasks = [
        {
            "name": "t_na",
            "profile": "mcp_only",
            "source": "mcp",
            "table": "stock_basic",
            "freq": "daily",
            "generation": None,
            "cutover_id": None,
            "tz": "Asia/Shanghai",
            "enabled": True,
            "mode": "incremental",
            "passthrough": False,
            "dataset_kind": "table",
        },
        {
            "name": "t_app",
            "profile": "mcp_only",
            "source": "mcp",
            "table": "stock_daily",
            "freq": "daily",
            "generation": None,
            "cutover_id": None,
            "tz": "Asia/Shanghai",
            "enabled": True,
            "mode": "incremental",
            "passthrough": False,
            "dataset_kind": "table",
        },
    ]
    calendar = {
        "sse": True,
        "trusted": True,
        "valid_through": "2026-12-31",
        "version": "cal-1",
        "open_days": ["2026-12-17", "2026-12-18"],
    }
    policy = {
        "max_age_s": 300,
        "rule_snapshot_version": "r-20261218",
        "calendar": calendar,
        "aliases": {"stock_basic": "stock_basic", "stock_daily": "stock_daily"},
        "cloud_tables": ["stock_daily"],
        "inventory": {"rows": [
            {"profile": "mcp_only", "source": "mcp", "table": "stock_basic", "freq": "daily", "generation": None, "cutover_id": None, "tz": "Asia/Shanghai"},
            {"profile": "mcp_only", "source": "mcp", "table": "stock_daily", "freq": "daily", "generation": None, "cutover_id": None, "tz": "Asia/Shanghai"},
        ], "total": 2},
        "tables": {
            "stock_basic": {
                "basis": "list_date",
                "daily_expected": False,
                "cloud_applicable": False,
                "generation_required": False,
                "requires_universe": False,
                "coordinated": False,
                "watermark_applicable": True,
            },
            "stock_daily": {
                "basis": "trade_date",
                "daily_expected": False,
                "cloud_applicable": True,
                "generation_required": False,
                "requires_universe": False,
                "coordinated": False,
                "watermark_applicable": True,
            },
        },
    }
    facts = {
        key_na: {
            "key": key_na,
            "evidence_id": "ev-na-1",
            "run_id": "run-1",
            "audit_run_id": "run-1",
            "audit_complete": True,
            "observed_at": "2026-12-18T15:04:00+08:00",
            "scope_verified": True,
            "stable": True,
            "version_before": 1,
            "version_after": 1,
            "result": "success",
            "has_data": True,
            "basis": "list_date",
            "db_max": "2026-12-18",
            "watermark_count": 1,
            "watermark": "2026-12-18",
            "keys_verified": True,
            "scope_id": "S1",
            "expected_scope_id": "S1",
            "truncated": False,
            "expected_keys": [("000001.SZ",)],
            "actual_keys": [("000001.SZ",)],
            "cloud_comparable": False,
        },
        key_app: {
            "key": key_app,
            "evidence_id": "ev-app-1",
            "run_id": "run-1",
            "audit_run_id": "run-1",
            "audit_complete": True,
            "observed_at": "2026-12-18T15:04:00+08:00",
            "scope_verified": True,
            "stable": True,
            "version_before": 1,
            "version_after": 1,
            "result": "success",
            "has_data": True,
            "basis": "trade_date",
            "db_max": "2026-12-18",
            "watermark_count": 1,
            "watermark": "2026-12-18",
            "keys_verified": True,
            "scope_id": "S1",
            "expected_scope_id": "S1",
            "truncated": False,
            "expected_keys": [("000001.SZ",)],
            "actual_keys": [("000001.SZ",)],
            "cloud_comparable": True,
            "cloud_version": "c1",
            "cloud_latest": "2026-12-18",
        },
    }
    budget = {"timeout_s": 5.0, "read_timeout_s": 1.0, "max_requests": 10, "max_bytes": 1_000_000}

    raw_diag = stats.diagnose_sync(tasks, read_facts=facts, as_of=as_of, policy=policy, budget=budget)
    assert raw_diag["items"][0]["cloud_comparison"] == "UNKNOWN"
    assert raw_diag["items"][0]["reason_codes"] == []
    assert raw_diag["items"][0]["health"] == "OK"
    assert raw_diag["items"][1]["cloud_comparison"] == "EQUAL"

    projected = project_diagnose_sync_result(raw_diag, policy=policy)
    assert projected["items"][0]["cloud_comparison"] == "UNKNOWN"
    assert projected["items"][0]["cloud_g2"]["raw_cloud_comparison"] == "UNKNOWN"
    assert projected["items"][0]["cloud_g2"]["cloud_applicable"] is False
    assert projected["items"][0]["cloud_g2"]["display_cloud_comparison"] == "NOT_APPLICABLE"
    assert projected["items"][0]["cloud_g2"]["footnote_code"] == "G2_NOT_APPLICABLE_RAW_UNKNOWN"
    assert projected["items"][1]["cloud_g2"]["display_cloud_comparison"] == "EQUAL"
    assert projected["cloud_g2_summary"]["version_consistency"] == "UNIFORM"
    assert projected["cloud_g2_summary"]["rule_snapshot_version"] == "r-20261218"


# T7-14: 新模块 g2_pass_through.py 无副作用静态边界（AST 校验；stats.py 零改动由 Git diff 与 SHA-256 证明）
def test_t7_14_new_module_ast_side_effect_free_boundary() -> None:
    mod_path = REPO_ROOT / "quantstudio" / "delivery" / "g2_pass_through.py"
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    allowed_modules = {"__future__", "copy", "collections.abc", "typing"}
    imported: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)

    assert imported <= allowed_modules, f"Disallowed imports: {imported - allowed_modules}"
    forbidden_calls = {"open", "eval", "exec", "system", "Popen", "run", "connect"}
    assert not (called_names & forbidden_calls), f"Forbidden calls: {called_names & forbidden_calls}"


# T7-15 (G2): 双源同时传入时「单源缺失/缺键」组合语义 + 一票 INVALID 否决
def test_t7_15_dual_source_partial_missing_incomplete_and_invalid_veto() -> None:
    item = _make_item("stock_basic", cloud_comparison="UNKNOWN")
    key = _make_key("stock_basic")

    # 1) policy 有效 + applicability_rules 缺表 -> policy 胜出且留痕
    p1 = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": False}}},
        applicability_rules={"other_tbl": True},
    )
    assert p1["cloud_applicable"] is False
    assert p1["cloud_applicability_status"] == "NOT_APPLICABLE"
    assert p1["rule_source"] == "policy"
    assert p1["diagnostic_notes"] == ("APPLICABILITY_RULES_MISSING",)

    # 2) policy 缺表 + applicability_rules 有效 -> applicability_rules 胜出且留痕
    p2 = project_cloud_comparison_item(
        item,
        policy={"tables": {}},
        applicability_rules={key: False},
    )
    assert p2["cloud_applicable"] is False
    assert p2["rule_source"] == "applicability_rules"
    assert p2["diagnostic_notes"] == ("POLICY_RULE_MISSING",)

    # 3a) policy 有效 + applicability_rules 命中但缺键
    p3a = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": True}}},
        applicability_rules={"stock_basic": {"version": "v1"}},
    )
    assert p3a["cloud_applicable"] is True
    assert p3a["rule_source"] == "policy"
    assert p3a["diagnostic_notes"] == ("APPLICABILITY_RULES_KEY_MISSING",)

    # 3b) policy 命中但缺键 + applicability_rules 有效
    p3b = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {}}},
        applicability_rules={"stock_basic": False},
    )
    assert p3b["cloud_applicable"] is False
    assert p3b["rule_source"] == "applicability_rules"
    assert p3b["diagnostic_notes"] == ("POLICY_APPLICABILITY_KEY_MISSING",)

    # 4) 一源有效 + 另一源值非严格 bool / 源内自冲突 -> 一票否决判 UNKNOWN
    p_veto_type = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": True}}},
        applicability_rules={"stock_basic": "true"},
    )
    assert p_veto_type["cloud_applicable"] is None
    assert p_veto_type["cloud_applicability_status"] == "UNKNOWN"
    assert p_veto_type["rule_source"] == "invalid"
    assert "INVALID_APPLICABILITY_TYPE" in p_veto_type["diagnostic_notes"]

    p_veto_inner = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": True}}},
        applicability_rules={key: True, "stock_basic": False},
    )
    assert p_veto_inner["cloud_applicable"] is None
    assert p_veto_inner["cloud_applicability_status"] == "UNKNOWN"
    assert p_veto_inner["rule_source"] == "conflict"
    assert "RULE_CONFLICT" in p_veto_inner["diagnostic_notes"]


# T7-16 (G3): 跨源无显式传参版本冲突与 cloud_g2_summary 混合版本四态语义
def test_t7_16_cross_source_version_conflict_without_arg_and_summary_mixed_versions() -> None:
    item = _make_item("stock_basic", cloud_comparison="UNKNOWN")
    # 未显式传 rule_snapshot_version，policy(v1) vs applicability_rules(v2)
    proj_conf = project_cloud_comparison_item(
        item,
        policy={"tables": {"stock_basic": {"cloud_applicable": False, "version": "v1"}}},
        applicability_rules={"stock_basic": {"cloud_applicable": False, "version": "v2"}},
    )
    assert proj_conf["cloud_applicable"] is None
    assert proj_conf["cloud_applicability_status"] == "UNKNOWN"
    assert proj_conf["rule_source"] == "conflict"
    assert proj_conf["rule_snapshot_version"] is None
    assert "RULE_VERSION_CONFLICT" in proj_conf["diagnostic_notes"]

    # UNIFORM
    d_uniform = project_diagnose_sync_result(
        _make_diagnosis([_make_item("t1"), _make_item("t2")]),
        policy={"rule_snapshot_version": "v1", "tables": {"t1": {"cloud_applicable": True}, "t2": {"cloud_applicable": False}}},
    )
    assert d_uniform["cloud_g2_summary"]["version_consistency"] == "UNIFORM"
    assert d_uniform["cloud_g2_summary"]["rule_snapshot_version"] == "v1"
    assert d_uniform["cloud_g2_summary"]["rule_snapshot_versions"] == ["v1"]

    # PARTIAL (t1 has v1, t2 missing rule -> version None)
    d_partial = project_diagnose_sync_result(
        _make_diagnosis([_make_item("t1"), _make_item("t2")]),
        policy={"tables": {"t1": {"cloud_applicable": True, "version": "v1"}}},
    )
    assert d_partial["cloud_g2_summary"]["version_consistency"] == "PARTIAL"
    assert d_partial["cloud_g2_summary"]["rule_snapshot_version"] is None
    assert d_partial["cloud_g2_summary"]["rule_snapshot_versions"] == ["v1"]

    # MIXED (t1 has v1, t2 has v2)
    d_mixed = project_diagnose_sync_result(
        _make_diagnosis([_make_item("t1"), _make_item("t2")]),
        policy={"tables": {"t1": {"cloud_applicable": True, "version": "v1"}, "t2": {"cloud_applicable": False, "version": "v2"}}},
    )
    assert d_mixed["cloud_g2_summary"]["version_consistency"] == "MIXED"
    assert d_mixed["cloud_g2_summary"]["rule_snapshot_version"] is None
    assert d_mixed["cloud_g2_summary"]["rule_snapshot_versions"] == ["v1", "v2"]

    # UNSPECIFIED (neither item nor arg provides version)
    d_unspec = project_diagnose_sync_result(
        _make_diagnosis([_make_item("t1")]),
        policy={"tables": {"t1": {"cloud_applicable": False}}},
    )
    assert d_unspec["cloud_g2_summary"]["version_consistency"] == "UNSPECIFIED"
    assert d_unspec["cloud_g2_summary"]["rule_snapshot_version"] is None
    assert d_unspec["cloud_g2_summary"]["rule_snapshot_versions"] == []


# T7-17 (G4): diagnosis 与 item 顶层畸形及非法 rule_snapshot_version 明确抛异常
@pytest.mark.parametrize(
    "bad_diag,exc_type",
    [
        (None, TypeError),
        ([], TypeError),
        ("not-a-dict", TypeError),
        ({}, ValueError),
        ({"items": None}, TypeError),
        ({"items": "bad-str"}, TypeError),
        ({"items": b"bad-bytes"}, TypeError),
        ({"items": {"a": 1}}, TypeError),
        ({"items": [123]}, TypeError),
    ],
)
def test_t7_17_malformed_diagnosis_raises_explicit_error(bad_diag: object, exc_type: type[Exception]) -> None:
    with pytest.raises(exc_type):
        project_diagnose_sync_result(bad_diag)  # type: ignore[arg-type]


def test_t7_17_malformed_item_and_bad_version_arg_raise() -> None:
    with pytest.raises(TypeError):
        project_cloud_comparison_item(["not", "mapping"])  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        project_cloud_comparison_item(_make_item(), rule_snapshot_version="   ")
    with pytest.raises(ValueError):
        project_diagnose_sync_result(_make_diagnosis([]), rule_snapshot_version=123)  # type: ignore[arg-type]
