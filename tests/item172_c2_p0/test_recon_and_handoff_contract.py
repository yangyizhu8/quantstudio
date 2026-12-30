# -*- coding: utf-8 -*-
"""SPEC-CONV-RECON-001 / AC-CONV-RECON-01/02/03/04 fixtures: 17 fields, UNKNOWN/FAIL, P0 labels."""
from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from quantstudio.core.path_policy import operator_policy
from quantstudio.ptrade_deploy import handoff_manifest as hm
from quantstudio.ptrade_deploy import managed_consumer, runner
from quantstudio.strategy_compiler.validators.compare_roundtrip import diagnose_w5
from tests.item172_c2_p0._helpers import (
    DISALLOWED_FORMAL_CLAIMS,
    EXPECTED_17_FIELDS,
    EXPECTED_BLOCKED_VERDICTS,
    EXPECTED_VERDICTS,
    apply_diagnose_mutations,
    assert_synthetic_smoke,
    lf_normalized_sha,
    load_fixture,
    make_synthetic_result,
    raw_sha,
    reconcile_reference,
    repo_path,
    require_synthetic_label,
)

RECON_FIXTURE = "recon_cases.json"
DIAG_FIXTURE = "diagnose_cases.json"


def _build_handoff_env(tmp_path: Path, verdict: str = "PASS"):
    src_root = tmp_path / "raw" / "ptrade_export"
    target_dir = src_root / "demo_strategy"
    target_dir.mkdir(parents=True, exist_ok=True)
    out_root = tmp_path / "out"
    out_root.mkdir(parents=True, exist_ok=True)
    raw_dir = tmp_path / "raw_input"
    raw_dir.mkdir(parents=True, exist_ok=True)

    raw_strategy = raw_dir / "demo_strategy_local.py"
    raw_strategy.write_text(
        "def initialize(context):\n    pass\n\n"
        "def handle_data(context, data):\n    pass\n",
        encoding="utf-8",
    )
    backtest = target_dir / "demo_strategy_ptrade.py"
    backtest.write_text(
        "def initialize(context):\n    pass\n\n"
        "def handle_data(context, data):\n    pass\n",
        encoding="utf-8",
    )
    basis = "window=2024-01-01..2025-12-31;universe=CSI300;bench=000300.SH"
    alignment = target_dir / "alignment_report.json"
    alignment.write_text(
        json.dumps(
            {
                "artifact_id": "demo_strategy",
                "alignment_basis": basis,
                "alignment_verdict": verdict,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    equiv = target_dir / "equiv_report.json"
    equiv.write_text(
        json.dumps({"artifact_id": "demo_strategy", "passed": verdict == "PASS"}),
        encoding="utf-8",
    )
    contract_sha = lf_normalized_sha(
        repo_path("quantstudio", "ptrade_deploy", "contract_table.yaml")
    )
    payload = {
        "artifact_id": "demo_strategy",
        "ptrade_backtest_path": str(backtest),
        "ptrade_backtest_sha256": raw_sha(backtest),
        "alignment_report_path": str(alignment),
        "alignment_verdict": verdict,
        "spec_ref": "spec §5.1 v1.0",
        "source_commit_sha": "a" * 40,
        "alignment_basis": basis,
        "equiv_report_path": str(equiv),
        "equiv_report_sha256": raw_sha(equiv),
        "contract_table_sha256": contract_sha,
        "transform_policy": "ptrade-default/daily-bar-v1",
        "source_strategy_sha256": raw_sha(raw_strategy),
        "db_path_requested": "D:/data/quantstudio.db",
        "db_path_used": "D:/data/quantstudio.db",
        "producer_commit": "b" * 40,
        "created_at": "2026-12-15T10:30:00+08:00",
    }
    manifest = target_dir / "handoff_manifest.json"
    manifest.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    policy = operator_policy(
        source_roots=(src_root,), output_roots=(out_root,), allow_arbitrary=False
    )
    return {
        "tmp": tmp_path,
        "backtest": backtest,
        "manifest": manifest,
        "payload": payload,
        "policy": policy,
    }


def _validate(env):
    return hm.validate_handoff_manifest(
        env["manifest"],
        expected_source_path=env["backtest"],
        policy=env["policy"],
        strict_gate=False,
        repo_root=env["tmp"],
        allow_no_git_repo=True,
    )


def test_required_17_fields_exact_order_and_schema_shape():
    assert tuple(hm.REQUIRED_FIELDS) == EXPECTED_17_FIELDS
    schema_path = repo_path(
        "quantstudio", "ptrade_deploy", "schemas", "w5_w2_handoff_manifest.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert tuple(schema["required"]) == EXPECTED_17_FIELDS
    assert set(schema["properties"]) == set(EXPECTED_17_FIELDS) | {
        "source_strategy_path",
        "db_fallback_reason",
    }
    assert "source_strategy_path" not in schema["required"]
    assert "db_fallback_reason" not in schema["required"]
    result = make_synthetic_result(
        required_field_count=len(EXPECTED_17_FIELDS),
        optional_compat_fields=["source_strategy_path", "db_fallback_reason"],
    )
    assert_synthetic_smoke(result)


def test_independent_manifest_fixture_valid_pass_baseline(tmp_path: Path):
    data = load_fixture(RECON_FIXTURE)
    assert_synthetic_smoke(data)
    env = _build_handoff_env(tmp_path, verdict="PASS")
    res = _validate(env)
    assert res.passed is True, res.errors
    assert res.status == "VALID_PASS"
    assert res.error_codes == []


@pytest.mark.parametrize("missing_key", EXPECTED_17_FIELDS)
def test_missing_each_of_17_required_fields_fails_closed(
    tmp_path: Path, missing_key: str
):
    env = _build_handoff_env(tmp_path, verdict="PASS")
    payload = copy.deepcopy(env["payload"])
    payload.pop(missing_key)
    env["manifest"].write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    res = _validate(env)
    assert res.passed is False
    assert res.status == "FAIL"
    assert "HANDOFF_MISSING_FIELD" in res.error_codes
    result = make_synthetic_result(
        missing_field=missing_key,
        validator_status=res.status,
        error_codes=sorted(res.error_codes),
    )
    assert_synthetic_smoke(result)


@pytest.mark.parametrize("verdict", EXPECTED_VERDICTS)
def test_verdict_mapping_pass_degraded_fail_unknown(tmp_path: Path, verdict: str):
    env = _build_handoff_env(tmp_path, verdict=verdict)
    res = _validate(env)
    if verdict == "PASS":
        assert res.passed is True and res.status == "VALID_PASS"
        assert res.error_codes == []
    elif verdict == "DEGRADED":
        assert res.passed is True and res.status == "VALID_DEGRADED"
        assert any("DEGRADED" in w for w in res.warnings)
    else:
        assert res.passed is False and res.status == "FAIL"
        assert "HANDOFF_VERDICT_BLOCKED" in res.error_codes
    result = make_synthetic_result(
        input_verdict=verdict,
        validator_passed=res.passed,
        validator_status=res.status,
        blocked=verdict in EXPECTED_BLOCKED_VERDICTS,
    )
    assert_synthetic_smoke(result)


def test_defaults_and_managed_consumer_frozen():
    assert hm.ACTIVE_SPEC_VERSION == "v1.0"
    assert set(hm.ALLOWED_VERDICTS) == set(EXPECTED_VERDICTS)
    assert set(hm.BLOCKED_VERDICTS) == set(EXPECTED_BLOCKED_VERDICTS)
    sig = inspect.signature(runner.run_deploy)
    assert sig.parameters["require_handoff_manifest"].default is False
    assert managed_consumer.BLOCKED == "HANDOFF_DEGRADED_BLOCKED"
    result = make_synthetic_result(
        active_spec_version=hm.ACTIVE_SPEC_VERSION,
        require_handoff_manifest_default=False,
        managed_block_code=managed_consumer.BLOCKED,
    )
    assert_synthetic_smoke(result)


def test_recon_fixture_cases_oracle_mapping():
    data = load_fixture(RECON_FIXTURE)
    assert_synthetic_smoke(data)
    valid_handoff = data["valid_handoff"]
    assert set(valid_handoff) == set(EXPECTED_17_FIELDS)
    for case in data["cases"]:
        result = reconcile_reference(case, valid_handoff)
        assert result["status"] == case["expected_status"], (case["case_id"], result)
        assert result["blocked"] is case["expected_blocked"], (case["case_id"], result)
        for expected_missing in case["expected_missing"]:
            assert expected_missing in result["missing"], (
                case["case_id"],
                expected_missing,
                result["missing"],
            )
        for expected_code in case["expected_codes"]:
            assert expected_code in result["codes"], (
                case["case_id"],
                expected_code,
                result["codes"],
            )


def test_per_trade_fill_price_missing_blocks_and_is_not_zero_coerced():
    data = load_fixture(RECON_FIXTURE)
    assert_synthetic_smoke(data)
    valid_handoff = data["valid_handoff"]
    by_id = {c["case_id"]: c for c in data["cases"]}
    missing_case = by_id["trade_missing_fill_price"]
    missing_trade = missing_case["trades"][0]
    assert missing_trade.get("fill_price") is None
    missing_result = reconcile_reference(missing_case, valid_handoff)
    assert missing_result["status"] == "UNKNOWN"
    assert missing_result["blocked"] is True
    assert "trades[0].fill_price" in missing_result["missing"]
    assert "missing_fill_price" in missing_result["codes"]

    zero_case = by_id["trade_fill_price_zero_not_coerced"]
    assert zero_case["trades"][0]["fill_price"] == 0
    zero_result = reconcile_reference(zero_case, valid_handoff)
    assert zero_result["status"] == "UNKNOWN"
    assert zero_result["blocked"] is True
    assert "trades[0].fill_price" in zero_result["missing"]

    present_case = by_id["trade_fill_price_present"]
    present_result = reconcile_reference(present_case, valid_handoff)
    assert present_result["status"] == "WITHIN"
    assert present_result["blocked"] is False


def test_diagnose_w5_independent_fixture_cases():
    data = load_fixture(DIAG_FIXTURE)
    assert_synthetic_smoke(data)
    base = data["base"]
    for case in data["cases"]:
        mutated = apply_diagnose_mutations(base, case["mutations"])
        res = diagnose_w5(mutated)
        synthetic = make_synthetic_result(
            case_id=case["case_id"],
            top_status=res["status"],
            selection_status=res["selection"].get("status"),
            curve_status=res["curve"].get("status"),
            logic_status=res["logic"].get("status"),
            curve_last=res["curve"].get("last_pp"),
        )
        assert_synthetic_smoke(synthetic)
        assert res["status"] == "UNKNOWN"  # diagnostic_only artifact never formal PASS
        if "expected_selection" in case:
            assert res["selection"].get("status") == case["expected_selection"], case["case_id"]
        if "expected_curve" in case:
            assert res["curve"].get("status") == case["expected_curve"], case["case_id"]
        if "expected_logic" in case:
            assert res["logic"].get("status") == case["expected_logic"], case["case_id"]
        if "expected_different_dates" in case:
            assert res["selection"].get("different_dates") == case["expected_different_dates"]
        if "expected_order_dates" in case:
            assert res["selection"].get("order_dates") == case["expected_order_dates"]
        if "expected_weight_dates" in case:
            assert res["selection"].get("weight_dates") == case["expected_weight_dates"]
        if "expected_curve_last" in case:
            assert res["curve"].get("last_pp") == case["expected_curve_last"], case["case_id"]
        if "expected_logic_different_dates" in case:
            assert res["logic"].get("different_dates") == case["expected_logic_different_dates"]


def test_synthetic_label_enforcement_rejects_missing_or_weakened_labels():
    labels = load_fixture("synthetic_labels.json")
    assert_synthetic_smoke(labels)
    good = make_synthetic_result(stage="工程冒烟", formal_w5_pass=False)
    assert require_synthetic_label(good) is good
    bad_missing_label = {"caveat": good["caveat"], "formal_w5_pass": False}
    with pytest.raises(ValueError):
        require_synthetic_label(bad_missing_label)
    bad_caveat = dict(good, caveat="仅作工程冒烟")
    with pytest.raises(ValueError):
        require_synthetic_label(bad_caveat)
    bad_formal = dict(good, formal_w5_pass=True)
    with pytest.raises(ValueError):
        require_synthetic_label(bad_formal)
    for claim in DISALLOWED_FORMAL_CLAIMS:
        bad_claim = dict(good, claim=claim)
        with pytest.raises(ValueError):
            require_synthetic_label(bad_claim)
    assert_synthetic_smoke(
        make_synthetic_result(claim=labels["allowed_engineering_claim"])
    )
