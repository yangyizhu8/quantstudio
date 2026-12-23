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


# [SDD-SYNC: v1.5 SPEC-W5-HANDOFF-001] 受控离线双报告，独立构造期望值。
import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor

from quantstudio.strategy_compiler import orchestrator as orchestration


def _put_json(path, obj):
    path.write_bytes(json.dumps(obj, ensure_ascii=False).encode())


def _get_json(path):
    return json.loads(path.read_bytes())


def _offline(tmp_path, verdict="PASS"):
    root = tmp_path / "managed"
    root.mkdir()
    inp = tmp_path / "inputs"
    inp.mkdir()
    db = tmp_path / "slice.db"
    import duckdb
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE TABLE snapshot AS SELECT 42 AS version")
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT version FROM snapshot").fetchone() == (42,)
    with db.open("rb") as opened:
        stat = os.fstat(opened.fileno())
    original, bt = inp / "original.py", inp / "demo_ptrade.py"
    original.write_bytes(b"# original\n")
    bt.write_bytes(b"# converted\n")
    now = "2025-02-10T12:00:00+08:00"
    sir = inp / "source_import_report.json"
    _put_json(sir, dict(status="PASS", strategy_id="demo", source_path="original.py",
                        created_at=now, design_metadata_resolution={"source_sha256": _raw_sha(original)}))
    day = "2025-02-07"
    basis = dict(start=day, end=day, universe=["000001.SZ"], benchmark="000300.SH",
                 fees="fee-v1", matching="open", data_version="snapshot-42")
    basis_text = json.dumps(basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    card = inp / "run_card.json"
    _put_json(card, dict(strategy_id="demo", run_id="run01", qmt_target=None, created_at=now,
                         status="PASS", profile={"ptrade_profile_id": "ptrade-default"},
                         validation={"source_import": "PASS", "api_portability": "PASS"},
                         data_window={"start": day, "end": day},
                         artifacts=[dict(name=p.name, path=str(p), sha256=_raw_sha(p)) for p in (bt, sir)]))
    side = dict(logic_sha256="a" * 64, selection=["000001.SZ"], nav="1.000")
    daily = [dict(date=day, local=side, ptrade=side)]
    metrics = [dict(name="return", unit="ratio", local="0.20", ptrade="0.20")]
    residuals = [dict(date=day, metric="return", unit="ratio", delta="0.00")]
    proof = inp / "evidence.json"
    common = dict(artifact_id="demo", run_id="run01", source_strategy_sha256=_raw_sha(original),
                  ptrade_backtest_sha256=_raw_sha(bt))
    _put_json(proof, dict(**common, basis=basis, trading_days=[day], daily=daily, metrics=metrics,
                          samples=[dict(date=day, **metrics[0])]))
    shared = dict(**common, alignment_basis=basis_text, completed_at=now,
                  evidence_sha256=_raw_sha(proof), diagnostic_only=False)
    ar, eq = inp / "alignment.json", inp / "equiv.json"
    _put_json(ar, dict(**shared, schema_id="w5.alignment/1", alignment_verdict=verdict, residuals=residuals))
    _put_json(eq, dict(**shared, schema_id="w5.equivalence/1", verdict=verdict, daily=daily, metrics=metrics))
    credential = tmp_path / "credential.json"
    _put_json(credential, dict(**common, target="dual", source_commit_sha=_repo_head_sha(),
                               transform_policy="ptrade-default", approved_rule="exact/1",
                               alignment_verdict=verdict, equiv_verdict=verdict, issued_at=now,
                               db_path_requested=str(db), db_path_used=str(db),
                               db_identity=[stat.st_dev, stat.st_ino],
                               contract_sha256=_raw_sha(hm.DEFAULT_CONTRACT_TABLE_PATH),
                               hashes={p.name: _raw_sha(p) for p in inp.iterdir()}))
    return dict(inputs=inp, credential=credential, credential_sha256=_raw_sha(credential),
                managed_root=root, policy=operator_policy(source_roots=(root,)),
                approved_version="v1.5", cancelled=lambda: False)


def _refresh(req, **updates):
    cred = _get_json(req["credential"])
    cred.update(updates)
    cred["hashes"] = {p.name: _raw_sha(p) for p in req["inputs"].iterdir()}
    _put_json(req["credential"], cred)
    req["credential_sha256"] = _raw_sha(req["credential"])


def _blocked(req):
    with pytest.raises((ValueError, OSError)):
        orchestration.run_managed_w5(**req)
    assert not list(req["managed_root"].rglob("complete.json"))


def test_managed_w5_chain(tmp_path, monkeypatch):
    req = _offline(tmp_path)
    events = []
    monkeypatch.setattr(runner, "run_deploy", lambda *a, **kw: pytest.fail("不得部署"))

    def spy(name):
        original = getattr(hm, name)

        def call(*a, **kw):
            events.append(name)
            if name == "validate_handoff_manifest":
                assert kw["strict_gate"] and not kw["allow_no_git_repo"]
                assert kw["expected_spec_version"] == "v1.5"
                assert kw["repo_root"] == REPO
            return original(*a, **kw)

        monkeypatch.setattr(hm, name, call)

    assert hasattr(orchestration, "run_managed_w5")
    assert hasattr(orchestration, "finalize_w5_handoff")
    for name in ("build_handoff_manifest", "write_handoff_manifest",
                 "validate_handoff_manifest", "_publish_w5", "_commit_w5"):
        spy(name)
    result = orchestration.run_managed_w5(**req)
    assert events == ["build_handoff_manifest", "write_handoff_manifest",
                      "validate_handoff_manifest", "_publish_w5", "validate_handoff_manifest", "_commit_w5"]
    assert result["handoff"] == "VALID_PASS" and result["deployment"] == "NOT_RUN"
    package = req["managed_root"] / "demo/run01"
    manifest = _get_json(package / "handoff.json")
    cred = _get_json(req["credential"])
    assert manifest == dict(artifact_id="demo", spec_ref="spec §5.1 v1.5",
                            ptrade_backtest_path="backtest.py", ptrade_backtest_sha256=_raw_sha(package / "backtest.py"),
                            alignment_report_path="alignment.json", alignment_verdict="PASS",
                            alignment_basis=_get_json(package / "alignment.json")["alignment_basis"],
                            source_commit_sha=_repo_head_sha(), producer_commit=_repo_head_sha(),
                            equiv_report_path="equiv.json", equiv_report_sha256=_raw_sha(package / "equiv.json"),
                            contract_table_sha256=hashlib.sha256(hm.DEFAULT_CONTRACT_TABLE_PATH.read_bytes()
                                                                .replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest(),
                            transform_policy="ptrade-default", source_strategy_sha256=_raw_sha(package / "original.py"),
                            db_path_used=cred["db_path_used"], db_path_requested=cred["db_path_requested"],
                            created_at=manifest["created_at"])
    assert len(manifest) == 17
    index = _get_json(package / "index.json")
    receipt = _get_json(package / "complete.json")
    assert receipt["index_sha256"] == _raw_sha(package / "index.json")
    assert dt.datetime.fromisoformat(cred["issued_at"]) <= dt.datetime.fromisoformat(
        manifest["created_at"]) <= dt.datetime.fromisoformat(receipt["completed_at"])
    assert set(index["files"]) == {"original.py", "backtest.py", "source_import_report.json",
                                   "alignment.json", "equiv.json", "handoff.json"}
    for key, value in index["files"].items():
        assert value == {"size": (package / key).stat().st_size, "sha256": _raw_sha(package / key)}
    assert index["credential"]["sha256"] == _raw_sha(req["credential"])
    assert not list(tmp_path.rglob("*.handoff.json"))
    assert hm.verify_w5_receipt(**req) == receipt
    (package / "equiv.json").write_bytes(b"{}")
    with pytest.raises(ValueError):
        hm.verify_w5_receipt(**req)


@pytest.mark.parametrize("verdict", ["FAIL", "UNKNOWN", "DEGRADED", "OTHER"])
def test_managed_w5_verdict(tmp_path, verdict):
    req = _offline(tmp_path, verdict)
    if verdict == "DEGRADED":
        result = orchestration.run_managed_w5(**req)
        assert result["handoff"] == "VALID_DEGRADED" and result["warnings"] and result["pending"]
        assert not list(tmp_path.rglob("complete.json"))
    else:
        _blocked(req)


@pytest.mark.parametrize("field", hm.REQUIRED_FIELDS)
@pytest.mark.parametrize("missing", [True, False])
def test_managed_w5_fields(tmp_path, monkeypatch, field, missing):
    req = _offline(tmp_path)
    write = hm.write_handoff_manifest

    def corrupt(path, payload):
        changed = payload.copy()
        if missing:
            del changed[field]
        else:
            changed[field] = "swapped"
        return write(path, changed)

    monkeypatch.setattr(hm, "write_handoff_manifest", corrupt)
    _blocked(req)


@pytest.mark.parametrize("case", [
    "basis", "batch", "date", "duplicate", "extra", "nan", "diagnostic", "blank", "format",
    "nozone", "future", "precision", "unit", "missing_day", "logic", "selection", "nav",
    "summary", "metric", "duplicate_metric", "conflict", "swap", "no_proof", "fallback",
    "db_identity", "different_db", "commit", "policy", "qmt", "version", "rule", "card",
    "sir", "hardlink", "cancel", "broad", "target", "alias", "partial", "fsync", "late",
    "after_publish", "missing_report", "stage_link", "after_validate", "wrong_receipt",
])
def test_managed_w5_reject(tmp_path, monkeypatch, case):
    req = _offline(tmp_path)
    inp = req["inputs"]
    ar, eq = inp / "alignment.json", inp / "equiv.json"
    a, b = _get_json(ar), _get_json(eq)
    if case == "basis":
        a["alignment_basis"] = b["alignment_basis"] = "unverified"
    elif case == "batch":
        a["run_id"] = "another"
    elif case == "date":
        a["residuals"][0]["date"] = "2025-02-29"
    elif case == "extra":
        b["unexpected"] = True
    elif case == "diagnostic":
        a["diagnostic_only"] = True
    elif case == "blank":
        a["artifact_id"] = " "
    elif case == "format":
        a["completed_at"] = "2025-02-30T12:00:00Z"
    elif case == "nozone":
        b["completed_at"] = "2025-02-10T12:00:00"
    elif case == "future":
        b["completed_at"] = "2099-02-10T12:00:00Z"
    elif case == "precision":
        a["residuals"][0]["delta"] = "0." + "0" * 50 + "1"
    elif case == "unit":
        a["residuals"][0]["unit"] = "percent"
    elif case == "missing_day":
        b["daily"] *= 2
    elif case in ("logic", "selection", "nav"):
        key, val = {"logic": ("logic_sha256", "b" * 64), "selection": ("selection", []),
                    "nav": ("nav", "1.00001")}[case]
        b["daily"][0]["ptrade"][key] = val
    elif case == "summary":
        del b["daily"]
    elif case == "metric":
        b["metrics"][0]["ptrade"] = "1"
    elif case == "duplicate_metric":
        b["metrics"] *= 2
    elif case == "conflict":
        b["verdict"] = "DEGRADED"
    _put_json(ar, a)
    _put_json(eq, b)
    if case == "duplicate":
        ar.write_bytes(b'{"artifact_id":"demo",' + ar.read_bytes()[1:])
    if case == "nan":
        eq.write_bytes(eq.read_bytes().replace(b'"1.000"', b'NaN'))
    if case == "no_proof":
        (inp / "evidence.json").write_bytes(b"{}")
    if case in ("card", "sir"):
        p = inp / ("run_card.json" if case == "card" else "source_import_report.json")
        obj = _get_json(p)
        obj.update({"run_id": "other"} if case == "card" else {"source_path": "../original.py"})
        _put_json(p, obj)
    updates = {"fallback": dict(db_fallback_reason="ISOLATED_SLICE_DB"),
               "different_db": dict(db_path_used=str(ar)), "db_identity": dict(db_identity=[0, 0]),
               "commit": dict(source_commit_sha="0" * 40), "policy": dict(transform_policy="bad"),
               "qmt": dict(target="qmt"), "rule": dict(approved_rule="")}.get(case, {})
    _refresh(req, **updates)
    if case == "swap":
        eq.write_bytes(eq.read_bytes() + b" ")
    if case == "version":
        req["approved_version"] = "v1.0"
    if case == "hardlink":
        (tmp_path / "alias").hardlink_to(eq)
    if case == "cancel":
        req["cancelled"] = lambda: True
    if case == "broad":
        req["policy"] = operator_policy(source_roots=(tmp_path, req["managed_root"]))
    if case == "target":
        (req["managed_root"] / "demo/run01").mkdir(parents=True)
    if case == "alias":
        (req["managed_root"] / "DEMO").mkdir()
    if case == "partial":
        monkeypatch.setattr(hm, "write_handoff_manifest", lambda p, obj: p.write_bytes(b"{"))
    if case == "fsync":
        def fail_flush(path):
            raise OSError("flush")
        monkeypatch.setattr(hm, "_sync_w5_dir", fail_flush)
    if case == "late":
        req["cancelled"] = lambda: (req["managed_root"] / "demo/run01").exists()
    if case in ("after_publish", "missing_report"):
        publish = hm._publish_w5

        def replace(stage, final):
            publish(stage, final)
            if case == "missing_report":
                (final / "alignment.json").rename(final / "renamed.json")
            else:
                (final / "backtest.py").write_bytes(b"substitute")

        monkeypatch.setattr(hm, "_publish_w5", replace)
    if case == "stage_link":
        original = hm.write_handoff_manifest

        def link(path, obj):
            original(path, obj)
            (tmp_path / "linked").hardlink_to(path)

        monkeypatch.setattr(hm, "write_handoff_manifest", link)
    if case == "after_validate":
        validate = hm.validate_handoff_manifest

        def tamper(path, **kw):
            result = validate(path, **kw)
            (path.parent / "alignment.json").write_bytes(b"{}")
            return result

        monkeypatch.setattr(hm, "validate_handoff_manifest", tamper)
    if case == "wrong_receipt":
        monkeypatch.setattr(hm, "_commit_w5", lambda *args: None)
    _blocked(req)


def test_managed_w5_concurrent(tmp_path):
    req = _offline(tmp_path)

    def run(_):
        try:
            return orchestration.run_managed_w5(**req)["handoff"]
        except (ValueError, OSError):
            return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, range(2))) == ["VALID_PASS", "blocked"]
    assert len(list(tmp_path.rglob("complete.json"))) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows 真实 Junction")
def test_managed_w5_junction(tmp_path):
    import _winapi
    req = _offline(tmp_path)
    link = tmp_path / "junction"
    _winapi.CreateJunction(str(req["inputs"]), str(link))
    req["inputs"] = link
    _blocked(req)



def test_managed_w5_legacy_boundaries(tmp_path, monkeypatch):
    """保留旧版直写、只核自身摘要、默认版本限制的反证。"""
    env = _make_handoff_env(tmp_path)
    manifest = env["manifest_path"]
    kw = dict(expected_source_path=env["backtest_file"], policy=env["policy"],
              strict_gate=True, repo_root=REPO, allow_no_git_repo=False)
    payload = env["manifest_payload"].copy()
    env["equiv_report"].write_bytes(b'{"other_run":true}')
    payload["equiv_report_sha256"] = _raw_sha(env["equiv_report"])
    hm.write_handoff_manifest(manifest, payload)
    assert hm.validate_handoff_manifest(manifest, **kw).status == "VALID_PASS"
    payload["spec_ref"] = "spec §5.1 v1.5"
    hm.write_handoff_manifest(manifest, payload)
    assert "HANDOFF_SPEC_REF_MISMATCH" in hm.validate_handoff_manifest(manifest, **kw).error_codes

    def interrupt(path, *args, **kwargs):
        path.write_bytes(b"{")
        raise OSError("interrupted")

    monkeypatch.setattr(Path, "write_text", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        hm.write_handoff_manifest(manifest, payload)
    assert manifest.read_bytes() == b"{"


@pytest.mark.parametrize("name", ["..", ".", "x:y", "CON", "prn.json", "name.", "name ", "a/b", "a\\b"])
def test_managed_w5_unsafe_name(name):
    with pytest.raises(ValueError):
        hm._w5_name(name)


@pytest.mark.parametrize("name", ["isjunction", "tag", "attributes"])
def test_managed_w5_reparse_ancestor(tmp_path, monkeypatch, name):
    import types
    req = _offline(tmp_path)
    ancestor = tmp_path
    if name == "isjunction":
        monkeypatch.setattr(os.path, "isjunction", lambda p: p == ancestor, raising=False)
    else:
        original = Path.lstat

        def altered(path):
            st = original(path)
            if path != ancestor:
                return st
            values = {k: getattr(st, k) for k in dir(st) if k.startswith("st_")}
            values["st_reparse_tag" if name == "tag" else "st_file_attributes"] = 1024
            return types.SimpleNamespace(**values)

        monkeypatch.setattr(Path, "lstat", altered)
    with pytest.raises(ValueError):
        orchestration.run_managed_w5(**req)


def test_managed_w5_existing_target_race(tmp_path, monkeypatch):
    req = _offline(tmp_path)
    original = hm._publish_w5

    def race(stage, final):
        final.mkdir()
        (final / "keep").write_bytes(b"other")
        original(stage, final)

    monkeypatch.setattr(hm, "_publish_w5", race)
    _blocked(req)
    assert (req["managed_root"] / "demo/run01/keep").read_bytes() == b"other"



@pytest.mark.parametrize("case", ["metric", "residual", "daily", "proof_hash", "reverse", "cancelled_after"])
def test_managed_w5_bound_evidence(tmp_path, case):
    """同时换报告和本地摘要也不能越过独立证据与逐项复算。"""
    req = _offline(tmp_path)
    inp = req["inputs"]
    proof, ar, eq = (inp / n for n in ("evidence.json", "alignment.json", "equiv.json"))
    p, a, b = map(_get_json, (proof, ar, eq))
    if case == "metric":
        p["metrics"][0]["ptrade"] = b["metrics"][0]["ptrade"] = "0.20000000000000000000000000000001"
    elif case == "residual":
        p["samples"][0]["ptrade"] = "0.20000000000000000000000000000001"
    elif case == "daily":
        p["daily"][0]["ptrade"]["nav"] = b["daily"][0]["ptrade"]["nav"] = "1.001"
    elif case == "proof_hash":
        p["basis"]["fees"] = "changed"
    elif case == "reverse":
        a["completed_at"] = "2025-02-01T12:00:00+08:00"
    else:
        req["cancelled"] = lambda: bool(list(req["managed_root"].rglob("complete.json")))
        result = orchestration.run_managed_w5(**req)
        assert result["cancelled_after_commit"] and result["handoff"] == "VALID_PASS"
        assert hm.verify_w5_receipt(**req)
        return
    _put_json(proof, p)
    a["evidence_sha256"] = b["evidence_sha256"] = _raw_sha(proof)
    _put_json(ar, a)
    _put_json(eq, b)
    _refresh(req)
    _blocked(req)


@pytest.mark.parametrize("part", ["index.json", "complete.json", "handoff.json", "original.py"])
def test_managed_w5_committed_tamper(tmp_path, part):
    req = _offline(tmp_path)
    orchestration.run_managed_w5(**req)
    package = req["managed_root"] / "demo/run01"
    (package / part).write_bytes(b"{}")
    with pytest.raises(ValueError):
        hm.verify_w5_receipt(**req)

@pytest.mark.parametrize("cut", ["build_handoff_manifest", "write_handoff_manifest",
                                 "validate_handoff_manifest", "_publish_w5", "final_read", "_commit_w5"])
def test_managed_w5_interrupted_step(tmp_path, monkeypatch, cut):
    req = _offline(tmp_path)
    name = "validate_handoff_manifest" if cut == "final_read" else cut
    real = getattr(hm, name)

    def interrupt(*args, **kwargs):
        if cut == "final_read" and args[0].parent.name != "run01":
            return real(*args, **kwargs)
        raise OSError("interrupted " + cut)

    monkeypatch.setattr(hm, name, interrupt)
    _blocked(req)
