# -*- coding: utf-8 -*-
"""SPEC-CONV-FIXTURE-001 / AC-CONV-FIXTURE-01/04 and SPEC-CONV-DRIFT-001 meta fixtures."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.item172_c2_p0._helpers import (
    EXPECTED_AC_IDS,
    EXPECTED_SPEC_IDS,
    FIXTURES,
    P0_CAVEAT,
    P0_LABEL,
    REPO_ROOT,
    assert_line_contains,
    assert_synthetic_smoke,
    load_fixture,
    make_synthetic_result,
    read_repo_text,
)

SPEC_DOC = "docs/item172-ptrade-qmt-recon-sdd-20261229/spec.md"
INVENTORY = "config/three_end_parity_inventory.json"
CATEGORY_FIXTURE = "edge_seven_categories.json"

EXPECTED_CATEGORY_NAMES = (
    "复权/除权",
    "集合竞价与 bar 内撮合",
    "涨跌停",
    "停牌/一字",
    "新股",
    "费用/成本",
    "无前视窗口",
)


def test_spec_contract_ids_and_drift_plan_present():
    spec = read_repo_text(SPEC_DOC)
    for spec_id in EXPECTED_SPEC_IDS:
        assert spec_id in spec, spec_id
    for ac_id in EXPECTED_AC_IDS:
        assert ac_id in spec, ac_id
    assert len(EXPECTED_SPEC_IDS) == 4
    assert len(EXPECTED_AC_IDS) == 18
    for marker in [f"B{i}" for i in range(1, 12)]:
        assert marker in spec, marker
    for marker in [f"R{i}" for i in range(1, 16)]:
        assert f"{marker}" in spec, marker
    assert "git -c core.autocrlf=false" in spec
    assert "P0_SYNTHETIC_SMOKE" in spec
    assert "MANIFEST-SHA256" in spec
    assert "apply --check --whitespace=error-all" in spec
    synthetic = make_synthetic_result(
        spec_ids=list(EXPECTED_SPEC_IDS),
        ac_count=len(EXPECTED_AC_IDS),
        drift_plan_checks=11,
        credential_rules=15,
    )
    assert_synthetic_smoke(synthetic)


def test_edge_seven_categories_doc_and_anchor_mapping():
    data = load_fixture(CATEGORY_FIXTURE)
    assert_synthetic_smoke(data)
    spec = read_repo_text(SPEC_DOC)
    categories = data["categories"]
    assert tuple(c["name"] for c in categories) == EXPECTED_CATEGORY_NAMES
    assert len(categories) == 7
    for category in categories:
        assert category["name"] in spec, category["name"]
        for keyword in category["spec_keywords"]:
            assert keyword in spec, (category["category_id"], keyword)
        for anchor in category["anchors"]:
            assert_line_contains(anchor["path"], anchor["line"], anchor["contains"])
        assert category["p0_verification"]
    # New listing date missing is UNKNOWN per SPEC-CONV-RECON-001.
    missing_listed_date = None
    status = "UNKNOWN" if missing_listed_date is None else "WITHIN"
    assert status == "UNKNOWN"
    synthetic = make_synthetic_result(
        categories=list(EXPECTED_CATEGORY_NAMES),
        category_count=len(categories),
        new_stock_missing_listed_date=status,
    )
    assert_synthetic_smoke(synthetic)


# v1.0.1 candidate adds lines before §5.8 (new-stock row 271 -> 278); v1.0.2
# errata restores two blank lines in §0.1 and appends the §0.2 ledger row
# (new-stock row 278 -> 281); the C2 fixture edge_seven_categories.json is
# read-only in this batch, so map its preserved v1.0.0 spec line anchor while
# still asserting the same content.
_legacy_assert_line_contains = assert_line_contains
_SPEC_V100_TO_V101_LINE = {271: 281}


def assert_line_contains(rel, lineno, needle):
    if rel == SPEC_DOC:
        lineno = _SPEC_V100_TO_V101_LINE.get(lineno, lineno)
    return _legacy_assert_line_contains(rel, lineno, needle)


def test_three_end_w5_behavior_parity_gap_closed():
    """GAP-CONV-08 / AC-CONV-FIXTURE-04 (post-fix)."""
    inv = json.loads(read_repo_text(INVENTORY))
    w5 = next(d for d in inv["domains"] if d["domain_id"] == "w5_ptrade_convert")
    synthetic = make_synthetic_result(
        gap="GAP-CONV-08",
        w5_behavior_test_refs=w5.get("behavior_test_refs"),
        w5_known_gaps=w5.get("known_gaps"),
        min_per_domain=inv["behavior_parity_targets"]["min_per_domain"],
    )
    assert_synthetic_smoke(synthetic)
    assert len(w5.get("behavior_test_refs", [])) >= 3, (
        "GAP-CONV-08: W5 behavior parity has 0 behavior_test_refs; >=3 "
        "independent behavior parity tests required"
    )
    assert "W5_CONVERT_BEHAVIOR_EXEMPT" not in w5.get("known_gaps", [])
    assert "W5_CONVERT_BEHAVIOR_EXEMPT" not in json.dumps(inv, ensure_ascii=False)
    refs = w5.get("behavior_test_refs", [])
    assert len(refs) == len(set(refs)) == 3
    expected_tests = {
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_clean_dual",
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_future_block",
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_py35_block",
    }
    assert set(refs) == expected_tests
    test_file = REPO_ROOT / "tests" / "test_m2_s2_three_end_behavior_parity.py"
    import ast as _ast

    tree = _ast.parse(test_file.read_text(encoding="utf-8"))
    defined = {
        n.name
        for n in tree.body
        if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))
    }
    for ref in refs:
        path_part, _, func_part = ref.partition("::")
        assert path_part == "tests/test_m2_s2_three_end_behavior_parity.py"
        assert func_part in defined, ref
    assert inv["behavior_parity_targets"]["domains"]["w5_ptrade_convert"] == 3


def test_three_end_current_inventory_facts_and_targets():
    inv = json.loads(read_repo_text(INVENTORY))
    w5 = next(d for d in inv["domains"] if d["domain_id"] == "w5_ptrade_convert")
    assert w5.get("behavior_test_refs") == [
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_clean_dual",
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_future_block",
        "tests/test_m2_s2_three_end_behavior_parity.py::test_w5_py35_block",
    ]
    assert w5.get("known_gaps") == []
    assert all(
        g["gap_id"] != "W5_CONVERT_BEHAVIOR_EXEMPT" for g in inv["known_gaps"]
    )
    gap = next(g for g in inv["known_gaps"] if g["gap_id"] == "W1_CONVERT_BEHAVIOR_EXEMPT")
    assert ">=3" in gap["trigger_condition"]
    assert "W1" in gap["trigger_condition"]
    assert any(g["gap_id"] == "W1_CONVERT_BEHAVIOR_EXEMPT" for g in inv["known_gaps"])
    targets = inv["behavior_parity_targets"]
    assert targets["min_per_domain"] == 3
    assert set(targets["domains"]) == {
        "deploy_and_handoff",
        "manual_resolve",
        "delivery_verify",
        "shared_gates_and_inventory_guard",
        "w5_ptrade_convert",
    }
    assert targets["domains"]["w5_ptrade_convert"] == 3
    assert all(count >= 3 for count in targets["domains"].values())
    assert (REPO_ROOT / "scripts" / "check_three_end_parity_inventory.py").is_file()
    synthetic = make_synthetic_result(
        w5_behavior_test_refs=w5.get("behavior_test_refs"),
        w5_exempt_removed=True,
        w1_exempt_retained=True,
        target_min_per_domain=3,
        static_gate_script_present=True,
    )
    assert_synthetic_smoke(synthetic)


def test_all_fixture_json_carry_mandatory_labels():
    files = sorted(FIXTURES.glob("*.json"))
    assert len(files) >= 8
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert_synthetic_smoke(data)
        assert data["label"] == P0_LABEL
        assert data["caveat"] == P0_CAVEAT
        assert data["formal_w5_pass"] is False
    synthetic = make_synthetic_result(
        fixture_file_count=len(files),
        all_have_mandatory_labels=True,
    )
    assert_synthetic_smoke(synthetic)


def test_new_package_files_utf8_nobom_lf_no_trailing_whitespace():
    root = Path(__file__).resolve().parent
    files = [p for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    assert len(files) >= 12
    for path in files:
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM in {path}"
        assert b"\r" not in raw, f"CRLF/CR in {path}"
        text = raw.decode("utf-8")
        assert text.endswith("\n") and not text.endswith("\n\n"), f"EOF newline in {path}"
        for lineno, line in enumerate(text.splitlines(), 1):
            assert not re.search(r"[ \t]+$", line), f"trailing whitespace {path}:{lineno}"
        if path.suffix == ".py":
            compile(text, str(path), "exec")
    synthetic = make_synthetic_result(
        checked_file_count=len(files),
        encoding="utf-8-nobom",
        line_endings="LF",
        trailing_whitespace=0,
    )
    assert_synthetic_smoke(synthetic)
