# -*- coding: utf-8 -*-
"""W5 -> W2 17-field Handoff Manifest validation & builder (spec v1.0 §5.1 / RFP-M2-002).

Strictly implements:
- All 17 required fields in spec §5.1 + controlled optional db_fallback_reason & source_strategy_path
- Audit rules 1/2/3 (UNKNOWN blocked, single-source LF contract_table sha256, ABSENT_COMPAT toggle)
- Audit conditions G1-G8 (fail-closed in strict_gate=True mode)
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from quantstudio.core.path_policy import PathPolicy, PathPolicyError, is_within
from quantstudio.strategy_compiler.design_metadata import VALID_PROFILES
from quantstudio.strategy_compiler.render import _PROFILE_TEMPLATE_MAP

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONTRACT_TABLE_PATH = Path(__file__).resolve().parent / "contract_table.yaml"
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "w5_w2_handoff_manifest.schema.json"
HANDOFF_SIDECAR_SUFFIX = ".handoff.json"

ACTIVE_SPEC_VERSION = "v1.0"
ACTIVE_SPEC_SECTIONS = frozenset({"§4.5", "§5.1"})

ALLOWED_VERDICTS = frozenset({"PASS", "DEGRADED", "FAIL", "UNKNOWN"})
BLOCKED_VERDICTS = frozenset({"FAIL", "UNKNOWN"})

_PTRADE_PROFILE_ID = "ptrade-default"
if _PTRADE_PROFILE_ID not in _PROFILE_TEMPLATE_MAP:  # pragma: no cover
    raise RuntimeError(f"Missing {_PTRADE_PROFILE_ID!r} in _PROFILE_TEMPLATE_MAP")

#: G6: Derived directly from compiler registry (_PROFILE_TEMPLATE_MAP + design_metadata.VALID_PROFILES).
ALLOWED_TRANSFORM_POLICIES = frozenset(
    {_PTRADE_PROFILE_ID, *(f"{_PTRADE_PROFILE_ID}/{prof}" for prof in VALID_PROFILES)}
)

#: G7: Controlled whitelist for db fallback explanation.
ALLOWED_DB_FALLBACK_REASONS = frozenset({
    "ISOLATED_SLICE_DB",
    "TEMP_DATA_ROOT_OVERRIDE",
    "READONLY_REPLICA_MIRROR",
    "PROJECT_DATA_DB_FALLBACK",
})

REQUIRED_FIELDS = (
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

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_SPEC_REF_RE = re.compile(r"^spec\s+(§[0-9]+(?:\.[0-9]+)*)\s+(v\d+\.\d+)$")


@dataclass
class HandoffValidationResult:
    passed: bool
    status: str  # VALID_PASS | VALID_DEGRADED | FAIL
    manifest_path: Optional[str] = None
    error_codes: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)


def compute_contract_table_sha256(contract_path: Path | str | None = None) -> str:
    """Single source of truth for contract_table.yaml SHA-256 (LF normalized)."""
    p = Path(contract_path) if contract_path else DEFAULT_CONTRACT_TABLE_PATH
    raw = p.read_bytes()
    norm = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(norm).hexdigest()


def compute_raw_file_sha256(path: Path | str) -> str:
    """Raw file content SHA-256 (64 lowercase hex)."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _norm_whitespace(text: str) -> str:
    return " ".join(str(text).split())


def _norm_db_path(value: str) -> str:
    return os.path.normcase(str(value).replace("\\", "/").strip())


def _is_same_file_or_path(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(str(a.resolve(strict=False))) == os.path.normcase(
        str(b.resolve(strict=False))
    )


def _resolve_ref_path(raw_val: str, manifest_dir: Path, repo_root: Path) -> Path:
    p = Path(raw_val).expanduser()
    if p.is_absolute():
        return p
    cand_manifest = manifest_dir / p
    if cand_manifest.exists():
        return cand_manifest
    cand_repo = repo_root / p
    if cand_repo.exists():
        return cand_repo
    return cand_manifest


def _check_no_symlink(p: Path) -> None:
    if p.is_symlink():
        raise PathPolicyError("PATH_SYMLINK_ESCAPE", "路径包含符号链接", path=p)
    for parent in p.parents:
        if parent.is_symlink():
            raise PathPolicyError("PATH_SYMLINK_ESCAPE", "路径包含符号链接", path=p)


def _verify_git_commit(
    sha: str,
    repo_root: Path,
    *,
    strict_gate: bool,
    allow_no_git_repo: bool,
) -> Tuple[bool, str, Optional[str]]:
    if not _HEX40_RE.match(sha):
        return False, "INVALID_FORMAT", f"commit SHA 须为 40 位小写 hex: {sha!r}"
    git_marker = repo_root / ".git"
    if not git_marker.exists():
        if not strict_gate and allow_no_git_repo:
            return True, "SKIPPED_NO_REPO", None
        return False, "NO_GIT_REPO", f"缺少 Git 仓库目录，strict_gate 下拒绝跳过校验: {repo_root}"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "-t", sha],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:
        return False, "GIT_EXEC_FAILED", f"git cat-file 执行失败: {exc}"
    if proc.returncode != 0 or proc.stdout.strip() != "commit":
        return False, "NOT_A_COMMIT", f"commit 对象不存在或非 commit ({sha}): {proc.stderr.strip()}"
    return True, "GIT_COMMIT_VERIFIED", None


def _run_schema_check(payload: Dict[str, Any]) -> Optional[str]:
    if not SCHEMA_PATH.is_file():
        return f"Schema 文件缺失: {SCHEMA_PATH}"
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    try:
        import jsonschema  # type: ignore

        jsonschema.validate(instance=payload, schema=schema)
        return None
    except ImportError:
        return None
    except Exception as exc:
        return f"Schema 校验失败: {getattr(exc, 'message', str(exc))}"


def resolve_manifest_path(
    config_path: Path,
    cfg_handoff_manifest: str,
    explicit_handoff_manifest: Optional[str],
    source_path: Path,
) -> Tuple[Optional[Path], str]:
    """Resolve handoff manifest path by priority: explicit > config > sidecar > absent."""
    if explicit_handoff_manifest is not None and str(explicit_handoff_manifest).strip():
        p = Path(str(explicit_handoff_manifest).strip()).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return p, "explicit"
    if cfg_handoff_manifest and str(cfg_handoff_manifest).strip():
        p = Path(str(cfg_handoff_manifest).strip()).expanduser()
        if not p.is_absolute():
            cand = config_path.resolve(strict=False).parent / p
            p = cand if cand.exists() else (Path.cwd() / p)
        return p, "config"
    sidecar = Path(str(source_path) + HANDOFF_SIDECAR_SUFFIX)
    if sidecar.exists() or sidecar.is_symlink():
        return sidecar, "sidecar"
    return None, "absent"


def build_handoff_manifest(
    *,
    artifact_id: str,
    ptrade_backtest_path: str,
    alignment_report_path: str,
    alignment_verdict: str,
    spec_ref: str,
    source_commit_sha: str,
    alignment_basis: str,
    equiv_report_path: str,
    transform_policy: str,
    source_strategy_sha256: str,
    db_path_requested: str,
    db_path_used: str,
    producer_commit: str,
    created_at: str,
    db_fallback_reason: Optional[str] = None,
    source_strategy_path: Optional[str] = None,
    contract_path: Path | str | None = None,
) -> Dict[str, Any]:
    """Build a spec §5.1 compliant handoff manifest dictionary."""
    payload: Dict[str, Any] = {
        "artifact_id": artifact_id,
        "ptrade_backtest_path": ptrade_backtest_path,
        "ptrade_backtest_sha256": compute_raw_file_sha256(ptrade_backtest_path),
        "alignment_report_path": alignment_report_path,
        "alignment_verdict": alignment_verdict,
        "spec_ref": spec_ref,
        "source_commit_sha": source_commit_sha,
        "alignment_basis": alignment_basis,
        "equiv_report_path": equiv_report_path,
        "equiv_report_sha256": compute_raw_file_sha256(equiv_report_path),
        "contract_table_sha256": compute_contract_table_sha256(contract_path),
        "transform_policy": transform_policy,
        "source_strategy_sha256": source_strategy_sha256,
        "db_path_requested": db_path_requested,
        "db_path_used": db_path_used,
        "producer_commit": producer_commit,
        "created_at": created_at,
    }
    if db_fallback_reason:
        payload["db_fallback_reason"] = db_fallback_reason
    if source_strategy_path:
        payload["source_strategy_path"] = source_strategy_path
    return payload


def write_handoff_manifest(path: Path | str, payload: Dict[str, Any]) -> Path:
    out = Path(path)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def validate_handoff_manifest(
    manifest_path: Path | str,
    *,
    expected_source_path: Path | str,
    policy: PathPolicy,
    strict_gate: bool,
    repo_root: Path | str | None = None,
    contract_path: Path | str | None = None,
    expected_spec_version: str = ACTIVE_SPEC_VERSION,
    allow_no_git_repo: bool = False,
) -> HandoffValidationResult:
    """Validate handoff manifest against spec §5.1 17 fields and audit gates G1-G8."""
    errors: List[str] = []
    error_codes: List[str] = []
    warnings: List[str] = []

    def _add_err(code: str, msg: str) -> None:
        if code not in error_codes:
            error_codes.append(code)
        errors.append(f"[{code}] {msg}")

    root = Path(repo_root) if repo_root else _REPO_ROOT
    exp_src = Path(expected_source_path).expanduser()
    if not exp_src.is_absolute():
        exp_src = exp_src.resolve(strict=False)

    m_raw_path = Path(manifest_path).expanduser()
    if not m_raw_path.is_absolute():
        m_raw_path = (exp_src.parent / m_raw_path).resolve(strict=False)

    # G4: manifest file containment under strict_gate
    if strict_gate:
        try:
            m_abs = policy.ensure_source(m_raw_path, suffix=None)
        except PathPolicyError as exc:
            code = "HANDOFF_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
            _add_err(code, f"manifest 路径校验失败 ({exc.code}): {exc}")
            return HandoffValidationResult(
                passed=False,
                status="FAIL",
                manifest_path=str(m_raw_path),
                error_codes=error_codes,
                errors=errors,
            )
    else:
        if not m_raw_path.is_file():
            _add_err("HANDOFF_MISSING", f"manifest 文件不存在: {m_raw_path}")
            return HandoffValidationResult(
                passed=False,
                status="FAIL",
                manifest_path=str(m_raw_path),
                error_codes=error_codes,
                errors=errors,
            )
        m_abs = m_raw_path.resolve(strict=False)

    manifest_dir = m_abs.parent

    try:
        payload = json.loads(m_abs.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        _add_err("HANDOFF_INVALID_JSON", f"manifest JSON 解析失败: {exc}")
        return HandoffValidationResult(
            passed=False,
            status="FAIL",
            manifest_path=str(m_abs),
            error_codes=error_codes,
            errors=errors,
        )

    if not isinstance(payload, dict):
        _add_err("HANDOFF_INVALID_JSON", f"manifest 根节点应为 JSON 对象，实际为 {type(payload).__name__}")
        return HandoffValidationResult(
            passed=False,
            status="FAIL",
            manifest_path=str(m_abs),
            error_codes=error_codes,
            errors=errors,
        )

    schema_err = _run_schema_check(payload)
    if schema_err:
        _add_err("HANDOFF_SCHEMA_INVALID", schema_err)

    for key in REQUIRED_FIELDS:
        if key not in payload or (isinstance(payload[key], str) and not payload[key].strip()):
            _add_err("HANDOFF_MISSING_FIELD", f"缺少或空置必填字段: {key}")

    # 1. artifact_id + G1 export directory check
    artifact_id = payload.get("artifact_id", "")
    if isinstance(artifact_id, str):
        aid = artifact_id.strip()
        if not aid or "/" in aid or "\\" in aid or ".." in aid or aid in (m_abs.name, m_abs.stem):
            _add_err("HANDOFF_INVALID_ARTIFACT_ID", f"artifact_id 非法或自指: {artifact_id!r}")
    else:
        aid = ""
        _add_err("HANDOFF_INVALID_ARTIFACT_ID", "artifact_id 须为字符串")

    # 2 & 3. ptrade_backtest_path + anti-swap + anti-self-ref + sha256 + G1
    bt_raw = payload.get("ptrade_backtest_path")
    bt_abs: Optional[Path] = None
    if isinstance(bt_raw, str) and bt_raw.strip():
        bt_cand = _resolve_ref_path(bt_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(bt_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "ptrade_backtest_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                bt_abs = policy.ensure_source(bt_cand, suffix=".py")
            except PathPolicyError as exc:
                _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"ptrade_backtest_path 越界 ({exc.code}): {exc}")
        elif bt_cand.is_file():
            bt_abs = bt_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_SOURCE_MISMATCH", f"ptrade_backtest_path 文件不存在: {bt_cand}")

        if bt_abs is not None:
            if not _is_same_file_or_path(bt_abs, exp_src):
                _add_err(
                    "HANDOFF_SOURCE_MISMATCH",
                    f"ptrade_backtest_path ({bt_abs}) 与 deploy source ({exp_src}) 不是同一物理文件",
                )
            bt_sha_exp = str(payload.get("ptrade_backtest_sha256") or "")
            if not _HEX64_RE.match(bt_sha_exp):
                _add_err("HANDOFF_INVALID_HASH", f"ptrade_backtest_sha256 格式非法: {bt_sha_exp!r}")
            else:
                actual_bt_sha = compute_raw_file_sha256(bt_abs)
                if actual_bt_sha != bt_sha_exp:
                    _add_err(
                        "HANDOFF_HASH_MISMATCH",
                        f"ptrade_backtest_sha256 不匹配: expected={bt_sha_exp}, actual={actual_bt_sha}",
                    )
            # G1: export directory check
            if aid:
                matched_root = None
                for r in policy.source_roots:
                    if is_within(bt_abs, (r,)):
                        matched_root = r.resolve(strict=False)
                        break
                if matched_root is not None:
                    rel_parts = bt_abs.resolve(strict=False).relative_to(matched_root).parts
                    if len(rel_parts) < 2 or aid != rel_parts[0]:
                        _add_err(
                            "HANDOFF_ARTIFACT_DIR_MISMATCH",
                            f"artifact_id ({aid!r}) 与导出目录一级名称 ({rel_parts[0] if len(rel_parts) >= 2 else '<root>'}) 不一致",
                        )
                else:
                    dir_cands = {bt_abs.parent.name, bt_abs.parent.parent.name}
                    if aid not in dir_cands:
                        _add_err(
                            "HANDOFF_ARTIFACT_DIR_MISMATCH",
                            f"artifact_id ({aid!r}) 与导出目录 ({bt_abs.parent.name}) 不一致",
                        )

    # 4 & 5 & 8. alignment_report_path + G4 + G3 + alignment_verdict (Rule 1)
    verdict = str(payload.get("alignment_verdict") or "")
    if verdict not in ALLOWED_VERDICTS:
        _add_err("HANDOFF_VERDICT_BLOCKED", f"alignment_verdict 非法枚举: {verdict!r}")
    elif verdict in BLOCKED_VERDICTS:
        _add_err("HANDOFF_VERDICT_BLOCKED", f"alignment_verdict={verdict} 阻断部署（fail-closed）")
    elif verdict == "DEGRADED":
        warnings.append(f"alignment_verdict=DEGRADED：双端对齐处于降级状态（artifact_id={aid}）")

    ar_raw = payload.get("alignment_report_path")
    ar_abs: Optional[Path] = None
    if isinstance(ar_raw, str) and ar_raw.strip():
        ar_cand = _resolve_ref_path(ar_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(ar_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "alignment_report_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                ar_abs = policy.ensure_source(ar_cand, suffix=None)
            except PathPolicyError as exc:
                code = "HANDOFF_REPORT_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
                _add_err(code, f"alignment_report_path 校验失败 ({exc.code}): {exc}")
        elif ar_cand.is_file():
            ar_abs = ar_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_REPORT_MISSING", f"alignment_report_path 文件不存在: {ar_cand}")

    # G3: alignment_basis & verdict consistency with alignment_report
    basis_val = payload.get("alignment_basis")
    if ar_abs is not None and isinstance(basis_val, str) and basis_val.strip():
        try:
            ar_text = ar_abs.read_text(encoding="utf-8-sig")
        except Exception as exc:
            _add_err("HANDOFF_REPORT_MISSING", f"alignment_report 读取失败: {exc}")
            ar_text = ""
        if not ar_text.strip():
            _add_err("HANDOFF_ALIGNMENT_BASIS_MISMATCH", "alignment_report 内容为空")
        else:
            norm_manifest_basis = _norm_whitespace(basis_val)
            parsed_json = None
            try:
                parsed_json = json.loads(ar_text)
            except Exception:
                parsed_json = None
            if isinstance(parsed_json, dict):
                rep_basis = parsed_json.get("alignment_basis")
                if not isinstance(rep_basis, str) or _norm_whitespace(rep_basis) != norm_manifest_basis:
                    _add_err(
                        "HANDOFF_ALIGNMENT_BASIS_MISMATCH",
                        f"alignment_basis 与 JSON 对齐报告不一致: manifest={norm_manifest_basis!r}, report={rep_basis!r}",
                    )
                rep_verdict = parsed_json.get("alignment_verdict", parsed_json.get("verdict"))
                if rep_verdict is not None and str(rep_verdict) != verdict:
                    _add_err(
                        "HANDOFF_VERDICT_MISMATCH",
                        f"alignment_verdict ({verdict!r}) 与报告结论 ({rep_verdict!r}) 矛盾",
                    )
            else:
                if norm_manifest_basis not in _norm_whitespace(ar_text):
                    _add_err(
                        "HANDOFF_ALIGNMENT_BASIS_MISMATCH",
                        f"alignment_basis ({norm_manifest_basis!r}) 未出现在对齐报告正文中",
                    )

    # 9 & 10. equiv_report_path (G4) + equiv_report_sha256
    eq_raw = payload.get("equiv_report_path")
    eq_abs: Optional[Path] = None
    if isinstance(eq_raw, str) and eq_raw.strip():
        eq_cand = _resolve_ref_path(eq_raw.strip(), manifest_dir, root)
        if _is_same_file_or_path(eq_cand, m_abs):
            _add_err("HANDOFF_SELF_REFERENCE", "equiv_report_path 不得指向 manifest 自身")
        elif strict_gate:
            try:
                eq_abs = policy.ensure_source(eq_cand, suffix=None)
            except PathPolicyError as exc:
                code = "HANDOFF_REPORT_MISSING" if exc.code == "PATH_NOT_FOUND" else "HANDOFF_PATH_POLICY_VIOLATION"
                _add_err(code, f"equiv_report_path 校验失败 ({exc.code}): {exc}")
        elif eq_cand.is_file():
            eq_abs = eq_cand.resolve(strict=False)
        else:
            _add_err("HANDOFF_REPORT_MISSING", f"equiv_report_path 文件不存在: {eq_cand}")

        if eq_abs is not None:
            eq_sha_exp = str(payload.get("equiv_report_sha256") or "")
            if not _HEX64_RE.match(eq_sha_exp):
                _add_err("HANDOFF_INVALID_HASH", f"equiv_report_sha256 格式非法: {eq_sha_exp!r}")
            else:
                actual_eq_sha = compute_raw_file_sha256(eq_abs)
                if actual_eq_sha != eq_sha_exp:
                    _add_err(
                        "HANDOFF_HASH_MISMATCH",
                        f"equiv_report_sha256 不匹配: expected={eq_sha_exp}, actual={actual_eq_sha}",
                    )

    # 6. spec_ref (G2)
    spec_ref_val = str(payload.get("spec_ref") or "").strip()
    m_spec = _SPEC_REF_RE.match(spec_ref_val)
    if not m_spec or m_spec.group(1) not in ACTIVE_SPEC_SECTIONS or m_spec.group(2) != expected_spec_version:
        _add_err(
            "HANDOFF_SPEC_REF_MISMATCH",
            f"spec_ref ({spec_ref_val!r}) 与当前活跃规范 {sorted(ACTIVE_SPEC_SECTIONS)} {expected_spec_version} 不匹配",
        )

    # 7 & 16. source_commit_sha & producer_commit (G5)
    git_states: Dict[str, str] = {}
    for commit_field in ("source_commit_sha", "producer_commit"):
        sha_val = str(payload.get(commit_field) or "")
        ok_c, git_state, git_msg = _verify_git_commit(
            sha_val, root, strict_gate=strict_gate, allow_no_git_repo=allow_no_git_repo
        )
        git_states[commit_field] = git_state
        if not ok_c:
            _add_err("HANDOFF_INVALID_COMMIT", f"{commit_field}: {git_msg}")

    # 11. contract_table_sha256 (Rule 2)
    ct_sha_exp = str(payload.get("contract_table_sha256") or "")
    actual_ct_sha = compute_contract_table_sha256(contract_path)
    if not _HEX64_RE.match(ct_sha_exp) or ct_sha_exp != actual_ct_sha:
        _add_err(
            "HANDOFF_CONTRACT_MISMATCH",
            f"contract_table_sha256 不匹配: expected={ct_sha_exp!r}, actual={actual_ct_sha}",
        )

    # 12. transform_policy (G6)
    tp_val = str(payload.get("transform_policy") or "")
    if tp_val not in ALLOWED_TRANSFORM_POLICIES:
        _add_err(
            "HANDOFF_INVALID_TRANSFORM_POLICY",
            f"transform_policy ({tp_val!r}) 不在受控注册表 {sorted(ALLOWED_TRANSFORM_POLICIES)} 中",
        )

    # 13. source_strategy_sha256 (G8)
    ss_sha_exp = str(payload.get("source_strategy_sha256") or "")
    source_strategy_verify = "UNVERIFIED"
    if not _HEX64_RE.match(ss_sha_exp):
        _add_err("HANDOFF_INVALID_HASH", f"source_strategy_sha256 格式非法: {ss_sha_exp!r}")
    else:
        located_source: Optional[Path] = None
        sir_source_sha: Optional[str] = None

        raw_ss_path = payload.get("source_strategy_path")
        if isinstance(raw_ss_path, str) and raw_ss_path.strip():
            ss_cand = _resolve_ref_path(raw_ss_path.strip(), manifest_dir, root)
            if _is_same_file_or_path(ss_cand, m_abs):
                _add_err("HANDOFF_SELF_REFERENCE", "source_strategy_path 不得指向 manifest 自身")
            else:
                if strict_gate:
                    try:
                        _check_no_symlink(ss_cand)
                    except PathPolicyError as exc:
                        _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_strategy_path 含符号链接: {exc}")
                        ss_cand = Path("__invalid_symlink__")
                if ss_cand.is_file():
                    located_source = ss_cand.resolve(strict=False)
                else:
                    _add_err("HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE", f"source_strategy_path 不存在: {ss_cand}")

        if located_source is None and bt_abs is not None and "HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE" not in error_codes:
            sir_cand = bt_abs.parent / "source_import_report.json"
            sir_ok = True
            if sir_cand.exists() or sir_cand.is_symlink():
                if strict_gate:
                    try:
                        sir_cand = policy.ensure_source(sir_cand, suffix=".json")
                    except PathPolicyError as exc:
                        sir_ok = False
                        _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_import_report.json 越界: {exc}")
                if sir_ok and sir_cand.is_file():
                    try:
                        sir_data = json.loads(sir_cand.read_text(encoding="utf-8-sig"))
                    except Exception as exc:
                        sir_data = {}
                        _add_err("HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE", f"source_import_report.json 解析失败: {exc}")
                    if isinstance(sir_data, dict):
                        dmr = sir_data.get("design_metadata_resolution") or {}
                        if isinstance(dmr, dict) and dmr.get("source_sha256"):
                            sir_source_sha = str(dmr["source_sha256"])
                            if sir_source_sha != ss_sha_exp:
                                _add_err(
                                    "HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH",
                                    f"source_strategy_sha256 ({ss_sha_exp}) 与 source_import_report ({sir_source_sha}) 不一致",
                                )
                        sp = sir_data.get("source_path")
                        if isinstance(sp, str) and sp.strip():
                            sp_cand = _resolve_ref_path(sp.strip(), manifest_dir, root)
                            if strict_gate:
                                try:
                                    _check_no_symlink(sp_cand)
                                except PathPolicyError as exc:
                                    _add_err("HANDOFF_PATH_POLICY_VIOLATION", f"source_import_report.source_path 含符号链接: {exc}")
                                    sp_cand = Path("__invalid_symlink__")
                            if sp_cand.is_file():
                                located_source = sp_cand.resolve(strict=False)

        if located_source is not None:
            actual_ss_sha = compute_raw_file_sha256(located_source)
            if actual_ss_sha != ss_sha_exp:
                _add_err(
                    "HANDOFF_SOURCE_STRATEGY_HASH_MISMATCH",
                    f"source_strategy_sha256 实算不匹配: expected={ss_sha_exp}, actual={actual_ss_sha}",
                )
            else:
                source_strategy_verify = "RAW_FILE_MATCH"
        elif strict_gate:
            _add_err(
                "HANDOFF_SOURCE_STRATEGY_UNVERIFIABLE",
                "strict_gate 下无法定位可读本地策略源文件以复算 source_strategy_sha256",
            )
        else:
            source_strategy_verify = "FORMAT_ONLY_NON_STRICT"

    # 14 & 15 & G7. db_path_requested / db_path_used / db_fallback_reason
    db_req = str(payload.get("db_path_requested") or "")
    db_used = str(payload.get("db_path_used") or "")
    db_fallback_used = _norm_db_path(db_req) != _norm_db_path(db_used)
    db_reason = payload.get("db_fallback_reason")
    if db_fallback_used:
        if not isinstance(db_reason, str) or not db_reason.strip():
            _add_err("HANDOFF_DB_FALLBACK_UNEXPLAINED", "db_path_used 与 db_path_requested 不一致但缺少 db_fallback_reason")
        elif db_reason not in ALLOWED_DB_FALLBACK_REASONS:
            _add_err(
                "HANDOFF_DB_FALLBACK_NOT_WHITELISTED",
                f"db_fallback_reason ({db_reason!r}) 不在白名单 {sorted(ALLOWED_DB_FALLBACK_REASONS)} 中",
            )
    elif isinstance(db_reason, str) and db_reason.strip() and db_reason not in ALLOWED_DB_FALLBACK_REASONS:
        _add_err(
            "HANDOFF_DB_FALLBACK_NOT_WHITELISTED",
            f"db_fallback_reason ({db_reason!r}) 不在白名单 {sorted(ALLOWED_DB_FALLBACK_REASONS)} 中",
        )

    # 17. created_at (ISO 8601 with tzinfo)
    created_raw = payload.get("created_at")
    if not isinstance(created_raw, str) or not created_raw.strip():
        _add_err("HANDOFF_INVALID_TIMESTAMP", "created_at 必须为非空 ISO 8601 时间戳")
    else:
        try:
            dt = _dt.datetime.fromisoformat(created_raw.strip())
            if dt.tzinfo is None or dt.utcoffset() is None:
                _add_err("HANDOFF_INVALID_TIMESTAMP", f"created_at 缺少显式时区信息 (naive): {created_raw!r}")
        except ValueError as exc:
            _add_err("HANDOFF_INVALID_TIMESTAMP", f"created_at 非合法 ISO 8601 格式: {exc}")

    passed = len(errors) == 0
    status = "FAIL" if not passed else ("VALID_DEGRADED" if verdict == "DEGRADED" else "VALID_PASS")
    details: Dict[str, Any] = {
        "artifact_id": aid,
        "alignment_verdict": verdict,
        "spec_ref": spec_ref_val,
        "contract_table_sha256": actual_ct_sha,
        "transform_policy": tp_val,
        "db_fallback_used": db_fallback_used,
        "db_fallback_reason": db_reason if db_reason else None,
        "git_verify": git_states,
        "source_strategy_verify": source_strategy_verify,
    }
    return HandoffValidationResult(
        passed=passed,
        status=status,
        manifest_path=str(m_abs),
        error_codes=error_codes,
        errors=errors,
        warnings=warnings,
        details=details,
    )
