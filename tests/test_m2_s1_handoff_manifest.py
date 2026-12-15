# -*- coding: utf-8 -*-
"""RFP-M2-002 (M2-S1 / M1-D2): W5 -> W2 17-field Handoff Manifest tests.

Covers:
- Spec §5.1 all 17 required fields + controlled optional db_fallback_reason & source_strategy_path
- Audit conditions G1-G8 (both positive & fail-closed negative cases)
- Audit rules 1/2/3 (UNKNOWN blocked, LF-normalized contract_table_sha256 vs raw file sha256,
  require_handoff_manifest transitional toggle & ABSENT_COMPAT audit)
- deliver.py cross-run SHA-256 determinism regardless of handoff created_at
- Policy weaning preservation (omitted/None policy still raises TypeError)
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from quantstudio.core.path_policy import operator_policy  # noqa: E402
from quantstudio.ptrade_deploy import handoff_manifest as hm  # noqa: E402
from quantstudio.ptrade_deploy import runner  # noqa: E402
from quantstudio.ptrade_deploy.config import load_config_from_yaml  # noqa: E402
from quantstudio.strategy_compiler.design_metadata import VALID_PROFILES  # noqa: E402
from quantstudio.strategy_compiler.render import _PROFILE_TEMPLATE_MAP  # noqa: E402
from quantstudio.strategy_compiler.source_import import convert_source  # noqa: E402

_SPEC_REF_VALID = "spec §5.1 v1.0"
_CREATED_AT_VALID = "2026-12-15T10:30:00+08:00"
_ALIGNMENT_BASIS_VALID = "window=2024-01-01..2025-12-31;universe=CSI300;bench=000300.SH"


def _raw_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _repo_head_sha() -> str:
    return subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        text=True,
    ).strip()


def _make_handoff_env(
    tmp_path: Path,
    *,
    artifact_id: str = "demo_strategy",
    nested_subdir: str | None = None,
    use_source_import_report: bool = False,
    markdown_alignment_report: bool = False,
    verdict: str = "PASS",
    with_bom: bool = False,
    with_sidecar: bool = False,
    db_requested: str = "D:/data/quantstudio.db",
    db_used: str = "D:/data/quantstudio.db",
    db_fallback_reason: str | None = None,
    created_at: str = _CREATED_AT_VALID,
):
    raw_root = tmp_path / "raw_input"
    src_root = tmp_path / "ptrade_export"
    out_root = tmp_path / "Demo_account_Real_account"
    raw_root.mkdir(parents=True, exist_ok=True)
    src_root.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)

    raw_strategy = raw_root / f"{artifact_id}_local.py"
    raw_strategy.write_text(
        "# local strategy\n"
        "def initialize(context):\n"
        "    g.max_hold = 5\n\n"
        "def handle_data(context, data):\n"
        "    pass\n",
        encoding="utf-8",
    )

    hop1 = convert_source(str(raw_strategy), strategy_id=artifact_id, verbose=False)
    assert getattr(hop1, "converted_code", None), f"hop1 convert_source failed: {hop1}"

    export_dir = src_root / artifact_id
    target_dir = export_dir / nested_subdir if nested_subdir else export_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    backtest_file = target_dir / (
        "strategy_ptrade.py" if nested_subdir else f"{artifact_id}_ptrade.py"
    )
    backtest_file.write_text(hop1.converted_code, encoding="utf-8")

    # Sidecar .gen.json newer than source_import.py mtime
    gen_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 120))
    Path(str(backtest_file) + ".gen.json").write_text(
        json.dumps({"strategy_id": artifact_id, "product": backtest_file.name, "gen_ts": gen_ts}),
        encoding="utf-8",
    )

    if markdown_alignment_report:
        align_report = target_dir / "alignment_report.md"
        align_text = (
            f"# Alignment Report ({artifact_id})\n\n"
            f"- Basis: {_ALIGNMENT_BASIS_VALID}\n"
            f"- Verdict: {verdict}\n"
        )
        align_report.write_text(align_text, encoding="utf-8-sig" if with_bom else "utf-8")
    else:
        align_report = target_dir / "alignment_report.json"
        align_payload = {
            "artifact_id": artifact_id,
            "alignment_basis": _ALIGNMENT_BASIS_VALID,
            "alignment_verdict": verdict,
        }
        align_report.write_text(
            json.dumps(align_payload, ensure_ascii=False, indent=2),
            encoding="utf-8-sig" if with_bom else "utf-8",
        )

    equiv_report = target_dir / "equiv_report.json"
    equiv_report.write_text(
        json.dumps({"artifact_id": artifact_id, "nav_diff_max": 0.0, "passed": verdict == "PASS"}),
        encoding="utf-8",
    )

    if use_source_import_report:
        sir = target_dir / "source_import_report.json"
        sir.write_text(
            json.dumps(
                {
                    "report_version": "1.0",
                    "source_path": str(raw_strategy),
                    "strategy_id": artifact_id,
                    "status": "PASS",
                    "design_metadata_resolution": {
                        "status": "RESOLVED",
                        "source_sha256": _raw_sha(raw_strategy),
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    head_sha = _repo_head_sha()
    manifest_payload = hm.build_handoff_manifest(
        artifact_id=artifact_id,
        ptrade_backtest_path=str(backtest_file),
        alignment_report_path=str(align_report),
        alignment_verdict=verdict,
        spec_ref=_SPEC_REF_VALID,
        source_commit_sha=head_sha,
        alignment_basis=_ALIGNMENT_BASIS_VALID,
        equiv_report_path=str(equiv_report),
        transform_policy="ptrade-default/daily-bar-v1",
        source_strategy_sha256=_raw_sha(raw_strategy),
        source_strategy_path=None if use_source_import_report else str(raw_strategy),
        db_path_requested=db_requested,
        db_path_used=db_used,
        db_fallback_reason=db_fallback_reason,
        producer_commit=head_sha,
        created_at=created_at,
    )

    manifest_path = (
        Path(str(backtest_file) + ".handoff.json")
        if with_sidecar
        else target_dir / "handoff_manifest.json"
    )
    manifest_text = json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n"
    manifest_path.write_text(manifest_text, encoding="utf-8-sig" if with_bom else "utf-8")

    cfg_dict = {
        "strategy_id": artifact_id,
        "source": str(backtest_file),
        "execution": {"profile": "daily_eod_1450"},
        "output": {"root": str(out_root)},
    }
    if not with_sidecar:
        cfg_dict["handoff_manifest"] = str(manifest_path)

    cfg_path = tmp_path / "deploy.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg_dict, allow_unicode=True), encoding="utf-8")

    policy = operator_policy(
        source_roots=(src_root,),
        output_roots=(out_root,),
        allow_arbitrary=False,
    )
    return {
        "tmp": tmp_path,
        "raw_strategy": raw_strategy,
        "src_root": src_root,
        "out_root": out_root,
        "export_dir": export_dir,
        "target_dir": target_dir,
        "backtest_file": backtest_file,
        "align_report": align_report,
        "equiv_report": equiv_report,
        "manifest_path": manifest_path,
        "manifest_payload": manifest_payload,
        "cfg_path": cfg_path,
        "policy": policy,
        "head_sha": head_sha,
    }


def _rewrite_manifest(env: dict, mutate_fn, *, with_bom: bool = False) -> Path:
    data = json.loads(env["manifest_path"].read_text(encoding="utf-8-sig"))
    mutate_fn(data)
    env["manifest_path"].write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8-sig" if with_bom else "utf-8",
    )
    return env["manifest_path"]


# ------------------------------------------------------------------ 1. Constants & Spec


def test_contract_table_sha256_lf_crlf_invariant(tmp_path: Path):
    lf_bytes = b"api:\n  order:\n    backtest: true\n"
    crlf_bytes = lf_bytes.replace(b"\n", b"\r\n")
    p_lf = tmp_path / "contract_lf.yaml"
    p_crlf = tmp_path / "contract_crlf.yaml"
    p_lf.write_bytes(lf_bytes)
    p_crlf.write_bytes(crlf_bytes)

    h_lf = hm.compute_contract_table_sha256(p_lf)
    h_crlf = hm.compute_contract_table_sha256(p_crlf)
    assert h_lf == h_crlf == hashlib.sha256(lf_bytes).hexdigest()
    assert len(h_lf) == 64 and h_lf == h_lf.lower()

    real_sha = hm.compute_contract_table_sha256()
    assert len(real_sha) == 64
    assert real_sha == hashlib.sha256(
        (REPO / "quantstudio" / "ptrade_deploy" / "contract_table.yaml")
        .read_bytes()
        .replace(b"\r\n", b"\n")
        .replace(b"\r", b"\n")
    ).hexdigest()


def test_g6_transform_policy_aligned_with_compiler_registry():
    assert "ptrade-default" in _PROFILE_TEMPLATE_MAP
    expected = {"ptrade-default"} | {f"ptrade-default/{p}" for p in VALID_PROFILES}
    assert set(hm.ALLOWED_TRANSFORM_POLICIES) == expected
    for old_fabricated in ("ptrade_backtest_v1", "ptrade_daily_v1", "ptrade_minute_v1", "canonical_ptrade_v1"):
        assert old_fabricated not in hm.ALLOWED_TRANSFORM_POLICIES


def test_config_loads_optional_handoff_manifest():
    cfg_default = load_config_from_yaml(
        "strategy_id: s1\nsource: demo.py\nexecution:\n  profile: daily_eod_1450\n"
    )
    assert cfg_default.handoff_manifest == ""

    cfg_set = load_config_from_yaml(
        "strategy_id: s1\nsource: demo.py\nhandoff_manifest: demo.handoff.json\n"
        "execution:\n  profile: daily_eod_1450\n"
    )
    assert cfg_set.handoff_manifest == "demo.handoff.json"


# ------------------------------------------------------------------ 2. Happy Paths


def test_strict_gate_valid_17_fields_explicit_source_strategy_passes(tmp_path: Path):
    env = _make_handoff_env(tmp_path)
    report = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"]).to_dict()
    assert report["status"] == "PASS", report
    p0 = report["stages"]["P0_preflight"]
    assert p0["status"] == "PASS"
    assert p0["details"]["handoff_manifest_status"] == "VALID_PASS"
    assert p0["details"]["handoff_manifest"]["artifact_id"] == "demo_strategy"
    assert p0["details"]["handoff_manifest"]["source_strategy_verify"] == "RAW_FILE_MATCH"
    assert report["params"]["handoff_manifest_status"] == "VALID_PASS"


def test_strict_gate_nested_dir_sidecar_bom_and_source_import_report_passes(tmp_path: Path):
    env = _make_handoff_env(
        tmp_path,
        artifact_id="etf_hot_theme_rotation",
        nested_subdir="strategy",
        use_source_import_report=True,
        markdown_alignment_report=True,
        with_bom=True,
        with_sidecar=True,
        db_used="C:/temp/slice_quantstudio.db",
        db_fallback_reason="ISOLATED_SLICE_DB",
    )
    report = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"]).to_dict()
    assert report["status"] == "PASS", report
    p0 = report["stages"]["P0_preflight"]
    assert p0["details"]["handoff_manifest_status"] == "VALID_PASS"
    assert p0["details"]["handoff_manifest"]["db_fallback_used"] is True
    assert p0["details"]["handoff_manifest"]["db_fallback_reason"] == "ISOLATED_SLICE_DB"
    assert p0["details"]["handoff_manifest"]["source_strategy_verify"] == "RAW_FILE_MATCH"


# ------------------------------------------------------------------ 3. Schema & 17-field Completeness


_REQUIRED_17 = (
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


@pytest.mark.parametrize("missing_key", _REQUIRED_17)
def test_missing_any_of_17_required_fields_fails_closed(tmp_path: Path, missing_key: str):
    env = _make_handoff_env(tmp_path)
    _rewrite_manifest(env, lambda d: d.pop(missing_key, None))
    res = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res.passed
    assert res.error_codes


def test_unknown_extra_field_rejected_additional_properties_false(tmp_path: Path):
    env = _make_handoff_env(tmp_path)
    _rewrite_manifest(env, lambda d: d.__setitem__("unexpected_extra", "x"))
    res = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res.passed
    assert "HANDOFF_SCHEMA_INVALID" in res.error_codes


# ------------------------------------------------------------------ 4. Anti-Self-Ref, Anti-Swap & Hashes


def test_anti_self_reference_and_anti_swap_and_hash_tamper(tmp_path: Path):
    env = _make_handoff_env(tmp_path)

    # 1) equiv_report_path pointing to manifest itself -> blocked
    _rewrite_manifest(env, lambda d: d.__setitem__("equiv_report_path", str(env["manifest_path"])))
    res1 = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res1.passed
    assert "HANDOFF_SELF_REFERENCE" in res1.error_codes

    # 2) ptrade_backtest_path pointing to another valid file inside export dir -> anti-swap
    env2 = _make_handoff_env(tmp_path / "case2")
    other_py = env2["target_dir"] / "other_ptrade.py"
    other_py.write_text("def initialize(c):\n    pass\n", encoding="utf-8")
    _rewrite_manifest(
        env2,
        lambda d: (
            d.__setitem__("ptrade_backtest_path", str(other_py)),
            d.__setitem__("ptrade_backtest_sha256", _raw_sha(other_py)),
        ),
    )
    res2 = hm.validate_handoff_manifest(
        env2["manifest_path"],
        expected_source_path=env2["backtest_file"],
        policy=env2["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res2.passed
    assert "HANDOFF_SOURCE_MISMATCH" in res2.error_codes

    # 3) tampered contract_table_sha256 & equiv_report_sha256 & ptrade_backtest_sha256
    env3 = _make_handoff_env(tmp_path / "case3")
    _rewrite_manifest(
        env3,
        lambda d: (
            d.__setitem__("contract_table_sha256", "0" * 64),
            d.__setitem__("equiv_report_sha256", "1" * 64),
            d.__setitem__("ptrade_backtest_sha256", "2" * 64),
        ),
    )
    res3 = hm.validate_handoff_manifest(
        env3["manifest_path"],
        expected_source_path=env3["backtest_file"],
        policy=env3["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res3.passed
    assert "HANDOFF_CONTRACT_MISMATCH" in res3.error_codes
    assert "HANDOFF_HASH_MISMATCH" in res3.error_codes


# ------------------------------------------------------------------ 5. G1 - G8 Audit Conditions


def test_g1_artifact_id_must_match_export_dir_and_reject_traversal(tmp_path: Path):
    env = _make_handoff_env(tmp_path, artifact_id="demo_strategy")
    _rewrite_manifest(env, lambda d: d.__setitem__("artifact_id", "wrong_dir_name"))
    res = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res.passed
    assert "HANDOFF_ARTIFACT_DIR_MISMATCH" in res.error_codes

    _rewrite_manifest(env, lambda d: d.__setitem__("artifact_id", "../demo_strategy"))
    res2 = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res2.passed
    assert "HANDOFF_INVALID_ARTIFACT_ID" in res2.error_codes


def test_g2_spec_ref_must_match_active_version_and_section(tmp_path: Path):
    env = _make_handoff_env(tmp_path)
    for bad_ref in ("spec §5.1 v0.9", "spec §5.1 v2.0", "spec §9.9 v1.0", "v1.0"):
        _rewrite_manifest(env, lambda d, r=bad_ref: d.__setitem__("spec_ref", r))
        res = hm.validate_handoff_manifest(
            env["manifest_path"],
            expected_source_path=env["backtest_file"],
            policy=env["policy"],
            strict_gate=True,
            repo_root=REPO,
        )
        assert not res.passed, bad_ref
        assert "HANDOFF_SPEC_REF_MISMATCH" in res.error_codes


def test_g3_alignment_basis_and_verdict_consistent_with_report(tmp_path: Path):
    # JSON mismatch
    env_json = _make_handoff_env(tmp_path / "j", markdown_alignment_report=False)
    _rewrite_manifest(env_json, lambda d: d.__setitem__("alignment_basis", "window=WRONG"))
    res_j = hm.validate_handoff_manifest(
        env_json["manifest_path"],
        expected_source_path=env_json["backtest_file"],
        policy=env_json["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res_j.passed
    assert "HANDOFF_ALIGNMENT_BASIS_MISMATCH" in res_j.error_codes

    # JSON verdict contradiction
    env_v = _make_handoff_env(tmp_path / "jv", verdict="PASS")
    env_v["align_report"].write_text(
        json.dumps({"alignment_basis": _ALIGNMENT_BASIS_VALID, "alignment_verdict": "DEGRADED"}),
        encoding="utf-8",
    )
    res_v = hm.validate_handoff_manifest(
        env_v["manifest_path"],
        expected_source_path=env_v["backtest_file"],
        policy=env_v["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res_v.passed
    assert "HANDOFF_VERDICT_MISMATCH" in res_v.error_codes

    # Markdown mismatch
    env_md = _make_handoff_env(tmp_path / "md", markdown_alignment_report=True)
    _rewrite_manifest(env_md, lambda d: d.__setitem__("alignment_basis", "window=NOT_IN_MD"))
    res_md = hm.validate_handoff_manifest(
        env_md["manifest_path"],
        expected_source_path=env_md["backtest_file"],
        policy=env_md["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res_md.passed
    assert "HANDOFF_ALIGNMENT_BASIS_MISMATCH" in res_md.error_codes


def test_g4_strict_gate_containment_for_reports_and_manifest(tmp_path: Path):
    env = _make_handoff_env(tmp_path / "main")
    outside_equiv = tmp_path / "outside_equiv.json"
    outside_equiv.write_text("{}", encoding="utf-8")
    _rewrite_manifest(
        env,
        lambda d: (
            d.__setitem__("equiv_report_path", str(outside_equiv)),
            d.__setitem__("equiv_report_sha256", _raw_sha(outside_equiv)),
        ),
    )
    res = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res.passed
    assert "HANDOFF_PATH_POLICY_VIOLATION" in res.error_codes

    # Manifest file itself outside policy.source_roots -> run_deploy P0 FAIL
    outside_manifest = tmp_path / "outside.handoff.json"
    outside_manifest.write_text(env["manifest_path"].read_text(encoding="utf-8"), encoding="utf-8")
    rep = runner.run_deploy(
        str(env["cfg_path"]),
        policy=env["policy"],
        handoff_manifest=str(outside_manifest),
    ).to_dict()
    assert rep["status"] == "FAIL"
    assert rep["stages"]["P0_preflight"]["status"] == "FAIL"


def test_g5_commit_sha_strict_fail_closed_no_git_skip(tmp_path: Path):
    env = _make_handoff_env(tmp_path / "g5")
    # 1) Non-existent 40-hex commit in real repo -> FAIL
    _rewrite_manifest(
        env,
        lambda d: (
            d.__setitem__("source_commit_sha", "f" * 40),
            d.__setitem__("producer_commit", "e" * 40),
        ),
    )
    res_fake = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res_fake.passed
    assert "HANDOFF_INVALID_COMMIT" in res_fake.error_codes

    # 2) Valid repo HEAD SHA, but repo_root has NO .git under strict_gate=True -> MUST fail-closed (no SKIPPED_NO_REPO)
    env_nogit = _make_handoff_env(tmp_path / "nogit")
    fake_repo_root = tmp_path / "empty_no_git"
    fake_repo_root.mkdir()
    res_nogit = hm.validate_handoff_manifest(
        env_nogit["manifest_path"],
        expected_source_path=env_nogit["backtest_file"],
        policy=env_nogit["policy"],
        strict_gate=True,
        repo_root=fake_repo_root,
    )
    assert not res_nogit.passed
    assert "HANDOFF_INVALID_COMMIT" in res_nogit.error_codes


def test_g6_transform_policy_rejects_unregistered_values(tmp_path: Path):
    env = _make_handoff_env(tmp_path)
    _rewrite_manifest(env, lambda d: d.__setitem__("transform_policy", "ptrade_daily_v1"))
    res = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res.passed
    assert "HANDOFF_INVALID_TRANSFORM_POLICY" in res.error_codes


def test_g7_db_fallback_reason_whitelist_enforced(tmp_path: Path):
    env = _make_handoff_env(
        tmp_path / "unexplained",
        db_requested="D:/db/main.db",
        db_used="C:/tmp/slice.db",
        db_fallback_reason=None,
    )
    res1 = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res1.passed
    assert "HANDOFF_DB_FALLBACK_UNEXPLAINED" in res1.error_codes

    _rewrite_manifest(env, lambda d: d.__setitem__("db_fallback_reason", "manual adhoc override"))
    res2 = hm.validate_handoff_manifest(
        env["manifest_path"],
        expected_source_path=env["backtest_file"],
        policy=env["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res2.passed
    assert "HANDOFF_DB_FALLBACK_NOT_WHITELISTED" in res2.error_codes


def test_g8_source_strategy_sha256_verified_and_strict_unverifiable_fails(tmp_path: Path):
    # 1) Wrong sha256 against real source file -> mismatch
    env1 = _make_handoff_env(tmp_path / "g8a")
    _rewrite_manifest(env1, lambda d: d.__setitem__("source_strategy_sha256", "a" * 64))
    res1 = hm.validate_handoff_manifest(
        env1["manifest_path"],
        expected_source_path=env1["backtest_file"],
        policy=env1["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res1.passed
    assert "HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH" in res1.error_codes

    # 2) strict_gate=True with neither source_strategy_path nor source_import_report.json -> fail-closed
    env2 = _make_handoff_env(tmp_path / "g8b", use_source_import_report=False)
    _rewrite_manifest(env2, lambda d: d.pop("source_strategy_path", None))
    res2 = hm.validate_handoff_manifest(
        env2["manifest_path"],
        expected_source_path=env2["backtest_file"],
        policy=env2["policy"],
        strict_gate=True,
        repo_root=REPO,
    )
    assert not res2.passed
    assert "HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE" in res2.error_codes


# ------------------------------------------------------------------ 6. Rules 1/2/3 & Determinism


@pytest.mark.parametrize(
    ("verdict", "expected_status"),
    [("PASS", "PASS"), ("DEGRADED", "PASS"), ("FAIL", "FAIL"), ("UNKNOWN", "FAIL")],
)
def test_rule1_alignment_verdict_four_enum_semantics(tmp_path: Path, verdict: str, expected_status: str):
    env = _make_handoff_env(tmp_path, verdict=verdict)
    report = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"]).to_dict()
    assert report["status"] == expected_status, report
    if verdict == "DEGRADED":
        assert report["stages"]["P0_preflight"]["details"]["handoff_manifest_status"] == "VALID_DEGRADED"
        assert any("DEGRADED" in n for n in report["notes"])
    elif verdict in ("FAIL", "UNKNOWN"):
        assert report["stages"]["P0_preflight"]["status"] == "FAIL"
        assert "HANDOFF_VERDICT_BLOCKED" in (report["stages"]["P0_preflight"]["reason"] or "")


def test_rule3_absent_compat_vs_require_handoff_manifest(tmp_path: Path):
    env = _make_handoff_env(tmp_path, with_sidecar=False)
    # Remove handoff_manifest key from deploy.yaml
    cfg = yaml.safe_load(env["cfg_path"].read_text(encoding="utf-8"))
    cfg.pop("handoff_manifest", None)
    env["cfg_path"].write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    rep_compat = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"]).to_dict()
    assert rep_compat["status"] == "PASS", rep_compat
    assert rep_compat["stages"]["P0_preflight"]["details"]["handoff_manifest_status"] == "ABSENT_COMPAT"
    assert rep_compat["params"]["handoff_manifest_status"] == "ABSENT_COMPAT"
    assert any("ABSENT_COMPAT" in n for n in rep_compat["notes"])

    rep_req = runner.run_deploy(
        str(env["cfg_path"]),
        policy=env["policy"],
        require_handoff_manifest=True,
    ).to_dict()
    assert rep_req["status"] == "FAIL"
    assert rep_req["stages"]["P0_preflight"]["status"] == "FAIL"
    assert "HANDOFF_MISSING" in (rep_req["stages"]["P0_preflight"]["reason"] or "")


def test_naive_created_at_rejected_and_deliver_sha_invariant(tmp_path: Path):
    env = _make_handoff_env(tmp_path / "shared", created_at="2026-12-15T10:00:00+08:00")
    m1 = env["manifest_path"]
    m2 = env["target_dir"] / "handoff_manifest_t2.json"
    p2 = dict(env["manifest_payload"])
    p2["created_at"] = "2026-12-15T18:45:30+08:00"
    m2.write_text(json.dumps(p2, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rep1 = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"], handoff_manifest=str(m1)).to_dict()
    sha1 = {k: _raw_sha(Path(rep1["artifacts"][k])) for k in ("product", "report", "runbook")}
    rep2 = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"], handoff_manifest=str(m2)).to_dict()
    sha2 = {k: _raw_sha(Path(rep2["artifacts"][k])) for k in ("product", "report", "runbook")}
    assert rep1["status"] == "PASS" and rep2["status"] == "PASS"
    assert sha1 == sha2

    # Naive created_at (missing timezone) rejected
    _rewrite_manifest(env, lambda d: d.__setitem__("created_at", "2026-12-15T10:00:00"))
    rep_bad = runner.run_deploy(str(env["cfg_path"]), policy=env["policy"], handoff_manifest=str(m1)).to_dict()
    assert rep_bad["status"] == "FAIL"
    assert "HANDOFF_INVALID_TIMESTAMP" in (rep_bad["stages"]["P0_preflight"]["reason"] or "")


def test_policy_weaning_preserved():
    with pytest.raises(TypeError, match="policy"):
        runner.run_deploy("dummy.yaml")  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="policy"):
        runner.run_deploy("dummy.yaml", policy=None)  # type: ignore[arg-type]
